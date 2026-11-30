"""HTTP API and web chat."""

import json
import logging
import secrets
import threading
from collections import OrderedDict
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.assistant import ClaudeAssistant, Conversation, DemoAssistant
from app.config import PROJECT_ROOT, Settings, load_settings
from app.menu import Restaurant
from app.orders import OrderRepository
from app.twilio_whatsapp import TwilioConfig, extract_message, parse_form, twiml_reply
from app.twilio_whatsapp import signature_is_valid as twilio_signature_is_valid
from app.whatsapp import (
    UNSUPPORTED_MESSAGE_REPLY,
    IncomingWhatsAppMessage,
    WhatsAppConfig,
    WhatsAppSender,
    extract_delivery_errors,
    extract_messages,
    signature_is_valid,
)

STATIC_DIR = PROJECT_ROOT / "app" / "static"
MAX_CONVERSATIONS = 500

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    session_id: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    message: str = Field(min_length=1, max_length=1000)


class ResetRequest(BaseModel):
    session_id: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")


class ConversationStore:
    """In-memory conversations, oldest evicted first. One lock per conversation."""

    def __init__(self, limit: int = MAX_CONVERSATIONS):
        self._limit = limit
        self._items: OrderedDict[str, tuple[Conversation, threading.Lock]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, session_id: str) -> tuple[Conversation, threading.Lock]:
        with self._lock:
            if session_id not in self._items:
                self._items[session_id] = (Conversation(), threading.Lock())
                if len(self._items) > self._limit:
                    self._items.popitem(last=False)
            self._items.move_to_end(session_id)
            return self._items[session_id]

    def reset(self, session_id: str) -> None:
        with self._lock:
            self._items.pop(session_id, None)


def create_app(
    settings: Settings | None = None,
    claude_client: Any | None = None,
    whatsapp_sender: Any | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    restaurant = Restaurant.from_directory(settings.data_dir)
    repository = OrderRepository(settings.database_path)
    if settings.use_claude or claude_client is not None:
        assistant = ClaudeAssistant(restaurant, repository, settings.model, settings.effort, claude_client)
    else:
        assistant = DemoAssistant(restaurant, repository)
    conversations = ConversationStore()

    app = FastAPI(title=f"{restaurant.name} — AI ordering assistant", docs_url="/api/docs")
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "mode": assistant.mode}

    @app.get("/api/restaurant")
    def restaurant_info() -> dict:
        return {"name": restaurant.name, "city": restaurant.info["city"], "mode": assistant.mode}

    @app.post("/api/chat")
    def chat(request: ChatRequest) -> dict:
        conversation, lock = conversations.get(request.session_id)
        # One message at a time per conversation keeps the history consistent.
        if not lock.acquire(timeout=120):
            raise HTTPException(status_code=429, detail="Still answering your previous message.")
        try:
            reply = assistant.reply(conversation, request.message.strip())
        finally:
            lock.release()
        return {
            "reply": reply.text,
            "order": reply.order,
            "placed_order": reply.placed_order,
            "mode": assistant.mode,
        }

    @app.post("/api/reset")
    def reset(request: ResetRequest) -> dict:
        conversations.reset(request.session_id)
        return {"reset": True}

    @app.get("/api/orders")
    def list_orders(x_admin_token: str | None = Header(default=None)) -> dict:
        if not settings.admin_token:
            raise HTTPException(status_code=404, detail="Order listing is disabled. Set ADMIN_TOKEN to enable it.")
        if not x_admin_token or not secrets.compare_digest(x_admin_token, settings.admin_token):
            raise HTTPException(status_code=401, detail="Invalid admin token.")
        return {"orders": repository.list_recent()}

    if settings.whatsapp:
        add_whatsapp_routes(app, settings.whatsapp, assistant, conversations, whatsapp_sender)
    if settings.twilio:
        add_twilio_routes(app, settings.twilio, assistant, conversations)

    return app


def add_twilio_routes(app: FastAPI, config: TwilioConfig, assistant: Any, conversations: ConversationStore) -> None:
    """WhatsApp through Twilio: the reply goes back in the webhook response as TwiML."""

    def answer(conversation_id: str, text: str | None) -> str:
        if not text:
            return UNSUPPORTED_MESSAGE_REPLY
        conversation, lock = conversations.get(conversation_id)
        with lock:
            return assistant.reply(conversation, text).text

    @app.post("/webhooks/twilio", include_in_schema=False)
    async def receive_twilio(request: Request) -> Response:
        params = parse_form(await request.body())
        signature = request.headers.get("X-Twilio-Signature")
        if not twilio_signature_is_valid(config.auth_token, config.webhook_url, params, signature):
            raise HTTPException(status_code=401, detail="Invalid signature.")

        message = extract_message(params)
        if message is None:
            # Status callbacks and other events: acknowledge with an empty TwiML response.
            return Response('<?xml version="1.0" encoding="UTF-8"?><Response/>', media_type="application/xml")

        # The assistant may call Claude, which blocks: run it outside the event loop.
        text = await run_in_threadpool(answer, f"tw-{message.sender}", message.text)
        return Response(twiml_reply(text), media_type="application/xml")


def add_whatsapp_routes(
    app: FastAPI,
    config: WhatsAppConfig,
    assistant: Any,
    conversations: ConversationStore,
    sender: Any | None = None,
) -> None:
    sender = sender or WhatsAppSender(config)
    # Meta retries deliveries, so the same message can arrive more than once.
    seen_message_ids: OrderedDict[str, None] = OrderedDict()
    seen_lock = threading.Lock()

    def is_new(message_id: str) -> bool:
        with seen_lock:
            if message_id in seen_message_ids:
                return False
            seen_message_ids[message_id] = None
            if len(seen_message_ids) > 2000:
                seen_message_ids.popitem(last=False)
            return True

    def answer(message: IncomingWhatsAppMessage) -> None:
        conversation, lock = conversations.get(f"wa-{message.sender}")
        with lock:
            text = assistant.reply(conversation, message.text).text if message.text else UNSUPPORTED_MESSAGE_REPLY
        try:
            sender.send_text(message.sender, text)
        except Exception:
            # Logged without the customer's number or text.
            logger.exception("Could not send the WhatsApp reply for message %s", message.message_id)

    @app.get("/webhooks/whatsapp", include_in_schema=False)
    def verify_webhook(
        mode: str = Query(default="", alias="hub.mode"),
        token: str = Query(default="", alias="hub.verify_token"),
        challenge: str = Query(default="", alias="hub.challenge"),
    ) -> PlainTextResponse:
        """Meta calls this once when the webhook is registered in the developer dashboard."""
        if mode == "subscribe" and secrets.compare_digest(token, config.verify_token):
            return PlainTextResponse(challenge)
        raise HTTPException(status_code=403, detail="Verification failed.")

    @app.post("/webhooks/whatsapp", include_in_schema=False)
    async def receive_webhook(request: Request, background_tasks: BackgroundTasks) -> dict:
        body = await request.body()
        if not signature_is_valid(config.app_secret, body, request.headers.get("X-Hub-Signature-256")):
            raise HTTPException(status_code=401, detail="Invalid signature.")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as error:
            raise HTTPException(status_code=400, detail="Invalid JSON.") from error

        for problem in extract_delivery_errors(payload):
            logger.warning("WhatsApp delivery failed: %s", problem)

        new_messages = [message for message in extract_messages(payload) if is_new(message.message_id)]
        # Answer after responding: Meta expects a fast 200, and the assistant may take a few seconds.
        for message in new_messages:
            background_tasks.add_task(answer, message)
        return {"received": len(new_messages)}


app = create_app()
