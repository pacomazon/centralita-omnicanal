"""Configuración dinámica de FreeSWITCH (mod_xml_curl).

FreeSWITCH pregunta aquí por:
- directory: credenciales SIP de un agente (usuario = extensión, dominio = slug del cliente).
- dialplan: qué hacer con una llamada, según su contexto:
    * 'public': entra desde Netelip (vía Kamailio). Se busca el número marcado y se envía a sus agentes.
    * '<slug>': la hace un agente de ese cliente. Extensión interna o salida a la red por Netelip.
"""

import re
from xml.sax.saxutils import quoteattr

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Agent, PhoneNumber, Tenant

router = APIRouter(prefix="/freeswitch", tags=["freeswitch"])

# Cómo localizar a un agente registrado (lo usa 'bridge user/...'). Se envía tal cual a FreeSWITCH.
DIAL_STRING = ("{^^:sip_invite_domain=${dialed_domain}:presence_id=${dialed_user}@${dialed_domain}}"
               "${sofia_contact(*/${dialed_user}@${dialed_domain})}")

NOT_FOUND = ('<document type="freeswitch/xml"><section name="result">'
             '<result status="not found"/></section></document>')


def _xml(body: str) -> Response:
    return Response(content=body, media_type="text/xml")


def normalize_number(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 9 and digits[0] in "6789":  # número nacional español
        digits = "34" + digits
    return digits


def _dialplan(context: str, actions: list[tuple[str, str]]) -> str:
    acts = "".join(f"<action application={quoteattr(app)} data={quoteattr(data)}/>" for app, data in actions)
    return ('<document type="freeswitch/xml"><section name="dialplan">'
            f'<context name={quoteattr(context)}><extension name="centralita">'
            f'<condition field="destination_number" expression="^.*$">{acts}</condition>'
            '</extension></context></section></document>')


def _agents_dial_string(tenant: Tenant, agents: list[Agent]) -> str:
    # Separador ',' = suenan a la vez; el primero que conteste se queda la llamada.
    return ",".join(f"user/{a.extension}@{tenant.slug}" for a in agents)


def directory(db: Session, user: str, domain: str) -> str:
    tenant = db.scalar(select(Tenant).where(Tenant.slug == domain, Tenant.active.is_(True)))
    if tenant is None:
        return NOT_FOUND
    agent = db.scalar(select(Agent).where(Agent.tenant_id == tenant.id, Agent.extension == user,
                                          Agent.active.is_(True)))
    if agent is None:
        return NOT_FOUND
    return ('<document type="freeswitch/xml"><section name="directory">'
            f'<domain name={quoteattr(tenant.slug)}>'
            f'<params><param name="dial-string" value={quoteattr(DIAL_STRING)}/></params>'
            f'<user id={quoteattr(agent.extension)}>'
            f'<params><param name="password" value={quoteattr(agent.sip_password)}/></params>'
            f'<variables><variable name="user_context" value={quoteattr(tenant.slug)}/>'
            f'<variable name="effective_caller_id_name" value={quoteattr(agent.name)}/>'
            f'<variable name="effective_caller_id_number" value={quoteattr(agent.extension)}/>'
            '</variables></user></domain></section></document>')


def inbound(db: Session, destination: str) -> str:
    number = db.scalar(select(PhoneNumber).where(PhoneNumber.e164 == normalize_number(destination)))
    if number is None:
        return _dialplan("public", [("respond", "404")])
    tenant = db.get(Tenant, number.tenant_id)
    if number.destination.startswith("ext:"):
        agents = list(db.scalars(select(Agent).where(Agent.tenant_id == tenant.id,
                                                     Agent.extension == number.destination[4:],
                                                     Agent.active.is_(True))))
    else:
        agents = list(db.scalars(select(Agent).where(Agent.tenant_id == tenant.id,
                                                     Agent.active.is_(True)).order_by(Agent.extension)))
    if not tenant.active or not agents:
        return _dialplan("public", [("respond", "480")])
    return _dialplan("public", [
        ("set", f"domain_name={tenant.slug}"),
        ("set", f"tenant_id={tenant.id}"),
        ("set", "call_timeout=30"),
        ("set", "hangup_after_bridge=true"),
        ("answer", ""),
        ("bridge", _agents_dial_string(tenant, agents)),
        # Si nadie contesta: buzón de voz (pendiente) o cuelgue.
        ("hangup", "NO_ANSWER"),
    ])


def outbound(db: Session, context: str, destination: str) -> str:
    tenant = db.scalar(select(Tenant).where(Tenant.slug == context, Tenant.active.is_(True)))
    if tenant is None:
        # Nunca devolver "not found" aquí: FreeSWITCH caería en su plan de marcación estático.
        return _dialplan(context or "desconocido", [("respond", "403")])
    if re.fullmatch(r"[0-9]{2,6}", destination):  # extensión interna
        agent = db.scalar(select(Agent).where(Agent.tenant_id == tenant.id, Agent.extension == destination,
                                              Agent.active.is_(True)))
        if agent is None:
            return _dialplan(context, [("respond", "404")])
        return _dialplan(context, [("bridge", f"user/{agent.extension}@{tenant.slug}")])
    caller = db.scalar(select(PhoneNumber).where(PhoneNumber.tenant_id == tenant.id).order_by(PhoneNumber.id))
    if caller is None:
        return _dialplan(context, [("respond", "403")])
    target = normalize_number(destination)
    proxy = get_settings().outbound_sip_proxy
    return _dialplan(context, [
        ("set", f"effective_caller_id_number={caller.e164}"),
        ("set", f"tenant_id={tenant.id}"),
        ("set", "hangup_after_bridge=true"),
        ("bridge", f"sofia/external/{target}@{proxy}"),
    ])


@router.post("/xml")
async def xml_curl(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    section = form.get("section")
    if section == "directory" and form.get("user") and form.get("domain"):
        return _xml(directory(db, str(form["user"]), str(form["domain"])))
    if section == "dialplan":
        context = str(form.get("Hunt-Context") or form.get("Caller-Context") or "")
        destination = str(form.get("Hunt-Destination-Number") or form.get("Caller-Destination-Number") or "")
        if context == "public":
            return _xml(inbound(db, destination))
        return _xml(outbound(db, context, destination))
    return _xml(NOT_FOUND)


__all__ = ["router"]
