"""Panel de telefonía de la empresa (administrador): horario, locuciones, contestador, desvíos,
extensiones (también teléfonos IP de sobremesa) y números de Netelip.

Los agentes (no administradores) pueden escuchar las locuciones y los mensajes del contestador.
"""

import json
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import plan, voz
from ..config import get_settings
from ..db import get_db
from ..models import Agent, Conversation, Message, PhoneNumber, PhoneSettings, Tenant
from ..security import current_admin, current_agent
from .freeswitch import is_open, normalize_number, phone_settings

router = APIRouter(tags=["telefonía"])

ACTIONS = r"^(voicemail|forward|hangup)$"
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class SettingsIn(BaseModel):
    hours_enabled: bool = False
    hours: dict[str, list[list[str]]] = Field(default_factory=dict)
    timezone: str = Field(default="Europe/Madrid", max_length=50)
    ring_seconds: int = Field(default=25, ge=5, le=120)
    noanswer_action: str = Field(default="voicemail", pattern=ACTIONS)
    noanswer_number: str | None = Field(default=None, max_length=40)
    closed_action: str = Field(default="voicemail", pattern=ACTIONS)
    closed_number: str | None = Field(default=None, max_length=40)
    forward_all: bool = False
    forward_all_number: str | None = Field(default=None, max_length=40)

    @field_validator("hours")
    @classmethod
    def _hours(cls, v: dict) -> dict:
        out = {}
        for day, ranges in v.items():
            if day not in {str(i) for i in range(7)}:
                raise ValueError("Día no válido")
            clean = []
            for r in ranges:
                if len(r) != 2 or not all(HHMM.match(x or "") for x in r) or r[0] >= r[1]:
                    raise ValueError(f"Tramo horario no válido: {r}")
                clean.append([r[0], r[1]])
            out[day] = clean
        return out


class ExtensionIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    extension: str = Field(pattern=r"^[0-9]{2,6}$")
    email: str | None = None
    role: str = Field(default="agent", pattern=r"^(agent|admin)$")


class ExtensionPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    role: str | None = Field(default=None, pattern=r"^(agent|admin)$")
    active: bool | None = None
    forward_mode: str | None = Field(default=None, pattern=r"^(none|always|noanswer)$")
    forward_number: str | None = Field(default=None, max_length=40)


class NumberIn(BaseModel):
    number: str = Field(min_length=3, max_length=40)
    destination: str = Field(default="all_agents", pattern=r"^(all_agents|ext:[0-9]{2,6})$")


class NumberPatch(BaseModel):
    destination: str = Field(pattern=r"^(all_agents|ext:[0-9]{2,6})$")


def _num(v: str | None) -> str | None:
    return normalize_number(v or "") or None


def _settings_out(ps: PhoneSettings, tenant: Tenant) -> dict:
    prompts = {}
    for kind in voz.PROMPTS:
        p = voz.prompt_path(tenant.slug, kind)
        prompts[kind] = None
        if p.is_file():
            try:
                prompts[kind] = round(voz.wav_info(p.read_bytes())[2], 1)
            except ValueError:
                pass
    return {"hours_enabled": ps.hours_enabled, "hours": json.loads(ps.hours or "{}"), "timezone": ps.timezone,
            "ring_seconds": ps.ring_seconds, "noanswer_action": ps.noanswer_action,
            "noanswer_number": ps.noanswer_number, "closed_action": ps.closed_action,
            "closed_number": ps.closed_number, "forward_all": ps.forward_all,
            "forward_all_number": ps.forward_all_number, "open_now": is_open(ps), "prompts": prompts}


def _ext_out(a: Agent, tenant: Tenant, with_secret: bool = False) -> dict:
    out = {"id": a.id, "name": a.name, "extension": a.extension, "role": a.role, "active": a.active,
           "forward_mode": a.forward_mode or "none", "forward_number": a.forward_number}
    if with_secret:
        s = get_settings()
        out["sip"] = {"domain": tenant.slug, "user": a.extension, "password": a.sip_password,
                      "proxy": s.sip_host or "", "port": s.sip_port, "transport": "UDP"}
    return out


