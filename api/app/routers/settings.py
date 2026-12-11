"""Ajustes de la empresa que hace su administrador desde la consola: Netelip y correo.

Las contraseñas solo se escriben: nunca se devuelven (la respuesta dice si hay una guardada).
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..channels import email as email_channel
from ..db import get_db
from ..models import Agent, EmailAccount, NetelipTrunk
from ..security import current_admin
from .freeswitch import normalize_number

router = APIRouter(prefix="/settings", tags=["ajustes"])


class NetelipIn(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str | None = Field(default=None, max_length=200)  # vacío = mantener la guardada
    host: str = Field(default="sip.netelip.com", max_length=255)
    caller_id: str | None = Field(default=None, max_length=20)
    active: bool = True


class EmailIn(BaseModel):
    address: str = Field(pattern=r"^[^@\s]+@[^@\s]+$")
    display_name: str | None = None
    imap_host: str
    imap_port: int = 993
    imap_security: str = Field(default="ssl", pattern=r"^(ssl|starttls|none)$")
    smtp_host: str
    smtp_port: int = 587
    smtp_security: str = Field(default="starttls", pattern=r"^(ssl|starttls|none)$")
    username: str
    password: str | None = None  # vacío = mantener la guardada


def _netelip_out(t: NetelipTrunk | None) -> dict | None:
    if t is None:
        return None
    return {"host": t.host, "username": t.username, "has_password": bool(t.password), "caller_id": t.caller_id,
            "active": t.active, "status": t.status, "status_at": t.status_at}


@router.get("/netelip")
def get_netelip(admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    return _netelip_out(db.scalar(select(NetelipTrunk).where(NetelipTrunk.tenant_id == admin.tenant_id)))


@router.put("/netelip")
def put_netelip(data: NetelipIn, admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    t = db.scalar(select(NetelipTrunk).where(NetelipTrunk.tenant_id == admin.tenant_id))
    if t is None:
        if not data.password:
            raise HTTPException(422, "Falta la contraseña SIP de Netelip")
        t = NetelipTrunk(tenant_id=admin.tenant_id, username="", password="")
        db.add(t)
    t.username = data.username.strip()
    t.host = data.host.strip() or "sip.netelip.com"
    t.caller_id = normalize_number(data.caller_id) if data.caller_id else None
    t.active = data.active
    if data.password:
        t.password = data.password
    t.status = "PENDIENTE"
    db.commit()
    db.refresh(t)
    return _netelip_out(t)


@router.delete("/netelip")
def delete_netelip(admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    t = db.scalar(select(NetelipTrunk).where(NetelipTrunk.tenant_id == admin.tenant_id))
    if t is not None:
        db.delete(t)
        db.commit()
    return {"deleted": t is not None}


def _email_out(e: EmailAccount | None) -> dict | None:
    if e is None:
        return None
    return {"address": e.address, "display_name": e.display_name, "imap_host": e.imap_host,
            "imap_port": e.imap_port, "imap_security": e.imap_security, "smtp_host": e.smtp_host,
            "smtp_port": e.smtp_port, "smtp_security": e.smtp_security, "username": e.username,
            "has_password": bool(e.password), "last_error": e.last_error}


@router.get("/email")
def get_email(admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    return _email_out(db.scalar(select(EmailAccount).where(EmailAccount.tenant_id == admin.tenant_id)
                                .order_by(EmailAccount.id)))


@router.put("/email")
def put_email(data: EmailIn, admin: Agent = Depends(current_admin), db: Session = Depends(get_db)):
    e = db.scalar(select(EmailAccount).where(EmailAccount.tenant_id == admin.tenant_id).order_by(EmailAccount.id))
    values = data.model_dump(exclude={"password"})
    values["address"] = values["address"].lower()
    if e is None:
        if not data.password:
            raise HTTPException(422, "Falta la contraseña del buzón")
        e = EmailAccount(tenant_id=admin.tenant_id, password=data.password, **values)
        db.add(e)
    else:
        for k, v in values.items():
            setattr(e, k, v)
        if data.password:
            e.password = data.password
    e.last_error = None
    db.commit()
    db.refresh(e)
    # Prueba de conexión inmediata para que el administrador vea si los datos son correctos.
    try:
        email_channel.poll_account(db, e)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        e.last_error = str(exc)[:1000]
        db.commit()
    return _email_out(e)
