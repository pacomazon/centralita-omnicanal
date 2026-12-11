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
import json
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from xml.sax.saxutils import quoteattr

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from .. import voz
from ..models import Agent, CallRecord, Contact, NetelipTrunk, PhoneNumber, PhoneSettings, Tenant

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


def phone_settings(db: Session, tenant: Tenant) -> PhoneSettings:
    ps = db.scalar(select(PhoneSettings).where(PhoneSettings.tenant_id == tenant.id))
    return ps or PhoneSettings(tenant_id=tenant.id, hours_enabled=False, hours="{}", timezone="Europe/Madrid",
                               ring_seconds=25, noanswer_action="voicemail", closed_action="voicemail",
                               forward_all=False)


def is_open(ps: PhoneSettings, now: datetime | None = None) -> bool:
    """¿Está la empresa dentro de su horario? Sin horario activado, siempre abierta."""
    if not ps.hours_enabled:
        return True
    try:
        tz = ZoneInfo(ps.timezone or "Europe/Madrid")
        days = json.loads(ps.hours or "{}")
    except Exception:
        return True
    local = (now or datetime.now(timezone.utc)).astimezone(tz)
    hhmm = local.strftime("%H:%M")
    return any(start <= hhmm < end for start, end in days.get(str(local.weekday()), []))


def external_actions(db: Session, tenant: Tenant, destination: str) -> list[tuple[str, str]] | None:
    """Acciones para sacar una llamada a la red (número externo) por la cuenta de Netelip del cliente."""
    caller = db.scalar(select(PhoneNumber).where(PhoneNumber.tenant_id == tenant.id).order_by(PhoneNumber.id))
    target = normalize_number(destination)
    if not target:
        return None
    trunk = db.scalar(select(NetelipTrunk).where(NetelipTrunk.tenant_id == tenant.id,
                                                 NetelipTrunk.active.is_(True)))
    if trunk is not None:
        actions = []
        cid = trunk.caller_id or (caller.e164 if caller else None)
        if cid:
            actions.append(("set", f"effective_caller_id_number={netelip_format(cid)}"))
        actions.append(("bridge", f"sofia/gateway/{trunk.gateway}/{netelip_format(target)}"))
        return actions
    if caller is None:
        return None
    proxy = get_settings().outbound_sip_proxy
    return [("set", f"effective_caller_id_number={caller.e164}"),
            ("bridge", f"sofia/external/{target}@{proxy}")]


def voicemail_actions(tenant: Tenant) -> list[tuple[str, str]]:
    """Contestador: saludo (si hay locución), pitido y grabación de hasta 2 minutos."""
    folder = voz.voicemail_dir(tenant.slug)
    acts = [("answer", ""), ("set", "playback_terminators=#")]
    greeting = voz.prompt_if_exists(tenant.slug, "contestador")
    acts.append(("playback", greeting) if greeting else ("sleep", "500"))
    acts += [("playback", "tone_stream://%(500,0,800)"),
             ("record", f"{folder}/${{strftime(%Y%m%d-%H%M%S)}}_${{caller_id_number}}.wav 120 200 5"),
             ("hangup", "")]
    return acts


def fallback_actions(db: Session, tenant: Tenant, action: str, number: str | None) -> list[tuple[str, str]]:
    if action == "forward" and number:
        ext = external_actions(db, tenant, number)
        if ext:
            return ext + [("hangup", "NO_ANSWER")]
    if action == "voicemail":
        return voicemail_actions(tenant)
    return [("hangup", "NO_ANSWER")]


def extension_actions(db: Session, tenant: Tenant, agent: Agent, timeout: int,
                      fallback: list[tuple[str, str]] | None = None) -> list[tuple[str, str]]:
    """Llamar a una extensión respetando su desvío."""
    if agent.forward_mode == "always" and agent.forward_number:
        ext = external_actions(db, tenant, agent.forward_number)
        if ext:
            return ext
    acts = [("set", f"call_timeout={timeout}"), ("bridge", f"user/{agent.extension}@{tenant.slug}")]
    if agent.forward_mode == "noanswer" and agent.forward_number:
        ext = external_actions(db, tenant, agent.forward_number)
        if ext:
            return acts + ext
    return acts + (fallback or [])


