"""Inicio de sesión de los agentes en la consola unificada.

El agente entra con la empresa (slug), su extensión y su contraseña SIP; la respuesta trae lo que la
consola necesita para registrar el softphone del navegador en FreeSWITCH por WebSocket.
"""

import hmac

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Agent, Tenant
from ..security import current_agent, issue_agent_token

router = APIRouter(prefix="/auth", tags=["consola"])


class LoginIn(BaseModel):
    tenant: str
    extension: str
    password: str


def _session(agent: Agent, token: str | None = None) -> dict:
    t = agent.tenant
    data = {
        "agent": {"id": agent.id, "name": agent.name, "extension": agent.extension, "role": agent.role},
        "tenant": {"slug": t.slug, "name": t.name},
        "sip": {"user": agent.extension, "domain": t.slug, "password": agent.sip_password, "ws_path": "/ws"},
    }
    if token:
        data["token"] = token
    return data


@router.post("/login")
def login(data: LoginIn, db: Session = Depends(get_db)):
    agent = db.scalar(select(Agent).join(Tenant)
                      .where(Tenant.slug == data.tenant.strip().lower(), Tenant.active.is_(True),
                             Agent.extension == data.extension.strip(), Agent.active.is_(True)))
    if agent is None or not hmac.compare_digest(agent.sip_password, data.password):
        raise HTTPException(401, "Empresa, extensión o contraseña incorrectas")
    return _session(agent, issue_agent_token(agent))


@router.get("/me")
def me(agent: Agent = Depends(current_agent)):
    return _session(agent)
