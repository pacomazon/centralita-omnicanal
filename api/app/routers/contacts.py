"""Contactos de la empresa: agenda compartida por sus agentes, con importación desde el móvil o Google.

Importación: vCard (.vcf, lo que exportan Android, iPhone/iCloud y Google Contactos) o CSV (Google Contactos,
Outlook o una hoja de cálculo con columnas de nombre, teléfono y correo).
"""

import csv
import io
import quopri
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..inbox import open_conversation
from ..models import Agent, Contact, Conversation, Message, Tenant
from ..security import current_tenant
from .freeswitch import normalize_number
from .inbox import ReplyIn, reply

router = APIRouter(tags=["contactos"])

MAX_IMPORT_BYTES = 5 * 1024 * 1024


class ContactIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=255)
    company: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=5000)


def contact_out(c: Contact) -> dict:
    return {"id": c.id, "name": c.name, "phone": c.phone, "email": c.email, "company": c.company,
            "notes": c.notes, "created_at": c.created_at}


def _clean(v: str | None) -> str | None:
    v = (v or "").strip()
    return v or None


def _get(db: Session, tenant: Tenant, contact_id: int) -> Contact:
    c = db.get(Contact, contact_id)
    if c is None or c.tenant_id != tenant.id:
        raise HTTPException(404, "Contacto no encontrado")
    return c


def _check_unique(db: Session, tenant: Tenant, phone: str | None, exclude: int | None = None) -> None:
    if not phone:
        return
    q = select(Contact.id).where(Contact.tenant_id == tenant.id, Contact.phone == phone)
    if exclude:
        q = q.where(Contact.id != exclude)
    if db.scalar(q):
        raise HTTPException(409, "Ya hay un contacto con ese teléfono")


@router.get("/contacts")
def list_contacts(q: str = "", limit: int = 500, tenant: Tenant = Depends(current_tenant),
                  db: Session = Depends(get_db)):
    query = select(Contact).where(Contact.tenant_id == tenant.id)
    if q.strip():
        like = f"%{q.strip().lower()}%"
        digits = re.sub(r"\D", "", q)
        conds = [func.lower(Contact.name).like(like), func.lower(Contact.email).like(like),
                 func.lower(Contact.company).like(like)]
        if digits:
            conds.append(Contact.phone.like(f"%{digits}%"))
        query = query.where(or_(*conds))
    query = query.order_by(func.coalesce(func.lower(Contact.name), "~"), Contact.phone)
    return [contact_out(c) for c in db.scalars(query.limit(max(1, min(limit, 5000))))]