def inbound(db: Session, destination: str, caller: str = "") -> str:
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
    if not tenant.active:
        return _dialplan("public", [("respond", "480")])
    ps = phone_settings(db, tenant)
    head = [("set", f"domain_name={tenant.slug}"), ("set", f"tenant_id={tenant.id}"),
            ("set", "centralita_tipo=entrante"), ("set", "hangup_after_bridge=true"),
            ("set", "continue_on_fail=true")] + channel_limit(tenant)
    # Nombre de la agenda: lo ven la consola y los teléfonos antes de descolgar
    who = normalize_number(caller)
    if who:
        contact = db.scalar(select(Contact).where(Contact.tenant_id == tenant.id, Contact.phone == who))
        if contact is not None and contact.name:
            name = re.sub(r"[^\w .,'()-]", "", contact.name)[:60].strip()
            if name:
                head.append(("set", f"effective_caller_id_name={name}"))

    if ps.forward_all and ps.forward_all_number:  # desvío de todas las llamadas
        ext = external_actions(db, tenant, ps.forward_all_number)
        if ext:
            return _dialplan("public", head + ext + [("hangup", "")])

    if not is_open(ps):  # fuera de horario
        acts = head + [("answer", "")]
        closed = voz.prompt_if_exists(tenant.slug, "fuera_horario")
        if closed:
            acts.append(("playback", closed))
        if ps.closed_action == "voicemail" and closed:  # el aviso ya se ha dado: directo al pitido
            acts += [a for a in voicemail_actions(tenant) if a[0] != "playback" or a[1].startswith("tone")]
        else:
            acts += fallback_actions(db, tenant, ps.closed_action, ps.closed_number)
        return _dialplan("public", acts)

    timeout = max(5, min(ps.ring_seconds or 25, 120))
    fallback = fallback_actions(db, tenant, ps.noanswer_action, ps.noanswer_number)
    acts = head + [("answer", "")]
    welcome = voz.prompt_if_exists(tenant.slug, "bienvenida")
    if welcome:
        acts.append(("playback", welcome))

    if number.destination.startswith("ext:"):
        agent = db.scalar(select(Agent).where(Agent.tenant_id == tenant.id,
                                              Agent.extension == number.destination[4:],
                                              Agent.active.is_(True)))
        if agent is None:
            return _dialplan("public", acts + fallback)
        return _dialplan("public", acts + extension_actions(db, tenant, agent, timeout, fallback))

    agents = list(db.scalars(select(Agent).where(Agent.tenant_id == tenant.id, Agent.active.is_(True),
                                                 Agent.forward_mode != "always").order_by(Agent.extension)))
    if not agents:
        return _dialplan("public", acts + fallback)
    return _dialplan("public", acts + [("set", f"call_timeout={timeout}"),
                                       ("bridge", _agents_dial_string(tenant, agents))] + fallback)


def channel_limit(tenant: Tenant) -> list[tuple[str, str]]:
    """Llamadas simultáneas con el exterior según el plan. Si se supera, FreeSWITCH pide 'limit_exceeded'."""
    if tenant.max_channels is None:
        return []
    return [("limit", f"hash {tenant.slug} externas {max(0, tenant.max_channels)}")]


def outbound(db: Session, context: str, destination: str) -> str:
    tenant = db.scalar(select(Tenant).where(Tenant.slug == context, Tenant.active.is_(True)))
    if tenant is None:
        # Nunca devolver "not found" aquí: FreeSWITCH caería en su plan de marcación estático.
        return _dialplan(context or "desconocido", [("respond", "403")])
    head = [("set", f"tenant_id={tenant.id}"), ("set", "hangup_after_bridge=true"),
            ("set", "continue_on_fail=true")]
    if re.fullmatch(r"[0-9]{2,6}", destination):  # extensión interna
        agent = db.scalar(select(Agent).where(Agent.tenant_id == tenant.id, Agent.extension == destination,
                                              Agent.active.is_(True)))
        if agent is None:
            return _dialplan(context, [("respond", "404")])
        return _dialplan(context, head + [("set", "centralita_tipo=interna")]
                         + extension_actions(db, tenant, agent, 30))
    ext = external_actions(db, tenant, destination)
    if ext is None:
        return _dialplan(context, [("respond", "403")])
    return _dialplan(context, head + [("set", "centralita_tipo=saliente"),
                                      ("set", f"centralita_destino={normalize_number(destination)}")]
                     + channel_limit(tenant) + ext)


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
        if destination == "limit_exceeded":  # se ha superado el cupo de llamadas simultáneas del plan
            return _xml(_dialplan(context or "public", [("respond", "486 Busy Here")]))
        if context == "public":
            return _xml(inbound(db, destination, str(form.get("Caller-Caller-ID-Number") or "")))
        return _xml(outbound(db, context, destination))
    return _xml(NOT_FOUND)


def _cdr_fields(xml_text: str) -> dict:
    import xml.etree.ElementTree as ET
    from urllib.parse import unquote

    root = ET.fromstring(xml_text)
    node = root.find("variables")
    return {} if node is None else {c.tag: unquote(c.text or "") for c in node}


@router.post("/cdr")
async def cdr(request: Request, db: Session = Depends(get_db)):
    """FreeSWITCH (mod_xml_cdr) envía aquí cada llamada al colgar. Solo cuenta la pata A marcada por el plan."""
    form = await request.form()
    raw = form.get("cdr") or (await request.body()).decode(errors="replace")
    try:
        v = _cdr_fields(str(raw))
    except Exception:
        return {"stored": False, "reason": "xml"}
    kind, tenant_id, uuid = v.get("centralita_tipo"), v.get("tenant_id"), v.get("uuid")
    if kind not in ("entrante", "saliente", "interna") or not (tenant_id or "").isdigit() or not uuid:
        return {"stored": False}
    if db.scalar(select(CallRecord.id).where(CallRecord.uuid == uuid)):
        return {"stored": False, "reason": "duplicada"}
    try:
        started = datetime.fromtimestamp(int(v.get("start_epoch") or 0), timezone.utc)
        billsec = int(v.get("billsec") or 0)
    except ValueError:
        started, billsec = datetime.now(timezone.utc), 0
    dest = v.get("centralita_destino") or v.get("destination_number") or ""
    db.add(CallRecord(tenant_id=int(tenant_id), uuid=uuid[:64], kind=kind,
                      caller=(v.get("caller_id_number") or "")[:40], destination=dest[:40],
                      started_at=started, billsec=max(0, billsec),
                      hangup_cause=(v.get("hangup_cause") or "")[:40]))
    db.commit()
    return {"stored": True}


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
