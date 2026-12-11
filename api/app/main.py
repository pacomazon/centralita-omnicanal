from contextlib import asynccontextmanager

from fastapi import FastAPI

from .channels import whatsapp
from .db import Base, engine
from .routers import admin, freeswitch, inbox


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Esqueleto: crea las tablas al arrancar. Sustituir por migraciones (Alembic) antes de producción.
    Base.metadata.create_all(engine)
    yield


app = FastAPI(title="Centralita omnicanal", version="0.1.0", lifespan=lifespan)


@app.get("/health", tags=["sistema"])
def health():
    return {"status": "ok"}


app.include_router(admin.router)
app.include_router(inbox.router)
app.include_router(whatsapp.router)
app.include_router(freeswitch.router)
