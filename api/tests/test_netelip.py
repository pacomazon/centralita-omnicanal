"""Troncal de Netelip por registro: ajustes del administrador, gateways de FreeSWITCH y enrutado."""

from .conftest import ADMIN


def _admin_session(client):
    a = client.post("/admin/tenants/1/agents", json={"name": "Jefa", "extension": "100", "role": "admin"},
                    headers=ADMIN).json()
    tok = client.post("/auth/login", json={"tenant": "clinica-sol", "extension": "100",
                                           "password": a["sip_password"]}).json()
    assert tok["agent"]["role"] == "admin"
    return {"Authorization": "Bearer " + tok["token"]}


def _agent_session(client, ext="109"):
    a = client.post("/admin/tenants/1/agents", json={"name": "Agente", "extension": ext}, headers=ADMIN).json()
    tok = client.post("/auth/login", json={"tenant": "clinica-sol", "extension": ext,
                                           "password": a["sip_password"]}).json()
    return {"Authorization": "Bearer " + tok["token"]}


def _fs(client, **form):
    return client.post("/freeswitch/xml", data=form).text


def test_only_admin_can_configure(client, tenant):
    assert client.get("/settings/netelip", headers=_agent_session(client)).status_code == 403


def test_netelip_trunk_flow(client, tenant):
    adm = _admin_session(client)
    assert client.get("/settings/netelip", headers=adm).json() is None
    v0 = client.get("/freeswitch/gateways/version").text
    assert client.put("/settings/netelip", headers=adm, json={"username": "u123"}).status_code == 422
    r = client.put("/settings/netelip", headers=adm, json={"username": "u123", "password": "s3cr3t",
                                                           "caller_id": "910 000 001"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["has_password"] is True and "password" not in body and body["caller_id"] == "34910000001"
    v1 = client.get("/freeswitch/gateways/version").text
    assert v1 != v0

    xml = _fs(client, section="directory", purpose="gateways", domain="centralita-troncales", profile="external")
    assert '<gateway name="netelip-clinica-sol">' in xml
    assert '<param name="username" value="u123"/>' in xml and '<param name="password" value="s3cr3t"/>' in xml
    assert '<param name="extension" value="gw-clinica-sol"/>' in xml

    # Cambiar solo el usuario conserva la contraseña; la huella cambia
    client.put("/settings/netelip", headers=adm, json={"username": "u124"})
    assert "s3cr3t" in _fs(client, section="directory", purpose="gateways", domain="centralita-troncales")
    assert client.get("/freeswitch/gateways/version").text != v1

    # Salientes por la cuenta registrada, en formato de Netelip
    xml = _fs(client, section="dialplan", **{"Caller-Context": "clinica-sol",
                                             "Caller-Destination-Number": "+34 600 111 222"})
    assert "sofia/gateway/netelip-clinica-sol/600111222" in xml
    assert "effective_caller_id_number=910000001" in xml
    xml = _fs(client, section="dialplan", **{"Caller-Context": "clinica-sol",
                                             "Caller-Destination-Number": "0044201234567"})
    assert "sofia/gateway/netelip-clinica-sol/0044201234567" in xml

    # Entrantes por la cuenta registrada: suenan los agentes del cliente
    xml = _fs(client, section="dialplan", **{"Caller-Context": "public", "Caller-Destination-Number": "gw-clinica-sol"})
    assert "user/101@clinica-sol" in xml and "user/102@clinica-sol" in xml

    # Estado del registro informado por FreeSWITCH
    client.post("/freeswitch/gateways/status", content="external::netelip-clinica-sol REGED\n")
    assert client.get("/settings/netelip", headers=adm).json()["status"] == "REGED"

    # Desactivar: vuelve a salir por Kamailio y desaparece el gateway
    client.put("/settings/netelip", headers=adm, json={"username": "u124", "active": False})
    assert "netelip-clinica-sol" not in _fs(client, section="directory", purpose="gateways",
                                            domain="centralita-troncales")
    xml = _fs(client, section="dialplan", **{"Caller-Context": "clinica-sol", "Caller-Destination-Number": "600111222"})
    assert "sofia/external/34600111222@" in xml


def test_email_settings_hide_password(client, tenant, monkeypatch):
    from app.channels import email as email_channel
    monkeypatch.setattr(email_channel, "poll_account", lambda db, acc: (_ for _ in ()).throw(OSError("sin red")))
    adm = _admin_session(client)
    r = client.put("/settings/email", headers=adm, json={
        "address": "info@x.es", "imap_host": "imap.x.es", "smtp_host": "smtp.x.es", "username": "info@x.es",
        "password": "clave"})
    assert r.status_code == 200, r.text
    assert r.json()["has_password"] is True and "password" not in r.json()
    assert r.json()["last_error"] == "sin red"
