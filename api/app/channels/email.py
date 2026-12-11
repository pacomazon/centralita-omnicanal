"""Canal de correo: lee los buzones de los clientes por IMAP y responde por SMTP.

Cada correo entrante acaba en la bandeja unificada como un mensaje de una conversación de canal
'email' con el remitente. Las respuestas salen por el SMTP del buzón, encadenadas al hilo original
(In-Reply-To/References) para que el cliente final las vea como respuesta.
"""

import imaplib
import logging
import re
import smtplib
import ssl
import threading
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formataddr, getaddresses, make_msgid, parseaddr
from html import unescape

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..inbox import add_message, get_or_create_contact, open_conversation
from ..models import Conversation, EmailAccount, Message

log = logging.getLogger("centralita.email")

MAX_BODY = 20_000
FETCH_BATCH = 50


# --------------------------------------------------------------------------- lectura (IMAP)

def _imap(account: EmailAccount) -> imaplib.IMAP4:
    ctx = ssl.create_default_context()
    if account.imap_security == "ssl":
        conn = imaplib.IMAP4_SSL(account.imap_host, account.imap_port, ssl_context=ctx, timeout=20)
    else:
        conn = imaplib.IMAP4(account.imap_host, account.imap_port, timeout=20)
        if account.imap_security == "starttls":
            conn.starttls(ssl_context=ctx)
    conn.login(account.username, account.password)
    return conn


def _html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", "", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", html)
    text = unescape(re.sub(r"<[^>]+>", "", html))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def body_text(msg: EmailMessage) -> str:
    """Texto legible del correo: la parte text/plain o, si no hay, el HTML convertido a texto."""
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        content = part.get_content()
    except (LookupError, UnicodeDecodeError):
        content = part.get_payload(decode=True).decode("utf-8", errors="replace")
    if part.get_content_type() == "text/html":
        content = _html_to_text(content)
    attachments = [a.get_filename() or "adjunto" for a in msg.iter_attachments()]
    if attachments:
        content += "\n\n[Adjuntos: " + ", ".join(attachments) + "]"
    return content.strip()[:MAX_BODY]


def store_incoming(db: Session, account: EmailAccount, raw: bytes) -> Message | None:
    """Guarda un correo crudo (RFC 822) en la bandeja. None si ya estaba o es nuestro."""
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    name, sender = parseaddr(str(msg.get("From", "")))
    sender = sender.lower()
    if not sender or sender == account.address.lower():
        return None
    message_id = str(msg.get("Message-ID", "")).strip() or None
    subject = str(msg.get("Subject", "")).strip()[:500] or "(sin asunto)"
    contact = get_or_create_contact(db, account.tenant_id, email=sender, name=name or None)
    conv = open_conversation(db, account.tenant_id, contact, "email")
    stored = add_message(db, conv, "in", body_text(msg) or "(correo sin texto)", message_id)
    if stored is not None:
        stored.subject = subject
    return stored


def poll_account(db: Session, account: EmailAccount) -> int:
    """Importa los correos nuevos del INBOX. Devuelve cuántos ha guardado."""
    stored = 0
    conn = _imap(account)
    try:
        conn.select("INBOX", readonly=True)
        status, data = conn.uid("search", None, f"UID {account.last_uid + 1}:*")
        if status != "OK":
            raise RuntimeError(f"IMAP search: {status}")
        # Con UID n:* el servidor devuelve siempre el último aunque sea menor que n: se filtra.
        uids = sorted(int(u) for u in data[0].split() if int(u) > account.last_uid)
        for uid in uids[:FETCH_BATCH]:
            status, parts = conn.uid("fetch", str(uid), "(BODY.PEEK[])")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
            if status == "OK" and raw and store_incoming(db, account, raw):
                stored += 1
            account.last_uid = uid
        account.last_error = None
        db.commit()
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass
    return stored


def poll_all(session_factory) -> None:
    with session_factory() as db:
        for account in db.scalars(select(EmailAccount)):
            try:
                n = poll_account(db, account)
                if n:
                    log.info("correo: %s mensajes nuevos en %s", n, account.address)
            except Exception as exc:  # noqa: BLE001 - un buzón roto no debe parar al resto
                db.rollback()
                account.last_error = str(exc)[:1000]
                db.commit()
                log.warning("correo: error leyendo %s: %s", account.address, exc)


class Poller:
    """Hilo que revisa los buzones cada `interval` segundos."""

    def __init__(self, session_factory, interval: int):
        self.session_factory = session_factory
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="email-poller", daemon=True)

    def start(self) -> None:
        if self.interval > 0:
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            poll_all(self.session_factory)


# --------------------------------------------------------------------------- envío (SMTP)

def _smtp_send(account: EmailAccount, msg: EmailMessage) -> None:
    ctx = ssl.create_default_context()
    if account.smtp_security == "ssl":
        server = smtplib.SMTP_SSL(account.smtp_host, account.smtp_port, context=ctx, timeout=20)
    else:
        server = smtplib.SMTP(account.smtp_host, account.smtp_port, timeout=20)
        if account.smtp_security == "starttls":
            server.starttls(context=ctx)
    with server:
        if account.username:
            server.login(account.username, account.password)
        server.send_message(msg)


def _build(account: EmailAccount, to: str, subject: str, body: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((account.display_name or "", account.address))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=account.address.rsplit("@", 1)[-1])
    msg.set_content(body)
    return msg


def send_reply(db: Session, account: EmailAccount, conv: Conversation, body: str) -> Message:
    """Responde en el hilo de la conversación y guarda la respuesta."""
    last_in = db.scalar(select(Message)
                        .where(Message.conversation_id == conv.id, Message.direction == "in")
                        .order_by(Message.id.desc()))
    subject = (last_in.subject if last_in and last_in.subject else "Su consulta")
    if not subject.lower().startswith("re:"):
        subject = "Re: " + subject
    msg = _build(account, conv.contact.email, subject, body)
    if last_in and last_in.external_id:
        msg["In-Reply-To"] = last_in.external_id
        msg["References"] = last_in.external_id
    _smtp_send(account, msg)
    out = add_message(db, conv, "out", body, msg["Message-ID"])
    out.subject = subject
    return out


def send_new(db: Session, account: EmailAccount, to: str, subject: str, body: str) -> Message:
    """Correo nuevo iniciado desde la consola: crea (o reutiliza) la conversación con el destinatario."""
    addr = getaddresses([to])[0][1].lower()
    if "@" not in addr:
        raise ValueError("Dirección de correo no válida")
    msg = _build(account, addr, subject or "(sin asunto)", body)
    _smtp_send(account, msg)
    contact = get_or_create_contact(db, account.tenant_id, email=addr)
    conv = open_conversation(db, account.tenant_id, contact, "email")
    out = add_message(db, conv, "out", body, msg["Message-ID"])
    out.subject = msg["Subject"]
    return out
