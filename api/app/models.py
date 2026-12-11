"""Modelo de datos multi-cliente.

Jerarquía: Partner (opcional, marca blanca) -> Tenant (empresa cliente) -> agentes, números, contactos,
conversaciones. Toda consulta de negocio filtra por tenant_id.
"""

import secrets
from datetime import datetime, timezone

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _token() -> str:
    return secrets.token_urlsafe(32)


class Partner(Base):
    __tablename__ = "partners"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    brand_domain: Mapped[str | None] = mapped_column(String(255), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=_now)


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int | None] = mapped_column(ForeignKey("partners.id"))
    slug: Mapped[str] = mapped_column(String(63), unique=True)  # también es el dominio SIP del cliente
    name: Mapped[str] = mapped_column(String(200))
    api_key: Mapped[str] = mapped_column(String(64), unique=True, default=_token)
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=_now)
    # Plan contratado (lo fija el dueño de la plataforma). None = sin límite.
    max_extensions: Mapped[int | None] = mapped_column()
    max_numbers: Mapped[int | None] = mapped_column()
    max_channels: Mapped[int | None] = mapped_column()  # llamadas simultáneas con el exterior

    agents: Mapped[list["Agent"]] = relationship(back_populates="tenant")


class Agent(Base):
    __tablename__ = "agents"
    __table_args__ = (UniqueConstraint("tenant_id", "extension"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(255))
    extension: Mapped[str] = mapped_column(String(10))
    sip_password: Mapped[str] = mapped_column(String(64), default=lambda: secrets.token_urlsafe(16))
    # agent | admin (el admin configura los canales de su empresa desde la consola)
    role: Mapped[str] = mapped_column(String(10), default="agent", server_default="agent")
    # Desvío de la extensión: none | always (siempre) | noanswer (si no contesta)
    forward_mode: Mapped[str] = mapped_column(String(10), default="none", server_default="none")
    forward_number: Mapped[str | None] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(default=True)

    tenant: Mapped[Tenant] = relationship(back_populates="agents")


class PhoneNumber(Base):
    """Número de Netelip asignado a un cliente."""

    __tablename__ = "phone_numbers"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    e164: Mapped[str] = mapped_column(String(20), unique=True)  # p. ej. 34910000000, sin '+'
    # Destino de las llamadas entrantes: 'all_agents' (suenan todos) o 'ext:<extensión>'.
    destination: Mapped[str] = mapped_column(String(40), default="all_agents")


class NetelipTrunk(Base):
    """Cuenta SIP de Netelip del cliente: FreeSWITCH se registra con ella (troncal por registro)."""

    __tablename__ = "netelip_trunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), unique=True)
    host: Mapped[str] = mapped_column(String(255), default="sip.netelip.com")
    username: Mapped[str] = mapped_column(String(100))
    password: Mapped[str] = mapped_column(Text)
    # Número que se presenta en las salientes (si Netelip lo permite); vacío = el de la cuenta.
    caller_id: Mapped[str | None] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(default=True)
    # Estado del registro según FreeSWITCH (REGED, FAIL_WAIT, TRYING...)
    status: Mapped[str | None] = mapped_column(String(40))
    status_at: Mapped[datetime | None] = mapped_column()

    tenant: Mapped[Tenant] = relationship()

    @property
    def gateway(self) -> str:
        return f"netelip-{self.tenant.slug}"


class WhatsAppAccount(Base):
    __tablename__ = "whatsapp_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    phone_number_id: Mapped[str] = mapped_column(String(40), unique=True)  # id de Meta
    display_number: Mapped[str] = mapped_column(String(20))
    access_token: Mapped[str] = mapped_column(Text)


class EmailAccount(Base):
    """Buzón de correo del cliente: se lee por IMAP y se responde por SMTP."""

    __tablename__ = "email_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    address: Mapped[str] = mapped_column(String(255), unique=True)
    display_name: Mapped[str | None] = mapped_column(String(200))
    imap_host: Mapped[str] = mapped_column(String(255))
    imap_port: Mapped[int] = mapped_column(default=993)
    imap_security: Mapped[str] = mapped_column(String(10), default="ssl")  # ssl | starttls | none
    smtp_host: Mapped[str] = mapped_column(String(255))
    smtp_port: Mapped[int] = mapped_column(default=587)
    smtp_security: Mapped[str] = mapped_column(String(10), default="starttls")  # ssl | starttls | none
    username: Mapped[str] = mapped_column(String(255))
    password: Mapped[str] = mapped_column(Text)
    last_uid: Mapped[int] = mapped_column(default=0)  # último UID IMAP importado
    last_error: Mapped[str | None] = mapped_column(Text)


class Contact(Base):
    __tablename__ = "contacts"
    __table_args__ = (UniqueConstraint("tenant_id", "phone"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(255))
    company: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=_now)


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"))
    channel: Mapped[str] = mapped_column(String(20))  # voice | whatsapp | email | webchat | sms
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | pending | closed
    assigned_agent_id: Mapped[int | None] = mapped_column(ForeignKey("agents.id"))
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)

    contact: Mapped[Contact] = relationship()
    messages: Mapped[list["Message"]] = relationship(back_populates="conversation", order_by="Message.id")


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    direction: Mapped[str] = mapped_column(String(3))  # in | out
    body: Mapped[str] = mapped_column(Text)
    external_id: Mapped[str | None] = mapped_column(String(255), unique=True)  # id del mensaje en el canal
    subject: Mapped[str | None] = mapped_column(String(500))  # solo correo
    media: Mapped[str | None] = mapped_column(String(300))  # p. ej. mensaje de voz: "vm:<fichero>"
    created_at: Mapped[datetime] = mapped_column(default=_now)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class WhatsAppWebSession(Base):
    """WhatsApp vinculado por QR (WhatsApp Web) de un cliente. El conector usa el slug del cliente como id."""

    __tablename__ = "whatsapp_web_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="none")  # none | qr | connected | logged_out ...
    phone: Mapped[str | None] = mapped_column(String(20))
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)


