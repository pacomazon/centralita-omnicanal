from app.channels import whatsapp
from app.routers.freeswitch import normalize_number

from .conftest import ADMIN


def wa_payload(msg_id="wamid.1", text="Hola, quiero cita"):
    return {"entry": [{"changes": [{"value": {
        "metadata": {"phone_number_id": "PNID1"},
        "contacts": [{"wa_id": "34611222333", "profile": {"name": "Marta"}}],
        "messages": [{"from": "34611222333", "id": msg_id, "type": "text", "text": {"body": text}}],
    }}]}]}


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_admin_requires_key(client):
    assert client.post("/admin/tenants", json={"slug": "x1", "name": "X"},
                       headers={"X-Admin-Key": "mala"}).status_code == 401


def test_duplicate_tenant_conflict(client, tenant):
    r = client.post("/admin/tenants", json={"slug": "clinica-sol", "name": "Otra"}, headers=ADMIN)
    assert r.status_code == 409


def test_whatsapp_verify(client):
    ok = client.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "verify-test",
                                                  "hub.challenge": "123"})
    assert ok.text == "123"
    bad = client.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "x",
                                                   "hub.challenge": "123"})
    assert bad.status_code == 403


def test_whatsapp_inbound_creates_conversation_and_dedupes(client, tenant):
    assert client.post("/webhooks/whatsapp", json=wa_payload()).json() == {"stored": 1}
    assert client.post("/webhooks/whatsapp", json=wa_payload()).json() == {"stored": 0}
    client.post("/webhooks/whatsapp", json=wa_payload("wamid.2", "¿Mañana a las 10?"))
    key = {"X-Api-Key": tenant["api_key"]}
    convs = client.get("/conversations", headers=key).json()
    assert len(convs) == 1
    assert convs[0]["channel"] == "whatsapp" and convs[0]["contact"]["name"] == "Marta"
    msgs = client.get(f"/conversations/{convs[0]['id']}/messages", headers=key).json()
    assert [m["body"] for m in msgs] == ["Hola, quiero cita", "¿Mañana a las 10?"]


def test_tenant_isolation(client, tenant):
    client.post("/webhooks/whatsapp", json=wa_payload())
    other = client.post("/admin/tenants", json={"slug": "otra", "name": "Otra"}, headers=ADMIN).json()
    key = {"X-Api-Key": other["api_key"]}
    assert client.get("/conversations", headers=key).json() == []
    conv_id = client.get("/conversations", headers={"X-Api-Key": tenant["api_key"]}).json()[0]["id"]
    assert client.get(f"/conversations/{conv_id}/messages", headers=key).status_code == 404


def test_reply_by_whatsapp(client, tenant, monkeypatch):
    sent = {}

    def fake_send(account, to, body):
        sent.update(to=to, body=body, pnid=account.phone_number_id)
        return "wamid.out1"

    monkeypatch.setattr(whatsapp, "send_text", fake_send)
    client.post("/webhooks/whatsapp", json=wa_payload())
    key = {"X-Api-Key": tenant["api_key"]}
    conv_id = client.get("/conversations", headers=key).json()[0]["id"]
    r = client.post(f"/conversations/{conv_id}/messages", json={"body": "Sí, a las 10"}, headers=key)
    assert r.status_code == 201
    assert sent == {"to": "34611222333", "body": "Sí, a las 10", "pnid": "PNID1"}


def test_freeswitch_directory(client, tenant):
    r = client.post("/freeswitch/xml", data={"section": "directory", "user": "101", "domain": "clinica-sol"})
    assert 'user id="101"' in r.text and 'name="password"' in r.text and 'value="clinica-sol"' in r.text
    r = client.post("/freeswitch/xml", data={"section": "directory", "user": "999", "domain": "clinica-sol"})
    assert 'status="not found"' in r.text


def test_freeswitch_inbound_rings_all_agents(client, tenant):
    r = client.post("/freeswitch/xml", data={"section": "dialplan", "Hunt-Context": "public",
                                             "Hunt-Destination-Number": "+34 910 000 001"})
    assert 'data="user/101@clinica-sol,user/102@clinica-sol"' in r.text
    r = client.post("/freeswitch/xml", data={"section": "dialplan", "Hunt-Context": "public",
                                             "Hunt-Destination-Number": "34919999999"})
    assert 'data="404"' in r.text


def test_freeswitch_outbound(client, tenant):
    internal = client.post("/freeswitch/xml", data={"section": "dialplan", "Hunt-Context": "clinica-sol",
                                                    "Hunt-Destination-Number": "102"})
    assert 'data="user/102@clinica-sol"' in internal.text
    external = client.post("/freeswitch/xml", data={"section": "dialplan", "Hunt-Context": "clinica-sol",
                                                    "Hunt-Destination-Number": "611222333"})
    assert "sofia/external/34611222333@kamailio:5060" in external.text
    assert "effective_caller_id_number=34910000001" in external.text


def test_normalize_number():
    assert normalize_number("+34 611 22 23 33") == "34611222333"
    assert normalize_number("0034611222333") == "34611222333"
    assert normalize_number("611222333") == "34611222333"
