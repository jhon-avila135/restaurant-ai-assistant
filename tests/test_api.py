import pytest
from fastapi.testclient import TestClient

from app.main import create_app

SESSION = "test-session-0001"


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings))


def chat(client, text, session=SESSION):
    response = client.post("/api/chat", json={"session_id": session, "message": text})
    assert response.status_code == 200
    return response.json()


def test_health_reports_the_demo_mode(client):
    assert client.get("/health").json() == {"status": "ok", "mode": "demo"}


def test_the_chat_page_is_served(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Asistente de pedidos" in response.text


def test_ordering_through_the_api(client):
    data = chat(client, "Quiero 3 papas fritas")
    assert data["order"]["total"] == "$9.00"

    data = chat(client, "Confirmo a nombre de Luis a las 13:15")
    assert data["placed_order"]["total"] == "$9.00"
    assert data["order"]["is_empty"]


def test_conversations_do_not_share_carts(client):
    chat(client, "Quiero 1 limonada", session="session-aaaa-1")
    data = chat(client, "¿Cuál es mi pedido?", session="session-bbbb-2")
    assert data["order"]["is_empty"]


def test_reset_clears_the_conversation(client):
    chat(client, "Quiero 1 limonada")
    client.post("/api/reset", json={"session_id": SESSION})
    assert chat(client, "total")["order"]["is_empty"]


@pytest.mark.parametrize(
    "payload",
    [
        {"session_id": "short", "message": "hola"},
        {"session_id": "bad id with spaces", "message": "hola"},
        {"session_id": SESSION, "message": ""},
        {"session_id": SESSION, "message": "x" * 1001},
    ],
)
def test_invalid_requests_are_rejected(client, payload):
    assert client.post("/api/chat", json=payload).status_code == 422


def test_orders_endpoint_requires_the_admin_token(client):
    chat(client, "Quiero 1 limonada")
    chat(client, "Confirmo a nombre de Ana a las 19:00")

    assert client.get("/api/orders").status_code == 401
    assert client.get("/api/orders", headers={"X-Admin-Token": "wrong"}).status_code == 401
    response = client.get("/api/orders", headers={"X-Admin-Token": "test-admin-token"})
    assert response.status_code == 200
    assert response.json()["orders"][0]["customer_name"] == "Ana"


def test_orders_endpoint_is_disabled_without_an_admin_token(settings):
    no_token = settings.__class__(**{**settings.__dict__, "admin_token": None})
    client = TestClient(create_app(no_token))
    assert client.get("/api/orders").status_code == 404