# --------------------------------------------------------------------------- ajustes

@router.get("/telephony")
def get_telephony(admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    t = admin.tenant
    numbers = db.scalars(select(PhoneNumber).where(PhoneNumber.tenant_id == t.id).order_by(PhoneNumber.id))
    agents = db.scalars(select(Agent).where(Agent.tenant_id == t.id).order_by(Agent.extension))
    return {"settings": _settings_out(phone_settings(db, t), t), "plan": plan.usage(db, t),
            "extensions": [_ext_out(a, t) for a in agents],
            "numbers": [{"id": n.id, "number": n.e164, "destination": n.destination} for n in numbers]}


@router.put("/telephony")
def put_telephony(data: SettingsIn, admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    t = admin.tenant
    if data.forward_all and not _num(data.forward_all_number):
        raise HTTPException(422, "Indica el número al que desviar todas las llamadas")
    for action, number, label in ((data.noanswer_action, data.noanswer_number, "si nadie contesta"),
                                  (data.closed_action, data.closed_number, "fuera de horario")):
        if action == "forward" and not _num(number):
            raise HTTPException(422, f"Indica el número de desvío {label}")
    ps = db.scalar(select(PhoneSettings).where(PhoneSettings.tenant_id == t.id))
    if ps is None:
        ps = PhoneSettings(tenant_id=t.id)
        db.add(ps)
    ps.hours_enabled = data.hours_enabled
    ps.hours = json.dumps(data.hours)
    ps.timezone = data.timezone
    ps.ring_seconds = data.ring_seconds
    ps.noanswer_action, ps.noanswer_number = data.noanswer_action, _num(data.noanswer_number)
    ps.closed_action, ps.closed_number = data.closed_action, _num(data.closed_number)
    ps.forward_all, ps.forward_all_number = data.forward_all, _num(data.forward_all_number)
    db.commit()
    return _settings_out(ps, t)


# --------------------------------------------------------------------------- locuciones

@router.put("/telephony/prompts/{kind}")
async def put_prompt(kind: str, request: Request, admin: Agent = Depends(current_admin)):
    """Cuerpo: WAV PCM 16 bits (la consola convierte en el navegador cualquier audio o grabación)."""
    try:
        seconds = voz.save_prompt(admin.tenant.slug, kind, await request.body())
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {"kind": kind, "seconds": round(seconds, 1)}


@router.get("/telephony/prompts/{kind}")
def get_prompt(kind: str, agent: Agent = Depends(current_agent)):
    p = voz.prompt_path(agent.tenant.slug, kind) if kind in voz.PROMPTS else None
    if p is None or not p.is_file():
        raise HTTPException(404, "No hay locución")
    return FileResponse(p, media_type="audio/wav")


@router.delete("/telephony/prompts/{kind}", status_code=204)
def delete_prompt(kind: str, admin: Agent = Depends(current_admin)):
    if kind not in voz.PROMPTS:
        raise HTTPException(404, "No hay locución")
    voz.prompt_path(admin.tenant.slug, kind).unlink(missing_ok=True)


# --------------------------------------------------------------------------- contestador

@router.get("/voicemail/{message_id}")
def voicemail_audio(message_id: int, agent: Agent = Depends(current_agent), db: Session = Depends(get_db)):
    msg = db.get(Message, message_id)
    conv = db.get(Conversation, msg.conversation_id) if msg else None
    if msg is None or conv is None or conv.tenant_id != agent.tenant_id or not msg.media:
        raise HTTPException(404, "Mensaje de voz no encontrado")
    path = voz.voicemail_file(msg.media)
    if path is None:
        raise HTTPException(404, "El audio ya no está disponible")
    return FileResponse(path, media_type="audio/wav")


# --------------------------------------------------------------------------- extensiones

def _agent(db: Session, admin: Agent, agent_id: int) -> Agent:
    a = db.get(Agent, agent_id)
    if a is None or a.tenant_id != admin.tenant_id:
        raise HTTPException(404, "Extensión no encontrada")
    return a


@router.post("/telephony/extensions", status_code=201)
def add_extension(data: ExtensionIn, admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    t = admin.tenant
    if db.scalar(select(Agent.id).where(Agent.tenant_id == t.id, Agent.extension == data.extension)):
        raise HTTPException(409, "Esa extensión ya existe")
    plan.check_extension(db, t)
    a = Agent(tenant_id=t.id, name=data.name, extension=data.extension, email=data.email, role=data.role)
    db.add(a)
    db.commit()
    return _ext_out(a, t, with_secret=True)


@router.get("/telephony/extensions/{agent_id}/sip")
def extension_sip(agent_id: int, admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    """Datos para configurar un teléfono IP de sobremesa o un softphone en esa extensión."""
    return _ext_out(_agent(db, admin, agent_id), admin.tenant, with_secret=True)


@router.patch("/telephony/extensions/{agent_id}")
def patch_extension(agent_id: int, data: ExtensionPatch, admin: Agent = Depends(current_admin),
                    db: Session = Depends(get_db)):
    a = _agent(db, admin, agent_id)
    fields = data.model_dump(exclude_unset=True)
    if a.id == admin.id and (fields.get("role") == "agent" or fields.get("active") is False):
        raise HTTPException(422, "No puedes quitarte a ti mismo el acceso de administrador")
    if fields.get("active") is True and not a.active:
        plan.check_extension(db, admin.tenant)
    if "forward_number" in fields:
        fields["forward_number"] = _num(fields["forward_number"])
    mode = fields.get("forward_mode", a.forward_mode)
    number = fields.get("forward_number", a.forward_number)
    if mode in ("always", "noanswer") and not number:
        raise HTTPException(422, "Indica el número al que desviar")
    for k, v in fields.items():
        if v is not None or k == "forward_number":
            setattr(a, k, v)
    db.commit()
    return _ext_out(a, admin.tenant)


@router.post("/telephony/extensions/{agent_id}/password")
def reset_password(agent_id: int, admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    """Contraseña nueva (sirve para la consola y para el teléfono). Hay que ponerla en el teléfono."""
    a = _agent(db, admin, agent_id)
    a.sip_password = secrets.token_urlsafe(12)
    db.commit()
    return _ext_out(a, admin.tenant, with_secret=True)


# --------------------------------------------------------------------------- números

@router.post("/telephony/numbers", status_code=201)
def add_number(data: NumberIn, admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    e164 = _num(data.number)
    if not e164 or len(e164) < 9:
        raise HTTPException(422, "Número no válido")
    _check_dest(db, admin, data.destination)
    plan.check_number(db, admin.tenant)
    n = PhoneNumber(tenant_id=admin.tenant_id, e164=e164, destination=data.destination)
    db.add(n)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ese número ya está dado de alta")
    return {"id": n.id, "number": n.e164, "destination": n.destination}


def _check_dest(db: Session, admin: Agent, destination: str) -> None:
    if destination.startswith("ext:") and not db.scalar(
            select(Agent.id).where(Agent.tenant_id == admin.tenant_id, Agent.extension == destination[4:])):
        raise HTTPException(422, "Esa extensión no existe")


def _number(db: Session, admin: Agent, number_id: int) -> PhoneNumber:
    n = db.get(PhoneNumber, number_id)
    if n is None or n.tenant_id != admin.tenant_id:
        raise HTTPException(404, "Número no encontrado")
    return n


@router.patch("/telephony/numbers/{number_id}")
def patch_number(number_id: int, data: NumberPatch, admin: Agent = Depends(current_admin),
                 db: Session = Depends(get_db)):
    n = _number(db, admin, number_id)
    _check_dest(db, admin, data.destination)
    n.destination = data.destination
    db.commit()
    return {"id": n.id, "number": n.e164, "destination": n.destination}


@router.delete("/telephony/numbers/{number_id}", status_code=204)
def delete_number(number_id: int, admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    db.delete(_number(db, admin, number_id))
    db.commit()
