"""Plan contratado de cada cliente: cupos de extensiones, números y llamadas simultáneas."""

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Agent, PhoneNumber, Tenant

LIMIT_MSG = "Has llegado al máximo de {what} de tu plan ({n}). Para ampliarlo, contacta con tu proveedor."


def usage(db: Session, tenant: Tenant) -> dict:
    ext = db.scalar(select(func.count(Agent.id)).where(Agent.tenant_id == tenant.id, Agent.active.is_(True))) or 0
    nums = db.scalar(select(func.count(PhoneNumber.id)).where(PhoneNumber.tenant_id == tenant.id)) or 0
    return {"extensions": {"used": ext, "max": tenant.max_extensions},
            "numbers": {"used": nums, "max": tenant.max_numbers},
            "channels": {"max": tenant.max_channels}}


def check_extension(db: Session, tenant: Tenant) -> None:
    u = usage(db, tenant)["extensions"]
    if u["max"] is not None and u["used"] >= u["max"]:
        raise HTTPException(402, LIMIT_MSG.format(what="extensiones", n=u["max"]))


def check_number(db: Session, tenant: Tenant) -> None:
    u = usage(db, tenant)["numbers"]
    if u["max"] is not None and u["used"] >= u["max"]:
        raise HTTPException(402, LIMIT_MSG.format(what="números", n=u["max"]))
