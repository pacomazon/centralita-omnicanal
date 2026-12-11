"""API de la bandeja unificada para la consola de agente: WhatsApp, correo y llamadas en un solo sitio."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..channels import email as email_channel
from ..channels import waweb, whatsapp
from ..db import get_db
from ..inbox import add_message, get_or_create_contact, open_conversation
from ..models import Conversation, EmailAccount, Message, Tenant, WhatsAppAccount
from ..security import current_tenant
from .freeswitch import normalize_number

router = APIRouter(tags=["bandeja"])

CHANNELS = ("whatsapp", "email", "voice")


class ReplyIn(BaseModel):
    body: str = Field(min_length=1, max_length=20_000)


class NewEmailIn(BaseModel):
    to: str
    subject: str = Field(default="", max_length=500)
    body: str = Field(min_length=1, max_length=20_000)


class CallIn(BaseModel):
    direction: str = Field(pattern=r"^(in|out)$")
    number: str = Field(min_length=1, max_length=40)
    status: str = Field(pattern=r"^(answered|missed|rejected|failed)$")
    duration_s: int = Field(default=0, ge=0, le=86_400)
    agent_extension: str | None = None


def _conv(db: Session, tenant: Tenant, conv_id: int) -> Conversation:
    conv = db.get(Conversation, conv_id)
    if conv is None or conv.tenant_id != tenant.id:
        raise HTTPException(404, "Conversación no encontrada")
    return conv


def _email_account(db: Session, tenant: Tenant) -> EmailAccount:
    account = db.scalar(select(EmailAccount).where(EmailAccount.tenant_id == tenant.id).order_by(EmailAccount.id))
    if account is None:
        raise HTTPException(422, "El cliente no tiene ningún buzón de correo conectado")
    return account


def _conv_out(c: Conversation, last: Message | None, unread: int = 0) -> dict:
    return {"id": c.id, "channel": c.channel, "status": c.status,
            "contact": {"id": c.contact.id, "name": c.contact.name, "phone": c.contact.phone,
                        "email": c.contact.email},
            "last": None if last is None else {"direction": last.direction, "body": last.body[:140],
                                               "subject": last.subject, "created_at": last.created_at},
            "updated_at": c.updated_at}


def _msg_out(m: Message) -> dict:
    return {"id": m.id, "direction": m.direction, "body": m.body, "subject": m.subject,
            "voicemail": bool(m.media and m.media.startswith("vm:")), "created_at": m.created_at}


@router.get("/channels")
def channels(tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    """Qué canales tiene conectados el cliente (la consola muestra u oculta acciones según esto)."""
    wa = db.scalar(select(WhatsAppAccount).where(WhatsAppAccount.tenant_id == tenant.id))
    mails = db.scalars(select(EmailAccount).where(EmailAccount.tenant_id == tenant.id)).all()
    qr = waweb.session_for(db, tenant.id)
    if qr is not None and qr.status == "connected":
        wa_out = {"number": qr.phone, "via": "qr"}
    else:
        wa_out = None if wa is None else {"number": wa.display_number, "via": "cloud"}
    return {"voice": True,
            "whatsapp": wa_out,
            "email": [{"address": m.address, "error": m.last_error} for m in mails]}


@router.get("/conversations")
def list_conversations(status: str = "open", channel: str | None = None,
                       tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    query = select(Conversation).where(Conversation.tenant_id == tenant.id)
    if status != "all":
        query = query.where(Conversation.status == status)
    if channel:
        if channel not in CHANNELS:
            raise HTTPException(422, "Canal desconocido")
        query = query.where(Conversation.channel == channel)
    convs = db.scalars(query.order_by(Conversation.updated_at.desc()).limit(200)).all()
    last_ids = dict(db.execute(select(Message.conversation_id, func.max(Message.id))
                               .where(Message.conversation_id.in_([c.id for c in convs]))
                               .group_by(Message.conversation_id)).all()) if convs else {}
    lasts = {m.id: m for m in db.scalars(select(Message).where(Message.id.in_(last_ids.values())))} \
        if last_ids else {}
    return [_conv_out(c, lasts.get(last_ids.get(c.id))) for c in convs]


@router.get("/conversations/{conv_id}/messages")
def list_messages(conv_id: int, tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    conv = _conv(db, tenant, conv_id)
    return [_msg_out(m) for m in conv.messages]


@router.post("/conversations/{conv_id}/messages", status_code=201)
def reply(conv_id: int, data: ReplyIn, tenant: Tenant = Depends(current_tenant),
          db: Session = Depends(get_db)):
    conv = _conv(db, tenant, conv_id)
    if conv.channel == "whatsapp":
        qr = waweb.session_for(db, tenant.id)
        account = db.scalar(select(WhatsAppAccount).where(WhatsAppAccount.tenant_id == tenant.id))
        if qr is not None and qr.status == "connected":
            try:
                external_id = waweb.send_text(tenant, conv.contact.phone, data.body)
            except waweb.WawebError as exc:
                raise HTTPException(502, f"No se pudo enviar el WhatsApp: {exc}")
        elif account is not None:
            external_id = whatsapp.send_text(account, conv.contact.phone, data.body)
        else:
            raise HTTPException(422, "El cliente no tiene WhatsApp conectado")
        msg = add_message(db, conv, "out", data.body, external_id)
    elif conv.channel == "email":
        try:
            msg = email_channel.send_reply(db, _email_account(db, tenant), conv, data.body)
        except (OSError, ValueError) as exc:
            raise HTTPException(502, f"No se pudo enviar el correo: {exc}")
    else:
        raise HTTPException(422, f"No se puede responder por escrito en el canal '{conv.channel}'")
    db.commit()
    return _msg_out(msg)


@router.post("/conversations/email", status_code=201)
def new_email(data: NewEmailIn, tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    try:
        msg = email_channel.send_new(db, _email_account(db, tenant), data.to, data.subject, data.body)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except OSError as exc:
        raise HTTPException(502, f"No se pudo enviar el correo: {exc}")
    db.commit()
    return {"conversation_id": msg.conversation_id, **_msg_out(msg)}


@router.post("/conversations/{conv_id}/close")
def close(conv_id: int, tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    conv = _conv(db, tenant, conv_id)
    conv.status = "closed"
    db.commit()
    return {"id": conv.id, "status": conv.status}


def _fmt_duration(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


@router.post("/calls", status_code=201)
def log_call(data: CallIn, tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    """Registra una llamada del softphone en la ficha del contacto, junto a sus WhatsApp y correos."""
    number = normalize_number(data.number) or data.number.strip()
    contact = get_or_create_contact(db, tenant.id, phone=number)
    conv = open_conversation(db, tenant.id, contact, "voice")
    label = {"in": "Llamada entrante", "out": "Llamada saliente"}[data.direction]
    state = {"answered": f"atendida · {_fmt_duration(data.duration_s)}", "missed": "perdida",
             "rejected": "rechazada", "failed": "no conectada"}[data.status]
    who = f" (ext. {data.agent_extension})" if data.agent_extension else ""
    msg = add_message(db, conv, data.direction, f"📞 {label} {state}{who}")
    db.commit()
    return {"conversation_id": conv.id, **_msg_out(msg)}


@router.post("/email/poll")
def poll_email(tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    """Revisa ahora los buzones del cliente (además de la revisión periódica)."""
    result = []
    for account in db.scalars(select(EmailAccount).where(EmailAccount.tenant_id == tenant.id)):
        try:
            result.append({"address": account.address, "new": email_channel.poll_account(db, account)})
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            account.last_error = str(exc)[:1000]
            db.commit()
            result.append({"address": account.address, "error": str(exc)})
    return result
