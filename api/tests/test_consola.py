"""Consola unificada: sesión de agente, correo (IMAP/SMTP simulados) y registro de llamadas."""

from email.message import EmailMessage

import pytest

from app.channels import email as email_channel

from .conftest import ADMIN


def _login(client, ext="101"):
    agents = client.get("/admin/tenants/1/agents", headers=ADMIN).json()
    assert [a["extension"] for a in agents] == ["101", "102"]
    # La contraseña solo se ve al crear el agente: se crea uno nuevo para conocerla.
    a = client.post("/admin/tenants/1/agents", json={"name": "Eva", "extension": ext + "9"}, headers=ADMIN).json()
    r = client.post("/auth/login", json={"tenant": "clinica-sol", "extension": a["extension"],
                                         "password": a["sip_password"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sip"] == {"user": a["extension"], "domain": "clinica-sol", "password": a["sip_password"],
                           "ws_path": "/ws"}
    return {"Authorization": "Bearer " + body["token"]}


def test_login_and_session(client, tenant):
    auth = _login(client)
    assert client.get("/auth/me", headers=auth).json()["agent"]["name"] == "Eva"
    assert client.get("/conversations", headers=auth).status_code == 200
    bad = client.post("/auth/login", json={"tenant": "clinica-sol", "extension": "101", "password": "x"})
    assert bad.status_code == 401
    assert client.get("/conversations", headers={"Authorization": "Bearer 1.9999999999.firma"}).status_code == 401


class FakeIMAP:
    mailbox: dict[int, bytes] = {}

    def __init__(self, *a, **k):
        pass

    def login(self, *a):
        return "OK", []

    def select(self, *a, **k):
        return "OK", []

    def uid(self, cmd, *args):
        if cmd == "search":
            start = int(args[1].split()[1].split(":")[0])
            found = [u for u in self.mailbox if u >= start] or [max(self.mailbox)]
            return "OK", [" ".join(map(str, found)).encode()]
        uid = int(args[0])
        return "OK", [(b"1 (BODY[] {1}", self.mailbox[uid]), b")"]

    def logout(self):
        pass


class FakeSMTP:
    sent: list[EmailMessage] = []

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def starttls(self, **k):
        pass

    def login(self, *a):
        pass

    def send_message(self, msg):
        self.sent.append(msg)


def _mail(uid, sender, subject, body, html=False):
    m = EmailMessage()
    m["From"] = sender
    m["To"] = "info@clinica-sol.es"
    m["Subject"] = subject
    m["Message-ID"] = f"<m{uid}@cliente.es>"
    if html:
        m.set_content("<p>Hola,<br>quiero <b>cita</b></p>", subtype="html")
    else:
        m.set_content(body)
    return m.as_bytes()


@pytest.fixture()
def mailbox(client, tenant, monkeypatch):
    FakeIMAP.mailbox = {1: _mail(1, "Marta Ruiz <marta@cliente.es>", "Cita", "¿Tenéis hueco el lunes?"),
                        2: _mail(2, "pepe@otro.es", "Factura", "", html=True)}
    FakeSMTP.sent = []
    monkeypatch.setattr(email_channel.imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(email_channel.smtplib, "SMTP", FakeSMTP)
    r = client.post("/admin/tenants/1/email", headers=ADMIN, json={
        "address": "Info@clinica-sol.es", "display_name": "Clínica Sol", "imap_host": "imap.x", "smtp_host": "smtp.x",
        "username": "info@clinica-sol.es", "password": "secreto"})
    assert r.status_code == 201, r.text
    return {"X-Api-Key": tenant["api_key"]}


def test_email_inbound_reply_and_new(client, mailbox):
    auth = mailbox
    assert client.post("/email/poll", headers=auth).json() == [{"address": "info@clinica-sol.es", "new": 2}]
    # Segunda pasada: nada nuevo (no duplica aunque el servidor devuelva el último UID).
    assert client.post("/email/poll", headers=auth).json()[0]["new"] == 0

    convs = client.get("/conversations?channel=email", headers=auth).json()
    assert len(convs) == 2
    marta = next(c for c in convs if c["contact"]["email"] == "marta@cliente.es")
    assert marta["contact"]["name"] == "Marta Ruiz"
    assert marta["last"]["subject"] == "Cita"
    pepe = next(c for c in convs if c["contact"]["email"] == "pepe@otro.es")
    assert "quiero cita" in client.get(f"/conversations/{pepe['id']}/messages", headers=auth).json()[0]["body"]

    r = client.post(f"/conversations/{marta['id']}/messages", json={"body": "Sí, a las 10."}, headers=auth)
    assert r.status_code == 201, r.text
    sent = FakeSMTP.sent[-1]
    assert sent["To"] == "marta@cliente.es"
    assert sent["Subject"] == "Re: Cita"
    assert sent["In-Reply-To"] == "<m1@cliente.es>"
    assert "Clínica Sol" in str(sent["From"])

    r = client.post("/conversations/email", headers=auth,
                    json={"to": "nuevo@cliente.es", "subject": "Presupuesto", "body": "Adjunto info"})
    assert r.status_code == 201, r.text
    assert FakeSMTP.sent[-1]["To"] == "nuevo@cliente.es"
    assert len(client.get("/conversations?channel=email", headers=auth).json()) == 3


def test_email_without_mailbox(client, tenant):
    r = client.post("/conversations/email", headers={"X-Api-Key": tenant["api_key"]},
                    json={"to": "a@b.es", "subject": "x", "body": "y"})
    assert r.status_code == 422


def test_call_log_joins_contact_timeline(client, tenant):
    auth = {"X-Api-Key": tenant["api_key"]}
    r = client.post("/calls", headers=auth, json={"direction": "in", "number": "600 111 222",
                                                  "status": "answered", "duration_s": 83, "agent_extension": "101"})
    assert r.status_code == 201, r.text
    assert r.json()["body"] == "📞 Llamada entrante atendida · 1:23 (ext. 101)"
    client.post("/calls", headers=auth, json={"direction": "out", "number": "34600111222", "status": "missed"})
    voice = client.get("/conversations?channel=voice", headers=auth).json()
    assert len(voice) == 1 and voice[0]["contact"]["phone"] == "34600111222"
    msgs = client.get(f"/conversations/{voice[0]['id']}/messages", headers=auth).json()
    assert [m["direction"] for m in msgs] == ["in", "out"]
    # Una llamada no se contesta por escrito
    assert client.post(f"/conversations/{voice[0]['id']}/messages", headers=auth,
                       json={"body": "hola"}).status_code == 422


def test_channels(client, tenant):
    r = client.get("/channels", headers={"X-Api-Key": tenant["api_key"]}).json()
    assert r["voice"] is True and r["whatsapp"] == {"number": "34600000001", "via": "cloud"} and r["email"] == []
