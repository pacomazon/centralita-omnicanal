import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from .channels import email, waweb, whatsapp
from .config import get_settings
from .db import Base, SessionLocal, engine
from .routers import admin, auth, freeswitch, inbox, settings

logging.basicConfig(level=logging.INFO)

# Cambios de columnas en tablas que ya existían (create_all solo crea tablas nuevas).
# Sustituir por migraciones (Alembic) antes de producción.
_PG_UPGRADES = [
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS subject VARCHAR(500)",
    "ALTER TABLE messages ALTER COLUMN external_id TYPE VARCHAR(255)",
    "ALTER TABLE agents ADD COLUMN IF NOT EXISTS role VARCHAR(10) NOT NULL DEFAULT 'agent'",
]


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            for sql in _PG_UPGRADES:
                conn.execute(text(sql))
    poller = email.Poller(SessionLocal, get_settings().email_poll_seconds)
    poller.start()
    yield
    poller.stop()


app = FastAPI(title="Centralita omnicanal", version="0.2.0", lifespan=lifespan)


@app.get("/health", tags=["sistema"])
def health():
    return {"status": "ok"}


app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(inbox.router)
app.include_router(settings.router)
app.include_router(whatsapp.router)
app.include_router(waweb.router)
app.include_router(freeswitch.router)
