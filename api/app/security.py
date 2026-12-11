"""Autenticación: clave de administración, clave de cliente (integraciones) y sesión de agente (consola)."""

import hashlib
import hmac
import time

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import Agent, Tenant


def require_admin(x_admin_key: str = Header()) -> None:
    if not hmac.compare_digest(x_admin_key, get_settings().admin_api_key):
        raise HTTPException(status_code=401, detail="Clave de administración no válida")


def _secret() -> bytes:
    s = get_settings()
    return (s.secret_key or hashlib.sha256(("sesiones:" + s.admin_api_key).encode()).hexdigest()).encode()


def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()


def issue_agent_token(agent: Agent) -> str:
    expires = int(time.time()) + get_settings().session_hours * 3600
    payload = f"{agent.id}.{expires}"
    return f"{payload}.{_sign(payload)}"


def _agent_from_token(token: str, db: Session) -> Agent | None:
    try:
        agent_id, expires, sig = token.split(".")
        if not hmac.compare_digest(sig, _sign(f"{agent_id}.{expires}")) or int(expires) < time.time():
            return None
        agent = db.get(Agent, int(agent_id))
    except ValueError:
        return None
    if agent is None or not agent.active or not agent.tenant.active:
        return None
    return agent


def current_agent(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> Agent:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Inicia sesión")
    agent = _agent_from_token(authorization[7:].strip(), db)
    if agent is None:
        raise HTTPException(status_code=401, detail="Sesión caducada o no válida")
    return agent


def current_admin(agent: Agent = Depends(current_agent)) -> Agent:
    if agent.role != "admin":
        raise HTTPException(status_code=403, detail="Solo un administrador de la empresa puede cambiar esto")
    return agent


def current_tenant(x_api_key: str | None = Header(default=None),
                   authorization: str | None = Header(default=None),
                   db: Session = Depends(get_db)) -> Tenant:
    """Cliente de la petición: por sesión de agente (consola) o por clave de cliente (integraciones)."""
    if authorization and authorization.lower().startswith("bearer "):
        agent = _agent_from_token(authorization[7:].strip(), db)
        if agent is not None:
            return agent.tenant
    if x_api_key:
        tenant = db.scalar(select(Tenant).where(Tenant.api_key == x_api_key, Tenant.active.is_(True)))
        if tenant is not None:
            return tenant
    raise HTTPException(status_code=401, detail="Sesión o clave de cliente no válida")
