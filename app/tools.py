"""Tools the assistant can call, and the code that runs them.

The model decides *which* tool to call; this module validates the input again
and does the actual work, so a bad tool call can never corrupt an order.
"""

import json
from dataclasses import dataclass

from app.menu import Restaurant
from app.orders import Cart, OrderError, OrderRepository, find_item_or_raise


def build_tool_definitions(restaurant: Restaurant) -> list[dict]:
    categories = [*restaurant.categories, "todas"]
    return [
        {
            "name": "get_menu",
            "description": (
                "List menu items with their id, price, description and tags. "
                "Use it before recommending or adding anything, so prices and names are exact."
            ),
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": categories,
                        "description": "Menu category, or 'todas' for the full menu.",
                    }
                },
                "required": ["category"],
                "additionalProperties": False,
            },
        },
        {
            "name": "search_menu",
            "description": (
                "Find menu items by words in their name, description or tags "
                "(for example 'pollo', 'vegetariano', 'sin gluten')."
            ),
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Words to search for."}},
                "required": ["query"],
                "additionalProperties": False,
            },
        },
        {
            "name": "add_to_order",
            "description": "Add a menu item to the customer's current order. Use the exact item id from the menu.",
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": {
                    "item_id": {"type": "string", "description": "Menu item id, e.g. 'seco-de-pollo'."},
                    "quantity": {"type": "integer", "description": "How many to add (1-20)."},
                    "notes": {
                        "type": "string",
                        "description": "Preparation notes from the customer, or an empty string.",
                    },
                },
                "required": ["item_id", "quantity", "notes"],
                "additionalProperties": False,
            },
        },
        {
            "name": "remove_from_order",
            "description": "Remove units of an item from the current order. Use quantity 0 to remove the item completely.",
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": {
                    "item_id": {"type": "string"},
                    "quantity": {"type": "integer", "description": "Units to remove, or 0 to remove all."},
                },
                "required": ["item_id", "quantity"],
                "additionalProperties": False,
            },
        },
        {
            "name": "view_order",
            "description": "Show the current order with quantities, subtotals and the total computed by the system.",
            "strict": True,
            "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        },
        {
            "name": "place_order",
            "description": (
                "Confirm and save the order for pickup. Only call it after the customer has seen the "
                "order summary and total and explicitly confirmed, and you have their name and pickup time."
            ),
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": {
                    "customer_name": {"type": "string", "description": "Name of the person picking up."},
                    "pickup_time": {
                        "type": "string",
                        "description": "Pickup time as the customer said it, e.g. '19:30'.",
                    },
                },
                "required": ["customer_name", "pickup_time"],
                "additionalProperties": False,
            },
        },
    ]


@dataclass
class ToolResult:
    content: str
    is_error: bool = False


class ToolExecutor:
    """Runs tool calls against one conversation's cart."""

    def __init__(self, restaurant: Restaurant, cart: Cart, repository: OrderRepository):
        self._restaurant = restaurant
        self._cart = cart
        self._repository = repository
        self.placed_order: dict | None = None

    def execute(self, name: str, tool_input: dict) -> ToolResult:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return ToolResult(f"Unknown tool: {name}", is_error=True)
        try:
            return ToolResult(json.dumps(handler(**tool_input), ensure_ascii=False))
        except (OrderError, TypeError, ValueError) as error:
            # Returned to the model as a tool error so it can explain or retry.
            return ToolResult(str(error), is_error=True)

    def _tool_get_menu(self, category: str) -> dict:
        selected = None if category == "todas" else category
        return {"items": [item.to_dict() for item in self._restaurant.items_in(selected)]}

    def _tool_search_menu(self, query: str) -> dict:
        return {"items": [item.to_dict() for item in self._restaurant.search(query)]}

    def _tool_add_to_order(self, item_id: str, quantity: int, notes: str) -> dict:
        item = find_item_or_raise(self._restaurant, item_id)
        self._cart.add(item, int(quantity), notes.strip())
        return {"added": item.name, "quantity": int(quantity), "order": self._cart.summary()}

    def _tool_remove_from_order(self, item_id: str, quantity: int) -> dict:
        self._cart.remove(item_id, int(quantity) or None)
        return {"order": self._cart.summary()}

    def _tool_view_order(self) -> dict:
        return {"order": self._cart.summary()}

    def _tool_place_order(self, customer_name: str, pickup_time: str) -> dict:
        self.placed_order = self._repository.place(self._cart, customer_name, pickup_time)
        return {"placed": True, **self.placed_order}
