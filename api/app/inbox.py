"""Bandeja unificada: todos los canales acaban creando contactos, conversaciones y mensajes."""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Contact, Conversation, Message


def get_or_create_contact(db: Session, tenant_id: int, *, phone: str | None = None,
                          email: str | None = None, name: str | None = None) -> Contact:
    query = select(Contact).where(Contact.tenant_id == tenant_id)
    query = query.where(Contact.phone == phone) if phone else query.where(Contact.email == email)
    contact = db.scalar(query)
    if contact is None:
        contact = Contact(tenant_id=tenant_id, phone=phone, email=email, name=name)
        db.add(contact)
        db.flush()
    elif name and not contact.name:
        contact.name = name
    return contact


def open_conversation(db: Session, tenant_id: int, contact: Contact, channel: str) -> Conversation:
    """Reutiliza la conversación abierta del contacto en ese canal o crea una nueva."""
    conv = db.scalar(
        select(Conversation)
        .where(Conversation.tenant_id == tenant_id, Conversation.contact_id == contact.id,
               Conversation.channel == channel, Conversation.status != "closed")
        .order_by(Conversation.id.desc())
    )
    if conv is None:
        conv = Conversation(tenant_id=tenant_id, contact_id=contact.id, channel=channel)
        db.add(conv)
        db.flush()
    return conv


def add_message(db: Session, conv: Conversation, direction: str, body: str,
                external_id: str | None = None) -> Message | None:
    """Guarda un mensaje. Devuelve None si ya existía (los webhooks pueden llegar repetidos)."""
    if external_id and db.scalar(select(Message.id).where(Message.external_id == external_id)):
        return None
    msg = Message(conversation_id=conv.id, direction=direction, body=body, external_id=external_id)
    db.add(msg)
    if conv.status == "closed":
        conv.status = "open"
    conv.updated_at = datetime.now(timezone.utc)
    return msg
