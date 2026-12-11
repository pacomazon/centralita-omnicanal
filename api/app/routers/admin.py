"""API de la plataforma: alta de clientes, números de Netelip, agentes y cuentas de WhatsApp."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import plan
from ..db import get_db
from ..models import Agent, EmailAccount, Partner, PhoneNumber, Tenant, WhatsAppAccount
from ..security import require_admin

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


class PartnerIn(BaseModel):
    name: str
    brand_domain: str | None = None


class TenantIn(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    name: str
    partner_id: int | None = None


class PlanIn(BaseModel):
    max_extensions: int | None = Field(default=None, ge=0, le=10_000)
    max_numbers: int | None = Field(default=None, ge=0, le=10_000)
    max_channels: int | None = Field(default=None, ge=0, le=10_000)


class NumberIn(BaseModel):
    e164: str = Field(pattern=r"^[1-9][0-9]{6,14}$")
    destination: str = Field(default="all_agents", pattern=r"^(all_agents|ext:[0-9]{2,6})$")


class AgentIn(BaseModel):
    name: str
    extension: str = Field(pattern=r"^[0-9]{2,6}$")
    email: str | None = None
    role: str = Field(default="agent", pattern=r"^(agent|admin)$")


class AgentPatch(BaseModel):
    name: str | None = None
    role: str | None = Field(default=None, pattern=r"^(agent|admin)$")
    active: bool | None = None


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
    password: str


class WhatsAppIn(BaseModel):
    phone_number_id: str
    display_number: str
    access_token: str


def _tenant(db: Session, tenant_id: int) -> Tenant:
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(404, "Cliente no encontrado")
    return tenant


def _save(db: Session, obj):
    db.add(obj)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ya existe un registro con esos datos")
    db.refresh(obj)
    return obj


@router.post("/partners", status_code=201)
def create_partner(data: PartnerIn, db: Session = Depends(get_db)):
    p = _save(db, Partner(**data.model_dump()))
    return {"id": p.id, "name": p.name, "brand_domain": p.brand_domain}


@router.post("/tenants", status_code=201)
def create_tenant(data: TenantIn, db: Session = Depends(get_db)):
    t = _save(db, Tenant(**data.model_dump()))
    return {"id": t.id, "slug": t.slug, "name": t.name, "api_key": t.api_key}


@router.get("/tenants")
def list_tenants(db: Session = Depends(get_db)):
    return [{"id": t.id, "slug": t.slug, "name": t.name, "active": t.active, "plan": plan.usage(db, t)}
            for t in db.scalars(select(Tenant).order_by(Tenant.id))]


@router.put("/tenants/{tenant_id}/plan")
def set_plan(tenant_id: int, data: PlanIn, db: Session = Depends(get_db)):
    """Cupos del plan del cliente (vacío = sin límite). No borra nada si ya tiene más de lo nuevo."""
    t = _tenant(db, tenant_id)
    t.max_extensions, t.max_numbers, t.max_channels = data.max_extensions, data.max_numbers, data.max_channels
    db.commit()
    return {"id": t.id, "plan": plan.usage(db, t)}


@router.post("/tenants/{tenant_id}/numbers", status_code=201)
def add_number(tenant_id: int, data: NumberIn, db: Session = Depends(get_db)):
    _tenant(db, tenant_id)
    n = _save(db, PhoneNumber(tenant_id=tenant_id, **data.model_dump()))
    return {"id": n.id, "e164": n.e164, "destination": n.destination}


@router.post("/tenants/{tenant_id}/agents", status_code=201)
def add_agent(tenant_id: int, data: AgentIn, db: Session = Depends(get_db)):
    t = _tenant(db, tenant_id)
    a = _save(db, Agent(tenant_id=tenant_id, **data.model_dump()))
    return {"id": a.id, "extension": a.extension, "sip_user": f"{a.extension}@{t.slug}",
            "sip_password": a.sip_password}


@router.post("/tenants/{tenant_id}/whatsapp", status_code=201)
def add_whatsapp(tenant_id: int, data: WhatsAppIn, db: Session = Depends(get_db)):
    _tenant(db, tenant_id)
    w = _save(db, WhatsAppAccount(tenant_id=tenant_id, **data.model_dump()))
    return {"id": w.id, "phone_number_id": w.phone_number_id}


@router.get("/tenants/{tenant_id}/agents")
def list_agents(tenant_id: int, db: Session = Depends(get_db)):
    t = _tenant(db, tenant_id)
    return [{"id": a.id, "name": a.name, "extension": a.extension, "sip_user": f"{a.extension}@{t.slug}",
             "role": a.role, "active": a.active} for a in t.agents]


@router.patch("/tenants/{tenant_id}/agents/{agent_id}")
def patch_agent(tenant_id: int, agent_id: int, data: AgentPatch, db: Session = Depends(get_db)):
    a = db.get(Agent, agent_id)
    if a is None or a.tenant_id != tenant_id:
        raise HTTPException(404, "Agente no encontrado")
    for k, v in data.model_dump(exclude_none=True).items():
        setattr(a, k, v)
    db.commit()
    return {"id": a.id, "name": a.name, "role": a.role, "active": a.active}


@router.post("/tenants/{tenant_id}/email", status_code=201)
def add_email(tenant_id: int, data: EmailIn, db: Session = Depends(get_db)):
    _tenant(db, tenant_id)
    values = data.model_dump()
    values["address"] = values["address"].lower()
    e = _save(db, EmailAccount(tenant_id=tenant_id, **values))
    return {"id": e.id, "address": e.address}


@router.get("/tenants/{tenant_id}/email")
def list_email(tenant_id: int, db: Session = Depends(get_db)):
    _tenant(db, tenant_id)
    return [{"id": e.id, "address": e.address, "imap_host": e.imap_host, "smtp_host": e.smtp_host,
             "last_uid": e.last_uid, "last_error": e.last_error}
            for e in db.scalars(select(EmailAccount).where(EmailAccount.tenant_id == tenant_id))]


# --------------------------------------------------------------------------- facturación

def _month_range(month: str):
    from datetime import datetime, timezone

    try:
        start = datetime.strptime(month, "%Y-%m").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(422, "Mes con formato AAAA-MM")
    end = start.replace(year=start.year + (start.month == 12), month=start.month % 12 + 1)
    return start, end


@router.get("/billing")
def billing(month: str, format: str = "json", db: Session = Depends(get_db)):
    """Consumo de cada cliente en un mes: plan, extensiones y números activos, y minutos por tipo."""
    import csv
    import io

    from fastapi.responses import Response
    from sqlalchemy import func

    from ..models import CallRecord

    start, end = _month_range(month)
    rows = []
    for t in db.scalars(select(Tenant).order_by(Tenant.id)):
        u = plan.usage(db, t)
        mins = {}
        for kind in ("saliente", "entrante", "interna"):
            q = select(func.count(CallRecord.id), func.coalesce(func.sum(CallRecord.billsec), 0)).where(
                CallRecord.tenant_id == t.id, CallRecord.kind == kind,
                CallRecord.started_at >= start, CallRecord.started_at < end)
            n, secs = db.execute(q).one()
            mins[kind] = {"llamadas": n, "minutos": round((secs or 0) / 60, 1)}
        rows.append({"id": t.id, "cliente": t.name, "slug": t.slug, "activo": t.active,
                     "extensiones": u["extensions"]["used"], "max_extensiones": u["extensions"]["max"],
                     "numeros": u["numbers"]["used"], "max_numeros": u["numbers"]["max"],
                     "llamadas_simultaneas": u["channels"]["max"], **{f"min_{k}": v["minutos"] for k, v in mins.items()},
                     **{f"llamadas_{k}": v["llamadas"] for k, v in mins.items()}})
    if format != "csv":
        return {"month": month, "clientes": rows}
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0]), delimiter=";")
        w.writeheader()
        w.writerows(rows)
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="consumo-{month}.csv"'})


@router.patch("/tenants/{tenant_id}")
def patch_tenant(tenant_id: int, data: dict, db: Session = Depends(get_db)):
    """Activar o desactivar un cliente (desactivado: no entra en la consola ni pasa llamadas)."""
    t = _tenant(db, tenant_id)
    if "active" in data:
        t.active = bool(data["active"])
    if data.get("name"):
        t.name = str(data["name"])[:200]
    db.commit()
    return {"id": t.id, "name": t.name, "active": t.active}
