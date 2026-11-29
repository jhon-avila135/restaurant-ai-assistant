"""WhatsApp channel through the official WhatsApp Business Cloud API (Meta).

Meta calls our webhook for every incoming message; we answer with the same
assistant used by the web chat and send the reply through the Graph API.
"""

import hashlib
import hmac
import logging
import os
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

GRAPH_API_URL = "https://graph.facebook.com"
MAX_WHATSAPP_TEXT = 4096
UNSUPPORTED_MESSAGE_REPLY = "Por ahora solo puedo leer mensajes de texto. ¿Me escribes tu consulta?"


@dataclass(frozen=True)
class WhatsAppConfig:
    verify_token: str
    access_token: str
    phone_number_id: str
    app_secret: str
    api_version: str = "v21.0"


def load_whatsapp_config() -> WhatsAppConfig | None:
    """WhatsApp is enabled only when every required variable is set."""
    values = {
        "verify_token": os.getenv("WHATSAPP_VERIFY_TOKEN", ""),
        "access_token": os.getenv("WHATSAPP_ACCESS_TOKEN", ""),
        "phone_number_id": os.getenv("WHATSAPP_PHONE_NUMBER_ID", ""),
        "app_secret": os.getenv("WHATSAPP_APP_SECRET", ""),
    }
    if not all(values.values()):
        if any(values.values()):
            missing = sorted(name for name, value in values.items() if not value)
            logger.warning("WhatsApp is disabled: missing %s", ", ".join(missing))
        return None
    return WhatsAppConfig(**values, api_version=os.getenv("WHATSAPP_API_VERSION", "v21.0"))


def signature_is_valid(app_secret: str, body: bytes, signature_header: str | None) -> bool:
    """Check Meta's X-Hub-Signature-256 header so only Meta can call the webhook."""
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.removeprefix("sha256="))


@dataclass(frozen=True)
class IncomingWhatsAppMessage:
    message_id: str
    sender: str
    text: str | None  # None for images, audio, stickers and other non-text messages


def extract_messages(payload: dict) -> list[IncomingWhatsAppMessage]:
    """Pull customer messages out of a webhook payload; status updates are ignored."""
    messages = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for raw in change.get("value", {}).get("messages", []):
                if not raw.get("id") or not raw.get("from"):
                    continue
                text = raw.get("text", {}).get("body") if raw.get("type") == "text" else None
                messages.append(IncomingWhatsAppMessage(raw["id"], raw["from"], text))
    return messages


def extract_delivery_errors(payload: dict) -> list[str]:
    """Describe failed deliveries reported by Meta, without phone numbers or message text."""
    problems = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for status in change.get("value", {}).get("statuses", []):
                if status.get("status") != "failed":
                    continue
                for error in status.get("errors", []) or [{}]:
                    details = error.get("error_data", {}).get("details", "")
                    problems.append(f"{error.get('code')} {error.get('title', '')} {details}".strip())
    return problems


class WhatsAppSender:
    def __init__(self, config: WhatsAppConfig, client: httpx.Client | None = None):
        self._config = config
        self._client = client or httpx.Client(timeout=15)

    def send_text(self, to: str, body: str) -> None:
        url = f"{GRAPH_API_URL}/{self._config.api_version}/{self._config.phone_number_id}/messages"
        response = self._client.post(
            url,
            headers={"Authorization": f"Bearer {self._config.access_token}"},
            json={
                "messaging_product": "whatsapp",
                "to": to,
                "type": "text",
                "text": {"body": body[:MAX_WHATSAPP_TEXT]},
            },
        )
        response.raise_for_status()
