import hmac

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import Tenant


def require_admin(x_admin_key: str = Header()) -> None:
    if not hmac.compare_digest(x_admin_key, get_settings().admin_api_key):
        raise HTTPException(status_code=401, detail="Clave de administración no válida")


def current_tenant(x_api_key: str = Header(), db: Session = Depends(get_db)) -> Tenant:
    tenant = db.scalar(select(Tenant).where(Tenant.api_key == x_api_key, Tenant.active.is_(True)))
    if tenant is None:
        raise HTTPException(status_code=401, detail="Clave de cliente no válida")
    return tenant
