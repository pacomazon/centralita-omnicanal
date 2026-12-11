"""API de la bandeja unificada para la consola de agente (autenticada por cliente)."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..channels import whatsapp
from ..db import get_db
from ..inbox import add_message
from ..models import Conversation, Tenant, WhatsAppAccount
from ..security import current_tenant

router = APIRouter(prefix="/conversations", tags=["bandeja"])


class ReplyIn(BaseModel):
    body: str


def _conv(db: Session, tenant: Tenant, conv_id: int) -> Conversation:
    conv = db.get(Conversation, conv_id)
    if conv is None or conv.tenant_id != tenant.id:
        raise HTTPException(404, "Conversación no encontrada")
    return conv


@router.get("")
def list_conversations(status: str = "open", tenant: Tenant = Depends(current_tenant),
                       db: Session = Depends(get_db)):
    convs = db.scalars(select(Conversation)
                       .where(Conversation.tenant_id == tenant.id, Conversation.status == status)
                       .order_by(Conversation.updated_at.desc()))
    return [{"id": c.id, "channel": c.channel, "status": c.status,
             "contact": {"id": c.contact.id, "name": c.contact.name, "phone": c.contact.phone,
                         "email": c.contact.email},
             "updated_at": c.updated_at} for c in convs]


@router.get("/{conv_id}/messages")
def list_messages(conv_id: int, tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    conv = _conv(db, tenant, conv_id)
    return [{"id": m.id, "direction": m.direction, "body": m.body, "created_at": m.created_at}
            for m in conv.messages]


@router.post("/{conv_id}/messages", status_code=201)
def reply(conv_id: int, data: ReplyIn, tenant: Tenant = Depends(current_tenant),
          db: Session = Depends(get_db)):
    conv = _conv(db, tenant, conv_id)
    if conv.channel != "whatsapp":
        raise HTTPException(422, f"Responder por el canal '{conv.channel}' aún no está implementado")
    account = db.scalar(select(WhatsAppAccount).where(WhatsAppAccount.tenant_id == tenant.id))
    if account is None:
        raise HTTPException(422, "El cliente no tiene WhatsApp conectado")
    external_id = whatsapp.send_text(account, conv.contact.phone, data.body)
    msg = add_message(db, conv, "out", data.body, external_id)
    db.commit()
    return {"id": msg.id, "external_id": external_id}


@router.post("/{conv_id}/close")
def close(conv_id: int, tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    conv = _conv(db, tenant, conv_id)
    conv.status = "closed"
    db.commit()
    return {"id": conv.id, "status": conv.status}
