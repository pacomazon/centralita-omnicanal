from .conftest import ADMIN
from .test_telefonia import _admin, _dial

CDR = """<?xml version="1.0"?><cdr><variables><uuid>{uuid}</uuid><tenant_id>1</tenant_id>
<centralita_tipo>{kind}</centralita_tipo><centralita_destino>34600112233</centralita_destino>
<caller_id_number>101</caller_id_number><start_epoch>1796900000</start_epoch><billsec>{secs}</billsec>
<hangup_cause>NORMAL_CLEARING</hangup_cause></variables></cdr>"""


def test_plan_quotas(client, tenant):
    auth = _admin(client)  # 3 extensiones activas: 101, 102 y 1019
    r = client.put("/admin/tenants/1/plan", json={"max_extensions": 3, "max_numbers": 1, "max_channels": 2},
                   headers=ADMIN)
    assert r.json()["plan"]["extensions"] == {"used": 3, "max": 3}
    r = client.post("/telephony/extensions", json={"name": "X", "extension": "200"}, headers=auth)
    assert r.status_code == 402 and "máximo de extensiones" in r.json()["detail"]
    assert client.post("/telephony/numbers", json={"number": "955000222"}, headers=auth).status_code == 402
    assert client.get("/telephony", headers=auth).json()["plan"]["numbers"] == {"used": 1, "max": 1}
    # Desactivar una libera hueco; reactivarla vuelve a contar
    agents = {a["extension"]: a["id"] for a in client.get("/telephony", headers=auth).json()["extensions"]}
    client.patch(f"/telephony/extensions/{agents['102']}", json={"active": False}, headers=auth)
    assert client.post("/telephony/extensions", json={"name": "X", "extension": "200"},
                       headers=auth).status_code == 201
    assert client.patch(f"/telephony/extensions/{agents['102']}", json={"active": True},
                        headers=auth).status_code == 402
    # Llamadas simultáneas: límite en entrantes y salientes, no en internas
    assert "hash clinica-sol externas 2" in _dial(client, "public", "910000001")
    assert "hash clinica-sol externas 2" in _dial(client, "clinica-sol", "600112233")
    assert "limit" not in _dial(client, "clinica-sol", "101")
    assert "486" in _dial(client, "clinica-sol", "limit_exceeded")
    client.put("/admin/tenants/1/plan", json={}, headers=ADMIN)
    assert "limit" not in _dial(client, "public", "910000001")


def test_cdr_and_billing(client, tenant):
    for uuid, kind, secs in (("a1", "saliente", 125), ("a2", "saliente", 55), ("a3", "entrante", 60),
                             ("a1", "saliente", 125)):
        client.post("/freeswitch/cdr", data={"cdr": CDR.format(uuid=uuid, kind=kind, secs=secs)})
    assert client.post("/freeswitch/cdr", data={"cdr": "<cdr><variables/></cdr>"}).json() == {"stored": False}
    r = client.get("/admin/billing?month=2026-12", headers=ADMIN).json()["clientes"][0]
    assert r["min_saliente"] == 3.0 and r["llamadas_saliente"] == 2 and r["min_entrante"] == 1.0
    assert r["extensiones"] == 2 and r["numeros"] == 1
    assert client.get("/admin/billing?month=2026-11", headers=ADMIN).json()["clientes"][0]["llamadas_saliente"] == 0
    csv = client.get("/admin/billing?month=2026-12&format=csv", headers=ADMIN)
    assert csv.headers["content-type"].startswith("text/csv") and "min_saliente" in csv.text
    assert client.get("/admin/billing?month=2026-12").status_code == 422  # sin clave
