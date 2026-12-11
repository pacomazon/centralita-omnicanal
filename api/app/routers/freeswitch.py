"""Configuración dinámica de FreeSWITCH (mod_xml_curl).

FreeSWITCH pregunta aquí por:
- directory: credenciales SIP de un agente (usuario = extensión, dominio = slug del cliente).
- directory con purpose=gateways (dominio 'centralita-troncales'): las cuentas SIP de Netelip de cada
  cliente, con las que FreeSWITCH se registra en Netelip (troncal por registro).
- dialplan: qué hacer con una llamada, según su contexto:
    * 'public': entra desde Netelip (por Kamailio o por la cuenta registrada del cliente). Se busca el
      número marcado y se envía a sus agentes.
    * '<slug>': la hace un agente de ese cliente. Extensión interna o salida a la red por Netelip.

Además, /freeswitch/gateways/* lo usa el proceso de sincronización del contenedor de FreeSWITCH para
saber cuándo recargar las cuentas y para informar del estado del registro.
"""

import hashlib
import re
from datetime import datetime, timezone
from xml.sax.saxutils import quoteattr

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Agent, NetelipTrunk, PhoneNumber, Tenant

router = APIRouter(prefix="/freeswitch", tags=["freeswitch"])

# Cómo localizar a un agente registrado (lo usa 'bridge user/...'). Se envía tal cual a FreeSWITCH.
DIAL_STRING = ("{^^:sip_invite_domain=${dialed_domain}:presence_id=${dialed_user}@${dialed_domain}}"
               "${sofia_contact(*/${dialed_user}@${dialed_domain})}")

GATEWAYS_DOMAIN = "centralita-troncales"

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


def netelip_format(e164: str) -> str:
    """Formato de marcación de Netelip: nacionales con 9 cifras, internacionales con 00."""
    if e164.startswith("34") and len(e164) == 11:
        return e164[2:]
    return "00" + e164 if len(e164) > 9 else e164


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


def _active_trunks(db: Session) -> list[NetelipTrunk]:
    return list(db.scalars(select(NetelipTrunk).join(Tenant)
                           .where(NetelipTrunk.active.is_(True), Tenant.active.is_(True))
                           .order_by(NetelipTrunk.id)))


def gateways(db: Session) -> str:
    """Cuentas de Netelip como gateways del perfil 'external' de FreeSWITCH."""
    users = []
    for t in _active_trunks(db):
        params = {
            "username": t.username, "auth-username": t.username, "password": t.password,
            "realm": t.host, "proxy": t.host, "register-proxy": t.host, "from-domain": t.host,
            "register": "true", "expire-seconds": "120", "retry-seconds": "30", "ping": "25",
            "caller-id-in-from": "false",
            # Las llamadas que entran por esta cuenta llegan al plan 'public' con este destino.
            "extension": f"gw-{t.tenant.slug}", "context": "public",
        }
        ps = "".join(f"<param name={quoteattr(k)} value={quoteattr(v)}/>" for k, v in params.items())
        users.append(f'<user id={quoteattr(t.gateway)}><gateways><gateway name={quoteattr(t.gateway)}>'
                     f"{ps}</gateway></gateways></user>")
    return ('<document type="freeswitch/xml"><section name="directory">'
            f'<domain name="{GATEWAYS_DOMAIN}">{"".join(users)}</domain></section></document>')


def gateways_version(db: Session) -> str:
    """Huella de la configuración de las cuentas: si cambia, FreeSWITCH las recarga."""
    raw = "|".join(f"{t.gateway}:{t.host}:{t.username}:{t.password}" for t in _active_trunks(db))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def inbound(db: Session, destination: str) -> str:
    if destination.startswith("gw-"):  # entra por la cuenta de Netelip registrada de un cliente
        tenant = db.scalar(select(Tenant).where(Tenant.slug == destination[3:]))
        if tenant is None:
            return _dialplan("public", [("respond", "404")])
        number = db.scalar(select(PhoneNumber).where(PhoneNumber.tenant_id == tenant.id)
                           .order_by(PhoneNumber.id)) or PhoneNumber(tenant_id=tenant.id, destination="all_agents")
    else:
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
    target = normalize_number(destination)
    trunk = db.scalar(select(NetelipTrunk).where(NetelipTrunk.tenant_id == tenant.id,
                                                 NetelipTrunk.active.is_(True)))
    if trunk is not None:  # sale por la cuenta de Netelip del cliente
        actions = [("set", f"tenant_id={tenant.id}"), ("set", "hangup_after_bridge=true")]
        cid = trunk.caller_id or (caller.e164 if caller else None)
        if cid:
            actions.insert(0, ("set", f"effective_caller_id_number={netelip_format(cid)}"))
        actions.append(("bridge", f"sofia/gateway/{trunk.gateway}/{netelip_format(target)}"))
        return _dialplan(context, actions)
    if caller is None:
        return _dialplan(context, [("respond", "403")])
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
    if section == "directory" and (form.get("purpose") == "gateways" or form.get("domain") == GATEWAYS_DOMAIN):
        return _xml(gateways(db) if form.get("domain") in (GATEWAYS_DOMAIN, None) else NOT_FOUND)
    if section == "directory" and form.get("user") and form.get("domain"):
        return _xml(directory(db, str(form["user"]), str(form["domain"])))
    if section == "dialplan":
        context = str(form.get("Hunt-Context") or form.get("Caller-Context") or "")
        destination = str(form.get("Hunt-Destination-Number") or form.get("Caller-Destination-Number") or "")
        if context == "public":
            return _xml(inbound(db, destination))
        return _xml(outbound(db, context, destination))
    return _xml(NOT_FOUND)


@router.get("/gateways/version", response_class=PlainTextResponse)
def gw_version(db: Session = Depends(get_db)):
    return gateways_version(db)


@router.post("/gateways/status")
async def gw_status(request: Request, db: Session = Depends(get_db)):
    """Recibe líneas '<gateway> <estado>' (salida resumida de 'sofia status')."""
    states = {}
    for line in (await request.body()).decode(errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            states[parts[0].split("::")[-1]] = parts[1][:40]
    now = datetime.now(timezone.utc)
    for t in _active_trunks(db):
        t.status = states.get(t.gateway, "SIN_REGISTRO")
        t.status_at = now
    db.commit()
    return {"updated": len(states)}


__all__ = ["router"]
