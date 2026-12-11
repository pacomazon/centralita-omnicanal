"""WhatsApp por QR: vinculación desde Ajustes, mensajes entrantes por webhook y respuestas desde la consola."""

from app.channels import waweb

from .test_netelip import _admin_session, _agent_session

SECRET = {"X-Waweb-Secret": "waweb-test"}


class FakeConnector:
    def __init__(self):
        self.status = "none"
        self.sent = []

    def __call__(self, method, path, json=None):
        if path.endswith("/messages"):
            if self.status != "connected":
                raise waweb.WawebError("WhatsApp no está conectado")
            self.sent.append((path, json))
            return {"id": f"MSG{len(self.sent)}"}
        if method == "POST":
            self.status = "qr"
        if method == "DELETE":
            self.status = "none"
        qr = "data:image/png;base64,AAA" if self.status == "qr" else None
        return {"id": path.split("/")[2], "status": self.status, "qr": qr,
                "phone": "34600999888" if self.status == "connected" else None}


def test_qr_link_receive_and_reply(client, tenant, monkeypatch):
    fake = FakeConnector()
    monkeypatch.setattr(waweb, "_call", fake)
    adm = _admin_session(client)
    assert client.get("/settings/whatsapp-qr", headers=_agent_session(client)).status_code == 403
    assert client.get("/settings/whatsapp-qr", headers=adm).json()["status"] == "none"

    r = client.post("/settings/whatsapp-qr", headers=adm).json()
    assert r["status"] == "qr" and r["qr"].startswith("data:image/png")
    assert fake.status == "qr"

    # El webhook exige el secreto
    assert client.post("/webhooks/waweb", json={"session": "clinica-sol", "event": "status",
                                                "status": "connected"}).status_code == 401
    # El móvil escanea el QR: el conector avisa
    fake.status = "connected"
    client.post("/webhooks/waweb", headers=SECRET, json={"session": "clinica-sol", "event": "status",
                                                         "status": "connected", "phone": "34600999888"})
    ch = client.get("/channels", headers=adm).json()
    assert ch["whatsapp"] == {"number": "34600999888", "via": "qr"}

    # Entra un WhatsApp (repetido: solo se guarda una vez)
    ev = {"session": "clinica-sol", "event": "message", "id": "ABC1", "direction": "in",
          "phone": "34611222333", "name": "Marta", "text": "¿Tenéis cita el lunes?"}
    assert client.post("/webhooks/waweb", headers=SECRET, json=ev).json() == {"stored": 1}
    assert client.post("/webhooks/waweb", headers=SECRET, json=ev).json() == {"stored": 0}
    convs = client.get("/conversations?channel=whatsapp", headers=adm).json()
    conv = next(c for c in convs if c["contact"]["phone"] == "34611222333")
    assert conv["contact"]["name"] == "Marta"

    # La respuesta sale por el WhatsApp del QR, no por la Cloud API
    r = client.post(f"/conversations/{conv['id']}/messages", headers=adm, json={"body": "Sí, a las 10"})
    assert r.status_code == 201, r.text
    assert fake.sent == [("/sessions/clinica-sol/messages", {"to": "34611222333", "text": "Sí, a las 10"})]
    # El eco del propio envío (fromMe) no se duplica
    echo = {**ev, "id": "MSG1", "direction": "out", "text": "Sí, a las 10", "name": None}
    assert client.post("/webhooks/waweb", headers=SECRET, json=echo).json() == {"stored": 0}
    # Lo escrito desde el propio móvil sí entra como saliente
    mobile = {**ev, "id": "FROMPHONE", "direction": "out", "text": "Te esperamos", "name": None}
    assert client.post("/webhooks/waweb", headers=SECRET, json=mobile).json() == {"stored": 1}
    msgs = client.get(f"/conversations/{conv['id']}/messages", headers=adm).json()
    assert [(m["direction"], m["body"]) for m in msgs] == [
        ("in", "¿Tenéis cita el lunes?"), ("out", "Sí, a las 10"), ("out", "Te esperamos")]

    # Desvincular: vuelve a la Cloud API que tenga configurada
    assert client.delete("/settings/whatsapp-qr", headers=adm).json()["status"] == "none"
    assert client.get("/channels", headers=adm).json()["whatsapp"]["via"] == "cloud"


def test_qr_connector_down(client, tenant, monkeypatch):
    def down(*a, **k):
        raise waweb.WawebError("No se pudo hablar con el conector de WhatsApp")
    monkeypatch.setattr(waweb, "_call", down)
    r = client.post("/settings/whatsapp-qr", headers=_admin_session(client))
    assert r.status_code == 502 and "conector" in r.json()["detail"]
