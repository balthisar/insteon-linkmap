from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from insteon_linkmap.web import create_app

FIXTURE = Path(__file__).parent / "fixtures" / "site"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "*")
    return TestClient(create_app(FIXTURE))


def test_healthz(client):
    assert client.get("/healthz").text == "ok"


def test_state_api(client):
    response = client.get("/api/state")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["meta"]["devices"] == 3
    assert data["meta"]["modem"] == "10.00.01"


def test_index_embeds_data(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Insteon link map" in response.text
    assert "__DATA_JSON__" not in response.text
    assert "Test Dimmer" in response.text


def test_untrusted_ip_is_forbidden(monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "127.0.0.1,::1")
    client = TestClient(create_app(FIXTURE))
    assert client.get("/").status_code == 403


def test_config_error_is_503(tmp_path, monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "*")
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/state").status_code == 503
