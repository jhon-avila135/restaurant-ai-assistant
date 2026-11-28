"""HTTP API and web chat."""

import logging
import secrets
import threading
from collections import OrderedDict
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.assistant import ClaudeAssistant, Conversation, DemoAssistant
from app.config import PROJECT_ROOT, Settings, load_settings
from app.menu import Restaurant
from app.orders import OrderRepository

STATIC_DIR = PROJECT_ROOT / "app" / "static"
MAX_CONVERSATIONS = 500

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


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


def create_app(settings: Settings | None = None, claude_client: Any | None = None) -> FastAPI:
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

    return app


app = create_app()
