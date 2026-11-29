import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.whatsapp import (
    UNSUPPORTED_MESSAGE_REPLY,
    WhatsAppConfig,
    WhatsAppSender,
    extract_delivery_errors,
    extract_messages,
    signature_is_valid,
)

CONFIG = WhatsAppConfig(
    verify_token="verify-me",
    access_token="test-access-token",
    phone_number_id="1234567890",
    app_secret="test-app-secret",
)
CUSTOMER = "593990000001"


def webhook_payload(*messages: dict) -> dict:
    """Same shape Meta sends for incoming WhatsApp messages."""
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": "WABA_ID", "changes": [{"field": "messages", "value": {"messages": list(messages)}}]}],
    }


def text_message(message_id: str, text: str, sender: str = CUSTOMER) -> dict:
    return {"from": sender, "id": message_id, "type": "text", "text": {"body": text}}


def signed(payload: dict, secret: str = CONFIG.app_secret) -> tuple[bytes, dict]:
    body = json.dumps(payload).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-Hub-Signature-256": f"sha256={signature}", "Content-Type": "application/json"}


class RecordingSender:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    def send_text(self, to: str, body: str) -> None:
        self.sent.append((to, body))


@pytest.fixture
def sender():
    return RecordingSender()


@pytest.fixture
def client(settings, sender):
    with_whatsapp = settings.__class__(**{**settings.__dict__, "whatsapp": CONFIG})
    return TestClient(create_app(with_whatsapp, whatsapp_sender=sender))


def test_meta_can_verify_the_webhook(client):
    params = {"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "12345"}
    response = client.get("/webhooks/whatsapp", params=params)
    assert response.status_code == 200
    assert response.text == "12345"


def test_verification_with_a_wrong_token_fails(client):
    params = {"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "12345"}
    assert client.get("/webhooks/whatsapp", params=params).status_code == 403


def test_a_text_message_gets_an_answer_and_builds_an_order(client, sender):
    body, headers = signed(webhook_payload(text_message("wamid.1", "Quiero 2 seco de pollo")))

    response = client.post("/webhooks/whatsapp", content=body, headers=headers)

    assert response.json() == {"received": 1}
    assert sender.sent[0][0] == CUSTOMER
    assert "$17.00" in sender.sent[0][1]


def test_the_conversation_continues_across_messages(client, sender):
    for message_id, text in [("wamid.1", "Quiero 1 limonada"), ("wamid.2", "Confirmo a nombre de Ana a las 19:00")]:
        body, headers = signed(webhook_payload(text_message(message_id, text)))
        client.post("/webhooks/whatsapp", content=body, headers=headers)

    assert "confirmado" in sender.sent[-1][1]


def test_a_repeated_delivery_is_answered_once(client, sender):
    body, headers = signed(webhook_payload(text_message("wamid.same", "¿Cuál es el horario?")))

    client.post("/webhooks/whatsapp", content=body, headers=headers)
    second = client.post("/webhooks/whatsapp", content=body, headers=headers)

    assert second.json() == {"received": 0}
    assert len(sender.sent) == 1


def test_non_text_messages_get_a_polite_answer(client, sender):
    image = {"from": CUSTOMER, "id": "wamid.img", "type": "image", "image": {"id": "media-id"}}
    body, headers = signed(webhook_payload(image))

    client.post("/webhooks/whatsapp", content=body, headers=headers)

    assert sender.sent == [(CUSTOMER, UNSUPPORTED_MESSAGE_REPLY)]


@pytest.mark.parametrize("bad_secret", ["other-secret", None])
def test_unsigned_or_forged_requests_are_rejected(client, sender, bad_secret):
    payload = webhook_payload(text_message("wamid.1", "hola"))
    if bad_secret:
        body, headers = signed(payload, secret=bad_secret)
    else:
        body, headers = json.dumps(payload).encode(), {"Content-Type": "application/json"}

    assert client.post("/webhooks/whatsapp", content=body, headers=headers).status_code == 401
    assert sender.sent == []


def test_status_updates_without_messages_are_ignored():
    payload = {"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.1", "status": "read"}]}}]}]}
    assert extract_messages(payload) == []


def test_signature_check_needs_the_sha256_prefix():
    body = b"{}"
    digest = hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    assert signature_is_valid("secret", body, f"sha256={digest}")
    assert not signature_is_valid("secret", body, digest)


def test_whatsapp_routes_do_not_exist_when_not_configured(settings):
    client = TestClient(create_app(settings))
    assert client.get("/webhooks/whatsapp").status_code == 404


def test_sender_calls_the_graph_api_with_the_expected_request():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers["Authorization"]
        captured["json"] = json.loads(request.content)
        return httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})

    sender = WhatsAppSender(CONFIG, httpx.Client(transport=httpx.MockTransport(handler)))
    sender.send_text(CUSTOMER, "Hola")

    assert captured["url"] == "https://graph.facebook.com/v21.0/1234567890/messages"
    assert captured["auth"] == "Bearer test-access-token"
    assert captured["json"] == {
        "messaging_product": "whatsapp",
        "to": CUSTOMER,
        "type": "text",
        "text": {"body": "Hola"},
    }


def test_failed_deliveries_are_described_without_personal_data():
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "statuses": [
                                {
                                    "id": "wamid.1",
                                    "status": "failed",
                                    "recipient_id": CUSTOMER,
                                    "errors": [
                                        {
                                            "code": 131030,
                                            "title": "Recipient phone number not in allowed list",
                                            "error_data": {"details": "Add the number to the allowed list"},
                                        }
                                    ],
                                },
                                {"id": "wamid.2", "status": "delivered", "recipient_id": CUSTOMER},
                            ]
                        }
                    }
                ]
            }
        ]
    }

    problems = extract_delivery_errors(payload)

    assert problems == ["131030 Recipient phone number not in allowed list Add the number to the allowed list"]
    assert CUSTOMER not in problems[0]
