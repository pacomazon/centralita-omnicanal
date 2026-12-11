import os

os.environ["DATABASE_URL"] = "sqlite:///./test.db"
os.environ["ADMIN_API_KEY"] = "admin-test"
os.environ["WHATSAPP_VERIFY_TOKEN"] = "verify-test"
os.environ["WHATSAPP_APP_SECRET"] = ""
os.environ["EMAIL_POLL_SECONDS"] = "0"
os.environ["WAWEB_URL"] = "http://whatsapp-web:3000"
os.environ["WAWEB_SECRET"] = "waweb-test"
os.environ["VOZ_DIR"] = "./voz-test"
os.environ["VOICEMAIL_POLL_SECONDS"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

ADMIN = {"X-Admin-Key": "admin-test"}


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def tenant(client):
    t = client.post("/admin/tenants", json={"slug": "clinica-sol", "name": "Clínica Sol"}, headers=ADMIN).json()
    client.post(f"/admin/tenants/{t['id']}/numbers", json={"e164": "34910000001"}, headers=ADMIN)
    client.post(f"/admin/tenants/{t['id']}/agents", json={"name": "Ana", "extension": "101"}, headers=ADMIN)
    client.post(f"/admin/tenants/{t['id']}/agents", json={"name": "Luis", "extension": "102"}, headers=ADMIN)
    client.post(f"/admin/tenants/{t['id']}/whatsapp",
                json={"phone_number_id": "PNID1", "display_number": "34600000001", "access_token": "tok"},
                headers=ADMIN)
    return t
