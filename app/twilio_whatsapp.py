"""WhatsApp channel through Twilio, for live demos before a business is verified by Meta.

Twilio posts every incoming WhatsApp message to our webhook as a form, and
sends back the TwiML we return as the reply, so no outgoing API call is needed.
"""

import base64
import hashlib
import hmac
import logging
import os
from dataclasses import dataclass
from urllib.parse import parse_qsl
from xml.sax.saxutils import escape

logger = logging.getLogger(__name__)

MAX_TWILIO_WHATSAPP_TEXT = 1600


@dataclass(frozen=True)
class TwilioConfig:
    auth_token: str
    # Public URL Twilio calls. The signature is computed over it, and behind a
    # proxy the URL the app sees can differ (http instead of https), so it is set explicitly.
    webhook_url: str


@dataclass(frozen=True)
class IncomingTwilioMessage:
    message_id: str
    sender: str  # "whatsapp:+593..."
    text: str | None  # None for images, audio and other media without text


def load_twilio_config() -> TwilioConfig | None:
    """Twilio is enabled only when both variables are set."""
    auth_token = os.getenv("TWILIO_AUTH_TOKEN", "")
    webhook_url = os.getenv("TWILIO_WEBHOOK_URL", "")
    if not (auth_token and webhook_url):
        if auth_token or webhook_url:
            logger.warning("Twilio is disabled: set both TWILIO_AUTH_TOKEN and TWILIO_WEBHOOK_URL")
        return None
    return TwilioConfig(auth_token=auth_token, webhook_url=webhook_url)


def parse_form(body: bytes) -> dict[str, str]:
    """Decode the application/x-www-form-urlencoded body Twilio sends."""
    return dict(parse_qsl(body.decode("utf-8"), keep_blank_values=True))


def signature_is_valid(auth_token: str, url: str, params: dict[str, str], signature: str | None) -> bool:
    """Check X-Twilio-Signature so only Twilio can call the webhook.

    Twilio signs the full URL followed by every POST parameter, sorted by name,
    with HMAC-SHA1 and the account auth token, encoded in base64.
    """
    if not signature:
        return False
    payload = url + "".join(name + params[name] for name in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode("utf-8"), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode()
    return hmac.compare_digest(expected, signature)


def extract_message(params: dict[str, str]) -> IncomingTwilioMessage | None:
    """Turn Twilio's form fields into a message; None when it is not a message."""
    message_id = params.get("MessageSid", "")
    sender = params.get("From", "")
    if not message_id or not sender:
        return None
    text = params.get("Body", "").strip() or None
    return IncomingTwilioMessage(message_id=message_id, sender=sender, text=text)


def twiml_reply(text: str) -> str:
    """The XML answer that tells Twilio to send `text` back to the customer."""
    body = escape(text[:MAX_TWILIO_WHATSAPP_TEXT])
    return f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{body}</Message></Response>'
