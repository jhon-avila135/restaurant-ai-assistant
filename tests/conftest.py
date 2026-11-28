from types import SimpleNamespace

import pytest

from app.config import PROJECT_ROOT, Settings
from app.menu import Restaurant
from app.orders import OrderRepository


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        data_dir=PROJECT_ROOT / "data",
        database_path=tmp_path / "orders.db",
        model="claude-opus-5-5",
        effort="low",
        admin_token="test-admin-token",
        use_claude=False,
    )


@pytest.fixture
def restaurant(settings) -> Restaurant:
    return Restaurant.from_directory(settings.data_dir)


@pytest.fixture
def repository(settings) -> OrderRepository:
    return OrderRepository(settings.database_path)


def text_block(text: str):
    return SimpleNamespace(type="text", text=text)


def tool_use_block(block_id: str, name: str, tool_input: dict):
    return SimpleNamespace(type="tool_use", id=block_id, name=name, input=tool_input)


def message(stop_reason: str, *blocks):
    return SimpleNamespace(stop_reason=stop_reason, content=list(blocks))


class FakeClaudeClient:
    """Stands in for anthropic.Anthropic: returns scripted responses and records requests."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.requests: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **params):
        # Copy the message list: the assistant keeps appending to the same list object.
        self.requests.append({**params, "messages": list(params["messages"])})
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response
