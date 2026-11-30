import base64
import hashlib
import hmac
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.twilio_whatsapp import TwilioConfig, extract_message, signature_is_valid, twiml_reply
from app.whatsapp import UNSUPPORTED_MESSAGE_REPLY

CONFIG = TwilioConfig(auth_token="test-auth-token", webhook_url="https://demo.example.com/webhooks/twilio")
CUSTOMER = "whatsapp:+593990000001"


def form(message_id: str, text: str, sender: str = CUSTOMER, **extra) -> dict[str, str]:
    """Same fields Twilio posts for an incoming WhatsApp message."""
    return {
        "MessageSid": message_id,
        "From": sender,
        "To": "whatsapp:+14155238886",
        "Body": text,
        "NumMedia": "0",
        **extra,
    }


def sign(params: dict[str, str], token: str = CONFIG.auth_token, url: str = CONFIG.webhook_url) -> str:
    payload = url + "".join(name + params[name] for name in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()).decode()


def post(client, params, signature=None):
    return client.post(
        "/webhooks/twilio",
        content=urlencode(params),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Twilio-Signature": signature if signature is not None else sign(params),
        },
    )


@pytest.fixture
def client(settings):
    with_twilio = settings.__class__(**{**settings.__dict__, "twilio": CONFIG})
    return TestClient(create_app(with_twilio))


def test_a_message_gets_an_answer_and_builds_an_order(client):
    response = post(client, form("SM1", "Quiero 2 seco de pollo"))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    assert "<Response><Message>" in response.text
    assert "$17.00" in response.text


def test_the_conversation_continues_across_messages(client):
    post(client, form("SM1", "Quiero 1 limonada"))
    response = post(client, form("SM2", "Confirmo a nombre de Ana a las 19:00"))

    assert "confirmado" in response.text


def test_each_phone_number_has_its_own_conversation(client):
    post(client, form("SM1", "Quiero 1 limonada"))
    response = post(client, form("SM2", "Confirmo a nombre de Luis a las 19:00", sender="whatsapp:+593990000002"))

    assert "confirmado" not in response.text


def test_media_without_text_gets_a_polite_answer(client):
    response = post(client, form("SM1", "", NumMedia="1", MediaUrl0="https://example.com/photo.jpg"))

    assert UNSUPPORTED_MESSAGE_REPLY in response.text


@pytest.mark.parametrize("signature", ["", "not-a-real-signature"])
def test_unsigned_or_forged_requests_are_rejected(client, signature):
    assert post(client, form("SM1", "hola"), signature=signature).status_code == 401


def test_a_signature_for_another_url_is_rejected(client):
    params = form("SM1", "hola")
    signature = sign(params, url="https://attacker.example.com/webhooks/twilio")

    assert post(client, params, signature=signature).status_code == 401


def test_events_without_a_message_get_an_empty_response(client):
    params = {"MessageStatus": "delivered", "AccountSid": "AC123"}

    response = post(client, params)

    assert response.status_code == 200
    assert "<Message>" not in response.text


def test_twilio_routes_do_not_exist_when_not_configured(settings):
    client = TestClient(create_app(settings))
    assert client.post("/webhooks/twilio").status_code == 404


def test_replies_are_escaped_and_trimmed_for_whatsapp():
    reply = twiml_reply("Total <b>& más</b>" + "x" * 2000)

    message = reply.split("<Message>")[1].split("</Message>")[0]
    assert message.startswith("Total &lt;b&gt;&amp; más&lt;/b&gt;")
    assert message.count("x") == 1600 - len("Total <b>& más</b>")


def test_signature_matches_twilios_official_validator():
    # Example request from Twilio's "Webhooks security" documentation; the expected
    # signature was produced by twilio.request_validator.RequestValidator.
    params = {
        "CallSid": "CA1234567890ABCDE",
        "Caller": "+12349013030",
        "Digits": "1234",
        "From": "+12349013030",
        "To": "+18005551212",
    }
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"

    assert signature_is_valid("12345", url, params, "0/KCTR6DLpKmkAf8muzZqo1nDgQ=")


def test_extract_message_needs_an_id_and_a_sender():
    assert extract_message({"Body": "hola"}) is None
    assert extract_message(form("SM1", "  hola  ")).text == "hola"
