import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from . import voz
from .channels import email, waweb, whatsapp
from .config import get_settings
from .db import Base, SessionLocal, engine
from .routers import admin, auth, contacts, freeswitch, inbox, settings, telephony

logging.basicConfig(level=logging.INFO)

# Cambios de columnas en tablas que ya existían (create_all solo crea tablas nuevas).
# Sustituir por migraciones (Alembic) antes de producción.
_PG_UPGRADES = [
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS subject VARCHAR(500)",
    "ALTER TABLE messages ALTER COLUMN external_id TYPE VARCHAR(255)",
    "ALTER TABLE agents ADD COLUMN IF NOT EXISTS role VARCHAR(10) NOT NULL DEFAULT 'agent'",
    "ALTER TABLE agents ADD COLUMN IF NOT EXISTS forward_mode VARCHAR(10) NOT NULL DEFAULT 'none'",
    "ALTER TABLE agents ADD COLUMN IF NOT EXISTS forward_number VARCHAR(20)",
    "ALTER TABLE contacts ADD COLUMN IF NOT EXISTS company VARCHAR(200)",
    "ALTER TABLE contacts ADD COLUMN IF NOT EXISTS notes TEXT",
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS media VARCHAR(300)",
    "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS max_extensions INTEGER",
    "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS max_numbers INTEGER",
    "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS max_channels INTEGER",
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
    vm = voz.VoicemailPoller(SessionLocal, get_settings().voicemail_poll_seconds)
    vm.start()
    yield
    poller.stop()
    vm.stop()


app = FastAPI(title="Centralita omnicanal", version="0.2.0", lifespan=lifespan)


@app.get("/health", tags=["sistema"])
def health():
    return {"status": "ok"}


app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(inbox.router)
app.include_router(settings.router)
app.include_router(contacts.router)
app.include_router(telephony.router)
app.include_router(whatsapp.router)
app.include_router(waweb.router)
app.include_router(freeswitch.router)
