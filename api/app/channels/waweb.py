"""WhatsApp por QR (WhatsApp Web) a través del servicio `whatsapp-web` (Baileys).

Es la vía rápida para probar o para clientes pequeños: no necesita alta en Meta, pero no es oficial
y WhatsApp puede bloquear el número. Para vender a escala, la vía buena es la Cloud API (channels/whatsapp.py).
"""

import hmac
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..inbox import add_message, get_or_create_contact, open_conversation
from ..models import Tenant, WhatsAppWebSession

router = APIRouter(prefix="/webhooks/waweb", tags=["whatsapp-qr"])


class WawebError(Exception):
    pass


def enabled() -> bool:
    s = get_settings()
    return bool(s.waweb_url and s.waweb_secret)


def _call(method: str, path: str, json: dict | None = None) -> dict:
    s = get_settings()
    if not enabled():
        raise WawebError("El conector de WhatsApp por QR no está configurado (WAWEB_URL / WAWEB_SECRET)")
    try:
        resp = httpx.request(method, f"{s.waweb_url.rstrip('/')}{path}", json=json, timeout=20,
                             headers={"X-Waweb-Secret": s.waweb_secret})
    except httpx.HTTPError as exc:
        raise WawebError(f"No se pudo hablar con el conector de WhatsApp: {exc}") from exc
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = resp.text
        raise WawebError(detail or f"error {resp.status_code}")
    return resp.json()


def session_for(db: Session, tenant_id: int) -> WhatsAppWebSession | None:
    return db.scalar(select(WhatsAppWebSession).where(WhatsAppWebSession.tenant_id == tenant_id))


def status(tenant: Tenant) -> dict:
    return _call("GET", f"/sessions/{tenant.slug}")


def start(tenant: Tenant) -> dict:
    return _call("POST", f"/sessions/{tenant.slug}")


def logout(tenant: Tenant) -> dict:
    return _call("DELETE", f"/sessions/{tenant.slug}")


def send_text(tenant: Tenant, to: str, body: str) -> str | None:
    """Envía un texto desde el WhatsApp vinculado y devuelve el id externo (con prefijo waweb:)."""
    sent = _call("POST", f"/sessions/{tenant.slug}/messages", {"to": to, "text": body})
    return f"waweb:{sent['id']}" if sent.get("id") else None


class WawebEvent(BaseModel):
    session: str
    event: str  # message | status
    status: str | None = None
    id: str | None = None
    direction: str | None = None
    phone: str | None = None
    name: str | None = None
    text: str | None = None
    timestamp: int | None = None


@router.post("")
def receive(ev: WawebEvent, db: Session = Depends(get_db), x_waweb_secret: str = Header(default="")):
    secret = get_settings().waweb_secret
    if not secret or not hmac.compare_digest(x_waweb_secret, secret):
        raise HTTPException(401, "no autorizado")
    tenant = db.scalar(select(Tenant).where(Tenant.slug == ev.session))
    if tenant is None:
        raise HTTPException(404, "cliente desconocido")
    sess = session_for(db, tenant.id)
    if sess is None:
        sess = WhatsAppWebSession(tenant_id=tenant.id)
        db.add(sess)
    if ev.event == "status":
        sess.status = ev.status or "none"
        sess.phone = ev.phone if ev.status == "connected" else sess.phone
        sess.updated_at = datetime.now(timezone.utc)
        db.commit()
        return {"stored": 0}
    if ev.event != "message" or not ev.phone or ev.text is None or ev.direction not in ("in", "out"):
        raise HTTPException(422, "evento no válido")
    phone = "".join(ch for ch in ev.phone if ch.isdigit())
    contact = get_or_create_contact(db, tenant.id, phone=phone, name=ev.name)
    conv = open_conversation(db, tenant.id, contact, "whatsapp")
    # Los mensajes que escribe la empresa desde el propio móvil también entran (direction=out),
    # para que la conversación quede completa en la consola.
    stored = add_message(db, conv, ev.direction, ev.text, f"waweb:{ev.id}" if ev.id else None)
    db.commit()
    return {"stored": int(stored is not None)}