@router.post("/contacts", status_code=201)
def create_contact(data: ContactIn, tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    phone = normalize_number(data.phone or "") or None
    if not (_clean(data.name) or phone or _clean(data.email)):
        raise HTTPException(422, "Pon al menos un nombre, un teléfono o un correo")
    _check_unique(db, tenant, phone)
    c = Contact(tenant_id=tenant.id, name=_clean(data.name), phone=phone, email=_clean(data.email),
                company=_clean(data.company), notes=_clean(data.notes))
    db.add(c)
    db.commit()
    return contact_out(c)


@router.patch("/contacts/{contact_id}")
def update_contact(contact_id: int, data: ContactIn, tenant: Tenant = Depends(current_tenant),
                   db: Session = Depends(get_db)):
    c = _get(db, tenant, contact_id)
    fields = data.model_dump(exclude_unset=True)
    if "phone" in fields:
        phone = normalize_number(fields["phone"] or "") or None
        _check_unique(db, tenant, phone, exclude=c.id)
        c.phone = phone
    for key in ("name", "email", "company", "notes"):
        if key in fields:
            setattr(c, key, _clean(fields[key]))
    db.commit()
    return contact_out(c)


@router.delete("/contacts/{contact_id}", status_code=204)
def delete_contact(contact_id: int, tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    """Borra el contacto y su historial (conversaciones y mensajes)."""
    c = _get(db, tenant, contact_id)
    conv_ids = list(db.scalars(select(Conversation.id).where(Conversation.contact_id == c.id)))
    if conv_ids:
        db.execute(delete(Message).where(Message.conversation_id.in_(conv_ids)))
        db.execute(delete(Conversation).where(Conversation.id.in_(conv_ids)))
    db.delete(c)
    db.commit()


@router.post("/contacts/{contact_id}/whatsapp", status_code=201)
def whatsapp_contact(contact_id: int, data: ReplyIn, tenant: Tenant = Depends(current_tenant),
                     db: Session = Depends(get_db)):
    """Escribe por WhatsApp a un contacto (abre su conversación si no la tiene)."""
    c = _get(db, tenant, contact_id)
    if not c.phone:
        raise HTTPException(422, "El contacto no tiene teléfono")
    conv = open_conversation(db, tenant.id, c, "whatsapp")
    db.flush()
    msg = reply(conv.id, data, tenant, db)
    return {"conversation_id": conv.id, **msg}


@router.get("/agents/directory")
def agents_directory(tenant: Tenant = Depends(current_tenant), db: Session = Depends(get_db)):
    """Extensiones de la empresa, para las llamadas internas."""
    agents = db.scalars(select(Agent).where(Agent.tenant_id == tenant.id, Agent.active.is_(True))
                        .order_by(Agent.extension))
    return [{"extension": a.extension, "name": a.name} for a in agents]


# --------------------------------------------------------------------------- importación

def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16"):
        try:
            text = raw.decode(enc)
            if "\x00" not in text:
                return text
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def parse_vcards(text: str) -> list[dict]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    unfolded: list[str] = []
    for line in lines:  # líneas que continúan la anterior (espacio inicial o quoted-printable con '=')
        if line[:1] in (" ", "\t") and unfolded:
            unfolded[-1] += line[1:]
        elif unfolded and "QUOTED-PRINTABLE" in unfolded[-1].upper() and unfolded[-1].endswith("="):
            unfolded[-1] = unfolded[-1][:-1] + line
        else:
            unfolded.append(line)
    cards, cur = [], None
    for line in unfolded:
        up = line.strip().upper()
        if up == "BEGIN:VCARD":
            cur = {"phones": [], "emails": []}
            continue
        if up == "END:VCARD":
            if cur is not None:
                cards.append(cur)
            cur = None
            continue
        if cur is None or ":" not in line:
            continue
        head, value = line.split(":", 1)
        parts = head.split(";")
        key = parts[0].split(".")[-1].upper()  # "item1.TEL" -> TEL
        params = ";".join(parts[1:]).upper()
        if "QUOTED-PRINTABLE" in params:
            charset = re.search(r"CHARSET=([\w-]+)", params)
            value = quopri.decodestring(value.encode()).decode(charset.group(1) if charset else "utf-8", "replace")
        value = value.replace("\\,", ",").replace("\\;", ";").replace("\\n", " ").strip()
        if key == "FN":
            cur["name"] = value
        elif key == "N" and not cur.get("name"):
            p = value.split(";")
            cur["n"] = " ".join(x for x in (p[1] if len(p) > 1 else "", p[0]) if x).strip()
        elif key == "TEL":
            pref = "PREF" in params or "CELL" in params
            cur["phones"].insert(0, value) if pref else cur["phones"].append(value)
        elif key == "EMAIL":
            cur["emails"].append(value)
        elif key == "ORG":
            cur["company"] = value.split(";")[0].strip()
    out = []
    for c in cards:
        out.append({"name": c.get("name") or c.get("n"), "phone": c["phones"][0] if c["phones"] else None,
                    "email": c["emails"][0] if c["emails"] else None, "company": c.get("company")})
    return out


def _find(row: dict, *tests) -> str | None:
    for key, value in row.items():
        k = (key or "").strip().lower()
        if value and all(t(k) for t in tests):
            return str(value).split(":::")[0].strip()
    return None


def parse_csv(text: str) -> list[dict]:
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    out = []
    for row in csv.DictReader(io.StringIO(text), dialect=dialect):
        has = lambda *w: (lambda k: any(x in k for x in w))  # noqa: E731
        name = _find(row, lambda k: k in ("name", "nombre", "nombre completo", "full name", "display name"))
        if not name:
            first = _find(row, has("first name", "given name", "nombre")) or ""
            last = _find(row, has("last name", "family name", "apellido")) or ""
            name = f"{first} {last}".strip() or None
        phone = (_find(row, has("phone", "teléfono", "telefono"), has("value", "valor"))
                 or _find(row, has("mobile", "móvil", "movil", "celular"))
                 or _find(row, has("phone", "teléfono", "telefono"), lambda k: "type" not in k and "tipo" not in k))
        email = (_find(row, has("e-mail", "email", "correo"), has("value", "valor"))
                 or _find(row, has("e-mail", "email", "correo"),
                          lambda k: "type" not in k and "tipo" not in k and "display" not in k))
        company = _find(row, has("organization name", "organización", "organizacion", "company", "empresa"))
        out.append({"name": name, "phone": phone, "email": email, "company": company})
    return out


@router.post("/contacts/import")
async def import_contacts(request: Request, tenant: Tenant = Depends(current_tenant),
                          db: Session = Depends(get_db)):
    """Cuerpo: el fichero tal cual (.vcf o .csv). Une por teléfono (o correo) con los contactos que ya hay."""
    raw = await request.body()
    if not raw:
        raise HTTPException(422, "El fichero está vacío")
    if len(raw) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "El fichero es demasiado grande (máximo 5 MB)")
    text = _decode(raw)
    rows = parse_vcards(text) if "BEGIN:VCARD" in text.upper() else parse_csv(text)
    created = updated = skipped = 0
    seen: set[str] = set()
    for r in rows:
        phone = normalize_number(r.get("phone") or "") or None
        email = _clean(r.get("email"))
        name = _clean(r.get("name"))
        company = _clean(r.get("company"))
        if not (phone or email):
            skipped += 1
            continue
        key = phone or email.lower()
        if key in seen:
            skipped += 1
            continue
        seen.add(key)
        existing = None
        if phone:
            existing = db.scalar(select(Contact).where(Contact.tenant_id == tenant.id, Contact.phone == phone))
        if existing is None and email:
            existing = db.scalar(select(Contact).where(Contact.tenant_id == tenant.id,
                                                       func.lower(Contact.email) == email.lower()))
        if existing is None:
            db.add(Contact(tenant_id=tenant.id, name=name, phone=phone, email=email, company=company))
            created += 1
            continue
        changed = False
        for attr, val in (("name", name), ("email", email), ("company", company), ("phone", phone)):
            if val and not getattr(existing, attr):
                setattr(existing, attr, val)
                changed = True
        updated += changed
        skipped += not changed
    db.commit()
    return {"created": created, "updated": updated, "skipped": skipped, "total": len(rows)}
