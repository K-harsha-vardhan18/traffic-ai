from fastapi.testclient import TestClient
from traffic_api.main import app

def test_health():
    with TestClient(app) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
