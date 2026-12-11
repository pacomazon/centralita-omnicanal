import io
import os
import shutil
import struct
import time
import wave
from datetime import datetime, timezone

import pytest

from app import voz
from app.db import SessionLocal
from app.models import PhoneSettings
from app.routers.freeswitch import is_open

from .conftest import ADMIN


def _admin(client, ext="1019"):
    a = client.post("/admin/tenants/1/agents", json={"name": "Jefa", "extension": ext, "role": "admin"},
                    headers=ADMIN).json()
    r = client.post("/auth/login", json={"tenant": "clinica-sol", "extension": ext, "password": a["sip_password"]})
    return {"Authorization": "Bearer " + r.json()["token"]}


def _wav(seconds=1.0, rate=8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x01\x00" * int(rate * seconds))
    return buf.getvalue()


def _dial(client, context, dest):
    return client.post("/freeswitch/xml", data={"section": "dialplan", "Hunt-Context": context,
                                                 "Hunt-Destination-Number": dest}).text


@pytest.fixture(autouse=True)
def _voz_limpio():
    shutil.rmtree("./voz-test", ignore_errors=True)
    yield
    shutil.rmtree("./voz-test", ignore_errors=True)


# --------------------------------------------------------------------------- contactos

VCF = """BEGIN:VCARD
VERSION:3.0
FN:Lucía Martín
N:Martín;Lucía;;;
TEL;TYPE=CELL:+34 611 22 33 44
EMAIL;TYPE=INTERNET:lucia@example.com
ORG:Clínica Norte
END:VCARD
BEGIN:VCARD
VERSION:2.1
N;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:P=C3=A9rez;Jorge;;;
TEL;CELL:699887766
END:VCARD
BEGIN:VCARD
VERSION:3.0
FN:Sin datos
END:VCARD
"""

GOOGLE_CSV = ("First Name,Middle Name,Last Name,Organization Name,E-mail 1 - Label,E-mail 1 - Value,"
              "Phone 1 - Label,Phone 1 - Value\n"
              "Marta,,Ruiz,ACME,* Home,marta@acme.es,Mobile,+34 622 000 111 ::: +34 910 000 000\n"
              "Lucía,,Martín,,,,Mobile,611223344\n")


def test_contacts_import_and_crud(client, tenant):
    auth = _admin(client)
    r = client.post("/contacts/import", content=VCF.encode(), headers=auth)
    assert r.json() == {"created": 2, "updated": 0, "skipped": 1, "total": 3}
    r = client.post("/contacts/import", content=GOOGLE_CSV.encode(), headers=auth)
    assert r.json()["created"] == 1  # Lucía ya estaba (mismo móvil)
    people = {c["name"]: c for c in client.get("/contacts", headers=auth).json()}
    assert people["Lucía Martín"]["phone"] == "34611223344"
    assert people["Lucía Martín"]["company"] == "Clínica Norte"
    assert people["Jorge Pérez"]["phone"] == "34699887766"
    assert people["Marta Ruiz"] == {**people["Marta Ruiz"], "phone": "34622000111", "email": "marta@acme.es",
                                    "company": "ACME"}
    assert [c["name"] for c in client.get("/contacts?q=622", headers=auth).json()] == ["Marta Ruiz"]

    c = client.post("/contacts", json={"name": "Nuevo", "phone": "600 000 000"}, headers=auth).json()
    assert client.post("/contacts", json={"phone": "600000000"}, headers=auth).status_code == 409
    c = client.patch(f"/contacts/{c['id']}", json={"notes": "Cliente VIP"}, headers=auth).json()
    assert c["notes"] == "Cliente VIP" and c["phone"] == "34600000000"
    assert client.delete(f"/contacts/{c['id']}", headers=auth).status_code == 204
    assert client.get("/agents/directory", headers=auth).json()[:2] == [
        {"extension": "101", "name": "Ana"}, {"extension": "1019", "name": "Jefa"}]


# --------------------------------------------------------------------------- telefonía

def test_phone_settings_and_dialplan(client, tenant):
    auth = _admin(client)
    agent_only = client.post("/auth/login", json={"tenant": "clinica-sol", "extension": "1019", "password": "x"})
    assert agent_only.status_code == 401
    t = client.get("/telephony", headers=auth).json()
    assert t["settings"]["noanswer_action"] == "voicemail" and t["settings"]["open_now"] is True
    assert [n["number"] for n in t["numbers"]] == ["34910000001"]

    # Nombre de la agenda en el identificador de llamada
    client.post("/contacts", json={"name": "Lucía Martín", "phone": "611223344"}, headers=auth)
    named = client.post("/freeswitch/xml", data={"section": "dialplan", "Hunt-Context": "public",
                                                 "Hunt-Destination-Number": "910000001",
                                                 "Caller-Caller-ID-Number": "+34611223344"}).text
    assert 'effective_caller_id_name=Lucía Martín' in named

    # Normal: bienvenida, suenan todos y, si nadie contesta, contestador
    assert client.put("/telephony/prompts/bienvenida", content=_wav(), headers=auth).json()["seconds"] == 1.0
    assert client.put("/telephony/prompts/bienvenida", content=b"no", headers=auth).status_code == 422
    xml = _dial(client, "public", "910000001")
    assert "locuciones/bienvenida.wav" in xml
    assert "user/101@clinica-sol,user/1019@clinica-sol,user/102@clinica-sol" in xml
    assert 'application="record"' in xml and "buzon/${strftime(%Y%m%d-%H%M%S)}_${caller_id_number}.wav" in xml

    # Fuera de horario (horario vacío = siempre cerrado): sin agentes, al contestador
    body = {**t["settings"], "hours_enabled": True, "hours": {"0": [["09:00", "14:00"]]}}
    body = {k: v for k, v in body.items() if k not in ("open_now", "prompts")}
    assert client.put("/telephony", json={**body, "hours": {"0": [["14:00", "09:00"]]}},
                      headers=auth).status_code == 422
    client.put("/telephony", json={**body, "hours": {}}, headers=auth)
    xml = _dial(client, "public", "910000001")
    assert "user/101" not in xml and 'application="record"' in xml

    # Desvío de todas las llamadas (sin cuenta Netelip sale por el proxy)
    r = client.put("/telephony", json={**body, "hours_enabled": False, "forward_all": True,
                                       "forward_all_number": "600 11 22 33"}, headers=auth)
    assert r.status_code == 200 and r.json()["forward_all_number"] == "34600112233"
    xml = _dial(client, "public", "910000001")
    assert "sofia/external/34600112233@kamailio:5060" in xml and "user/101" not in xml


def test_hours():
    ps = PhoneSettings(hours_enabled=True, timezone="Europe/Madrid",
                       hours='{"0": [["09:00", "14:00"], ["16:00", "19:00"]]}')
    monday_10 = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)  # 10:00 en Madrid
    assert is_open(ps, monday_10)
    assert not is_open(ps, datetime(2026, 12, 7, 14, 0, tzinfo=timezone.utc))  # 15:00
    assert not is_open(ps, datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc))  # martes