class PhoneSettings(Base):
    """Panel de telefonía de un cliente: horario, locuciones, contestador y desvíos."""

    __tablename__ = "phone_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), unique=True)
    hours_enabled: Mapped[bool] = mapped_column(default=False)
    # {"0": [["09:00","14:00"],["16:00","19:00"]], ...} con 0 = lunes
    hours: Mapped[str] = mapped_column(Text, default="{}")
    timezone: Mapped[str] = mapped_column(String(50), default="Europe/Madrid")
    ring_seconds: Mapped[int] = mapped_column(default=25)
    # Qué hacer si nadie contesta / fuera de horario: voicemail | forward | hangup
    noanswer_action: Mapped[str] = mapped_column(String(10), default="voicemail")
    noanswer_number: Mapped[str | None] = mapped_column(String(20))
    closed_action: Mapped[str] = mapped_column(String(10), default="voicemail")
    closed_number: Mapped[str | None] = mapped_column(String(20))
    # Desvío de todas las llamadas entrantes
    forward_all: Mapped[bool] = mapped_column(default=False)
    forward_all_number: Mapped[str | None] = mapped_column(String(20))
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)


class CallRecord(Base):
    """Registro de cada llamada (CDR que envía FreeSWITCH al colgar), para consumo y facturación."""

    __tablename__ = "call_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    uuid: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(10))  # entrante | saliente | interna
    caller: Mapped[str | None] = mapped_column(String(40))
    destination: Mapped[str | None] = mapped_column(String(40))
    started_at: Mapped[datetime] = mapped_column(index=True)
    billsec: Mapped[int] = mapped_column(default=0)  # segundos hablados
    hangup_cause: Mapped[str | None] = mapped_column(String(40))
