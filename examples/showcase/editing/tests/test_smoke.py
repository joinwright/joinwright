"""Every route answers."""

from app.main import app
from fastapi.testclient import TestClient

ROUTES = [
    # every route the smoke test calls
    "/health",
]


def test_routes_answer() -> None:
    client = TestClient(app)
    for route in ROUTES:
        assert client.get(route).status_code == 200
