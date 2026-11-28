"""The two assistants behind the chat.

* ClaudeAssistant: Claude decides what to do and calls the tools in app/tools.py.
* DemoAssistant: a scripted, keyword-based stand-in used when there is no API key,
  so the demo runs anywhere for free. It uses the same tools and cart.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import anthropic

from app.menu import MenuItem, Restaurant, normalize
from app.orders import Cart, OrderRepository
from app.tools import ToolExecutor, build_tool_definitions

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 8
MAX_HISTORY_MESSAGES = 80

# Models that accept server-side refusal fallbacks (beta). Other models are called without them.
MODELS_WITH_FALLBACKS = {
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
    "claude-fable-5-2",
    "claude-fable-5-1",
}
FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class Conversation:
    cart: Cart = field(default_factory=Cart)
    history: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Reply:
    text: str
    order: dict
    placed_order: dict | None = None


def build_system_prompt(restaurant: Restaurant) -> str:
    info = restaurant.info
    hours = "\n".join(f"- {days}: {time}" for days, time in info["hours"].items())
    faq = "\n".join(f"- {topic}: {answer}" for topic, answer in info["faq"].items())
    return f"""You are the ordering assistant of {info["name"]}, a restaurant in {info["city"]} ({info["address"]}).
Talk to customers in the language they write in (usually Spanish), warmly and briefly: 1-4 short sentences, no long lists unless they ask for the menu.

What you do:
- Answer questions about the menu, hours, payments and the restaurant using only the information below and the tools.
- Take pickup orders: add and remove items with the tools, then show the summary and total from view_order.
- Before place_order: read back the items and the total, and ask for the customer's name and pickup time. Call place_order only after the customer clearly confirms.

Rules:
- Prices, totals and item names always come from the tools. Never calculate or invent a price.
- If something is not on the menu or you do not know the answer, say so and offer an alternative from the menu.
- Orders are pickup only. Pickup time must be within opening hours.
- Do not ask for phone numbers, addresses, payment card data or other personal information.
- Stay on topic: this restaurant, its menu and orders.

Opening hours:
{hours}

