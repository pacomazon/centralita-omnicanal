"""Conector de WhatsApp Business (Meta Cloud API)."""

import hashlib
import hmac

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..inbox import add_message, get_or_create_contact, open_conversation
from ..models import WhatsAppAccount

router = APIRouter(prefix="/webhooks/whatsapp", tags=["whatsapp"])


def send_text(account: WhatsAppAccount, to: str, body: str) -> str:
    """Envía un texto y devuelve el id del mensaje en Meta."""
    resp = httpx.post(
        f"{get_settings().whatsapp_graph_url}/{account.phone_number_id}/messages",
        headers={"Authorization": f"Bearer {account.access_token}"},
        json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": body}},
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()["messages"][0]["id"]


@router.get("")
def verify(mode: str = Query(alias="hub.mode"), token: str = Query(alias="hub.verify_token"),
           challenge: str = Query(alias="hub.challenge")):
    if mode == "subscribe" and hmac.compare_digest(token, get_settings().whatsapp_verify_token):
        return Response(content=challenge, media_type="text/plain")
    raise HTTPException(403, "Token de verificación no válido")


def _check_signature(raw: bytes, header: str | None) -> None:
    secret = get_settings().whatsapp_app_secret
    if not secret:
        return
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not header or not hmac.compare_digest(header, expected):
        raise HTTPException(401, "Firma no válida")


def _text_of(message: dict) -> str:
    kind = message.get("type")
    if kind == "text":
        return message["text"]["body"]
    if kind == "button":
        return message["button"].get("text", "")
    if kind == "interactive":
        inter = message["interactive"]
        reply = inter.get("button_reply") or inter.get("list_reply") or {}
        return reply.get("title", "")
    return f"[{kind}]"  # imagen, audio, documento...: de momento solo se registra el tipo


@router.post("")
async def receive(request: Request, db: Session = Depends(get_db)):
    raw = await request.body()
    _check_signature(raw, request.headers.get("x-hub-signature-256"))
    payload = await request.json()
    stored = 0
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            phone_number_id = value.get("metadata", {}).get("phone_number_id")
            account = db.scalar(select(WhatsAppAccount)
                                .where(WhatsAppAccount.phone_number_id == phone_number_id))
            if account is None:
                continue
            names = {c.get("wa_id"): c.get("profile", {}).get("name") for c in value.get("contacts", [])}
            for message in value.get("messages", []):
                sender = message["from"]
                contact = get_or_create_contact(db, account.tenant_id, phone=sender, name=names.get(sender))
                conv = open_conversation(db, account.tenant_id, contact, "whatsapp")
                if add_message(db, conv, "in", _text_of(message), message.get("id")):
                    stored += 1
    db.commit()
    # Meta reintenta si no recibe 200, así que siempre respondemos 200 tras procesar.
    return {"stored": stored}
