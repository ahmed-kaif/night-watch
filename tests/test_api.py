from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/health").status_code == 200


def test_unknown_route():
    r = client.get("/nope")
    assert r.status_code == 404
    assert "error" in r.json()