Frequently asked questions:
{faq}
"""


class ClaudeAssistant:
    mode = "claude"

    def __init__(
        self, restaurant: Restaurant, repository: OrderRepository, model: str, effort: str, client: Any | None = None
    ):
        self._restaurant = restaurant
        self._repository = repository
        self._model = model
        self._effort = effort
        self._client = client or anthropic.Anthropic()
        self._tools = build_tool_definitions(restaurant)
        # Stable system prompt with a cache breakpoint: it is identical on every request.
        self._system = [
            {"type": "text", "text": build_system_prompt(restaurant), "cache_control": {"type": "ephemeral"}}
        ]

    def reply(self, conversation: Conversation, user_text: str) -> Reply:
        executor = ToolExecutor(self._restaurant, conversation.cart, self._repository)
        if len(conversation.history) >= MAX_HISTORY_MESSAGES:
            return Reply(
                "Esta conversación ya es muy larga. Por favor, inicia un chat nuevo para seguir.",
                conversation.cart.summary(),
            )

        turn_start = len(conversation.history)
        conversation.history.append({"role": "user", "content": user_text})

        try:
            for _ in range(MAX_TOOL_ROUNDS):
                response = self._create_message(conversation.history)

                if response.stop_reason == "refusal":
                    # Drop the refused turn so the conversation stays valid for the next message.
                    del conversation.history[turn_start:]
                    return Reply(
                        "Lo siento, no puedo ayudarte con eso. ¿Quieres ver el menú o hacer un pedido?",
                        conversation.cart.summary(),
                    )

                # Append the full content (thinking and tool_use blocks included), unchanged.
                conversation.history.append({"role": "assistant", "content": response.content})

                if response.stop_reason == "pause_turn":
                    continue
                if response.stop_reason != "tool_use":
                    text = "".join(block.text for block in response.content if block.type == "text").strip()
                    return Reply(
                        text or "¿En qué más te puedo ayudar?",
                        conversation.cart.summary(),
                        executor.placed_order,
                    )

                tool_results = []
                for block in response.content:
                    if block.type != "tool_use":
                        continue
                    result = executor.execute(block.name, dict(block.input))
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": result.content,
                            "is_error": result.is_error,
                        }
                    )
                # All results of one assistant turn go back in a single user message.
                conversation.history.append({"role": "user", "content": tool_results})
        except anthropic.RateLimitError:
            del conversation.history[turn_start:]
            return Reply(
                "Hay muchas personas escribiendo ahora. Intenta de nuevo en unos segundos.", conversation.cart.summary()
            )
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as error:
            logger.error("Claude API call failed: %s", error)
            del conversation.history[turn_start:]
            return Reply("Tuve un problema técnico. Intenta de nuevo en un momento.", conversation.cart.summary())

        logger.warning("Stopped after %s tool rounds", MAX_TOOL_ROUNDS)
        return Reply(
            "Perdón, me enredé con tu pedido. ¿Me lo repites de otra forma?",
            conversation.cart.summary(),
            executor.placed_order,
        )

    def _create_message(self, messages: list[dict[str, Any]]):
        params: dict[str, Any] = {
            "model": self._model,
            "max_tokens": 16000,
            "system": self._system,
            "tools": self._tools,
            "messages": messages,
            "output_config": {"effort": self._effort},
        }
        if self._model in MODELS_WITH_FALLBACKS:
            # If the model declines, the API reruns the request on a fallback model in the same call.
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return self._client.beta.messages.create(**params)


NUMBER_WORDS = {
    "un": 1,
    "una": 1,
    "uno": 1,
    "dos": 2,
    "tres": 3,
    "cuatro": 4,
    "cinco": 5,
    "seis": 6,
    "siete": 7,
    "ocho": 8,
    "nueve": 9,
    "diez": 10,
}
FAQ_KEYWORDS = {
    "reservas": ("reserv",),
    "pagos": ("pag", "transferencia", "tarjeta", "efectivo"),
    "parqueadero": ("parque", "estacion", "carro", "auto"),
    "delivery": ("delivery", "domicilio", "envio", "envian", "llevan"),
}
STOP_WORDS = {"con", "sin", "de", "del", "la", "el", "los", "las", "y", "a", "al", "en", "por", "para"}


class DemoAssistant:
    """Keyword-based assistant for the free demo. Same tools, no language model."""

    mode = "demo"

    def __init__(self, restaurant: Restaurant, repository: OrderRepository):
        self._restaurant = restaurant
        self._repository = repository

    def reply(self, conversation: Conversation, user_text: str) -> Reply:
        executor = ToolExecutor(self._restaurant, conversation.cart, self._repository)
        text = normalize(user_text)
        answer = self._answer(executor, conversation.cart, text, user_text)
        return Reply(answer, conversation.cart.summary(), executor.placed_order)

    def _answer(self, executor: ToolExecutor, cart: Cart, text: str, original: str) -> str:
        info = self._restaurant.info

        if any(word in text for word in ("confirm", "listo, pide", "envia el pedido")):
            return self._place(executor, original)
        if any(word in text for word in ("quita", "elimina", "saca", "sin el", "sin la")):
            item = self._match_item(text)
            if item is None:
                return "¿Qué producto quieres quitar? Dime el nombre como aparece en el menú."
            result = executor.execute("remove_from_order", {"item_id": item.id, "quantity": 0})
            if result.is_error:
                return result.content
            return f"Listo, quité {item.name}. {self._order_line(cart)}"
        if any(word in text for word in ("quiero", "agrega", "anade", "dame", "pedir", "me das", "ponme")):
            return self._add_items(executor, cart, text)
        if any(word in text for word in ("pedido", "total", "cuenta", "carrito")):
            return self._order_line(cart) if not cart.is_empty else "Tu pedido está vacío. ¿Qué te gustaría pedir?"
        if any(word in text for word in ("horario", "abren", "cierran", "atienden", "hora")):
            hours = "; ".join(f"{days}: {time}" for days, time in info["hours"].items())
            return f"Nuestro horario es {hours}."
        for topic, answer in info["faq"].items():
            keywords = FAQ_KEYWORDS.get(topic, (topic[:5],))
            if any(keyword in text for keyword in keywords):
                return answer
        for category in self._restaurant.categories:
            if normalize(category).split()[0][:6] in text:
                return self._menu_text(self._restaurant.items_in(category))
        if any(word in text for word in ("menu", "carta", "que tienen", "que venden")):
            return self._menu_text(self._restaurant.items)
        vegetarian = "vegetarian" in text or "vegano" in text or "sin gluten" in text
        if vegetarian or "recomienda" in text:
            query = "sin gluten" if "gluten" in text else ("vegano" if "vegano" in text else "vegetariano")
            items = self._restaurant.search(query) if vegetarian else self._restaurant.items[:3]
            return self._menu_text(items) if items else "Por ahora no tengo opciones así en el menú."

        return (
            f"¡Hola! Soy el asistente de {self._restaurant.name} (modo demo). Puedo mostrarte el menú, "
            "decirte el horario y tomar tu pedido para retirar. Prueba: 'menú', 'quiero 2 seco de pollo' o "
            "'¿cuál es el horario?'."
        )

    def _add_items(self, executor: ToolExecutor, cart: Cart, text: str) -> str:
        """Handle 'quiero 2 llapingachos y una limonada': one item per part of the sentence."""
        added, problems = [], []
        for part in re.split(r",|\sy\s", text):
            item = self._match_item(part)
            if item is None:
                continue
            quantity = self._quantity(part, item)
            result = executor.execute("add_to_order", {"item_id": item.id, "quantity": quantity, "notes": ""})
            if result.is_error:
                problems.append(result.content)
            else:
                added.append(f"{quantity} × {item.name}")

        if not added and not problems:
            return "No encontré ese producto en el menú. Escribe 'menú' para ver todo lo que tenemos."
        parts = []
        if added:
            parts.append(f"Agregué {', '.join(added)}.")
        parts.extend(problems)
        if not cart.is_empty:
            parts.append(self._order_line(cart))
        parts.append("¿Algo más? Cuando termines, escribe: confirmo a nombre de <tu nombre> a las <hora>.")
        return " ".join(parts)

    def _place(self, executor: ToolExecutor, original: str) -> str:
        # The name is everything between "nombre de" and "a las"/"para las", e.g. "Ana Pérez".
        name_match = re.search(r"nombre de\s+(.+?)\s+(?:a|para)\s+las?\b", original, flags=re.IGNORECASE)
        time_match = re.search(r"(\d{1,2}[:h]\d{2})", original)
        if not name_match or not time_match:
            return "Para confirmar escribe: confirmo a nombre de <tu nombre> a las <hora, por ejemplo 19:30>."
        result = executor.execute(
            "place_order",
            {"customer_name": name_match.group(1), "pickup_time": time_match.group(1).replace("h", ":")},
        )
        if result.is_error:
            return result.content
        order = json.loads(result.content)
        return (
            f"¡Pedido #{order['order_id']} confirmado! A nombre de {order['customer_name']}, "
            f"para retirar a las {order['pickup_time']}. Total: {order['total']}. ¡Gracias!"
        )

    def _match_item(self, text: str) -> MenuItem | None:
        best_item, best_score = None, 0
        for item in self._restaurant.items:
            words = [word for word in normalize(item.name).split() if word not in STOP_WORDS and len(word) > 2]
            score = sum(1 for word in words if word in text)
            if score > best_score:
                best_item, best_score = item, score
        return best_item

    @staticmethod
    def _quantity(text: str, item: MenuItem) -> int:
        """Number written before the item name ('dos', '2'); 1 when there is none.

        Only words before the name count, so 'torta tres leches' is one cake, not three.
        """
        tokens = text.split()
        name_words = {word for word in normalize(item.name).split() if len(word) > 2}
        name_start = next((index for index, token in enumerate(tokens) if token in name_words), len(tokens))
        for token in reversed(tokens[:name_start]):
            if token.isdigit() and len(token) <= 2:
                return int(token)
            if token in NUMBER_WORDS:
                return NUMBER_WORDS[token]
        return 1

    @staticmethod
    def _order_line(cart: Cart) -> str:
        summary = cart.summary()
        lines = ", ".join(f"{line['quantity']} × {line['name']}" for line in summary["lines"])
        return f"Tu pedido: {lines}. Total: {summary['total']}."

    @staticmethod
    def _menu_text(items: list[MenuItem]) -> str:
        return "\n".join(f"• {item.name} — ${item.price:.2f}: {item.description}" for item in items)