def test_extensions_forward_and_numbers(client, tenant):
    auth = _admin(client)
    ext = client.post("/telephony/extensions", json={"name": "Recepción", "extension": "200"}, headers=auth).json()
    assert ext["sip"]["domain"] == "clinica-sol" and ext["sip"]["port"] == 5070 and ext["sip"]["password"]
    assert client.post("/telephony/extensions", json={"name": "X", "extension": "200"},
                       headers=auth).status_code == 409
    # Llamada interna y desvío si no contesta
    assert "user/200@clinica-sol" in _dial(client, "clinica-sol", "200")
    assert client.patch(f"/telephony/extensions/{ext['id']}", json={"forward_mode": "noanswer"},
                        headers=auth).status_code == 422
    client.patch(f"/telephony/extensions/{ext['id']}", json={"forward_mode": "noanswer",
                                                             "forward_number": "699000111"}, headers=auth)
    xml = _dial(client, "clinica-sol", "200")
    assert xml.index("user/200@clinica-sol") < xml.index("sofia/external/34699000111")
    client.patch(f"/telephony/extensions/{ext['id']}", json={"forward_mode": "always"}, headers=auth)
    assert "user/200" not in _dial(client, "clinica-sol", "200")
    old = ext["sip"]["password"]
    assert client.post(f"/telephony/extensions/{ext['id']}/password", headers=auth).json()["sip"]["password"] != old

    # Números: alta, destino a una extensión y borrado
    n = client.post("/telephony/numbers", json={"number": "+34 955 000 222", "destination": "ext:200"},
                    headers=auth).json()
    assert n["number"] == "34955000222"
    assert client.post("/telephony/numbers", json={"number": "955000222"}, headers=auth).status_code == 409
    assert client.patch(f"/telephony/numbers/{n['id']}", json={"destination": "ext:999"},
                        headers=auth).status_code == 422
    client.patch(f"/telephony/extensions/{ext['id']}", json={"forward_mode": "none"}, headers=auth)
    assert "user/200@clinica-sol" in _dial(client, "public", "955000222")
    assert client.delete(f"/telephony/numbers/{n['id']}", headers=auth).status_code == 204
    # Un agente que no es administrador no entra al panel
    a = client.post("/admin/tenants/1/agents", json={"name": "Eva", "extension": "300"}, headers=ADMIN).json()
    tok = client.post("/auth/login", json={"tenant": "clinica-sol", "extension": "300",
                                           "password": a["sip_password"]}).json()["token"]
    assert client.get("/telephony", headers={"Authorization": "Bearer " + tok}).status_code == 403


def test_voicemail_to_inbox(client, tenant):
    auth = _admin(client)
    folder = voz.voicemail_dir("clinica-sol")
    f = folder / "20261211-101500_+34611223344.wav"
    f.write_bytes(_wav(3.2))
    empty = folder / "20261211-101600_699000000.wav"
    empty.write_bytes(_wav(0.2))
    old = time.time() - 30
    for p in (f, empty):
        os.utime(p, (old, old))
    assert voz.import_voicemails(SessionLocal) == 1
    assert voz.import_voicemails(SessionLocal) == 0
    assert not empty.exists()
    conv = client.get("/conversations?channel=voice", headers=auth).json()[0]
    assert conv["contact"]["phone"] == "34611223344"
    msg = client.get(f"/conversations/{conv['id']}/messages", headers=auth).json()[0]
    assert msg["voicemail"] is True and msg["body"] == "🎙️ Mensaje de voz (0:03)"
    audio = client.get(f"/voicemail/{msg['id']}", headers=auth)
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF"
    assert struct.unpack("<I", audio.content[24:28])[0] == 8000
