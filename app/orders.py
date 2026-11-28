"""Shopping cart per conversation and persistent storage of placed orders.

Prices and totals are always computed here, never by the language model.
Amounts are handled in cents to avoid floating point rounding errors.
"""

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.menu import MenuItem, Restaurant

MAX_QUANTITY_PER_LINE = 20


class OrderError(ValueError):
    """A request the cart cannot fulfil; the message is safe to show the customer."""


def to_cents(amount: float) -> int:
    return round(amount * 100)


def format_usd(cents: int) -> str:
    return f"${cents / 100:.2f}"


@dataclass
class CartLine:
    item: MenuItem
    quantity: int
    notes: str = ""

    @property
    def subtotal_cents(self) -> int:
        return to_cents(self.item.price) * self.quantity


@dataclass
class Cart:
    lines: dict[str, CartLine] = field(default_factory=dict)

    def add(self, item: MenuItem, quantity: int, notes: str = "") -> CartLine:
        if quantity < 1:
            raise OrderError("La cantidad debe ser al menos 1.")
        current = self.lines.get(item.id)
        new_quantity = quantity + (current.quantity if current else 0)
        if new_quantity > MAX_QUANTITY_PER_LINE:
            raise OrderError(
                f"El máximo por producto es {MAX_QUANTITY_PER_LINE}. Para pedidos más grandes, comunícate con el local."
            )
        merged_notes = "; ".join(part for part in (current.notes if current else "", notes) if part)
        line = CartLine(item=item, quantity=new_quantity, notes=merged_notes)
        self.lines[item.id] = line
        return line

    def remove(self, item_id: str, quantity: int | None = None) -> None:
        line = self.lines.get(item_id)
        if line is None:
            raise OrderError("Ese producto no está en el pedido.")
        if quantity is None or quantity >= line.quantity:
            del self.lines[item_id]
        else:
            line.quantity -= quantity

    def clear(self) -> None:
        self.lines.clear()

    @property
    def is_empty(self) -> bool:
        return not self.lines

    @property
    def total_cents(self) -> int:
        return sum(line.subtotal_cents for line in self.lines.values())

    def summary(self) -> dict:
        return {
            "lines": [
                {
                    "item_id": line.item.id,
                    "name": line.item.name,
                    "quantity": line.quantity,
                    "unit_price": format_usd(to_cents(line.item.price)),
                    "subtotal": format_usd(line.subtotal_cents),
                    "notes": line.notes,
                }
                for line in self.lines.values()
            ],
            "total": format_usd(self.total_cents),
            "is_empty": self.is_empty,
        }


class OrderRepository:
    """Stores placed orders in SQLite."""

    def __init__(self, database_path: Path):
        self._database_path = database_path
        self._lock = threading.Lock()
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    customer_name TEXT NOT NULL,
                    pickup_time TEXT NOT NULL,
                    lines_json TEXT NOT NULL,
                    total_cents INTEGER NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._database_path)

    def place(self, cart: Cart, customer_name: str, pickup_time: str) -> dict:
        if cart.is_empty:
            raise OrderError("El pedido está vacío. Agrega al menos un producto.")
        customer_name = customer_name.strip()
        pickup_time = pickup_time.strip()
        if not customer_name:
            raise OrderError("Necesito el nombre de la persona que retira el pedido.")
        if not pickup_time:
            raise OrderError("Necesito la hora a la que pasarán a retirar el pedido.")

        summary = cart.summary()
        created_at = datetime.now(UTC).isoformat(timespec="seconds")
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO orders (created_at, customer_name, pickup_time, lines_json, total_cents) "
                "VALUES (?, ?, ?, ?, ?)",
                (created_at, customer_name, pickup_time, json.dumps(summary["lines"]), cart.total_cents),
            )
            order_id = cursor.lastrowid
        cart.clear()
        return {
            "order_id": order_id,
            "customer_name": customer_name,
            "pickup_time": pickup_time,
            "lines": summary["lines"],
            "total": summary["total"],
        }

    def list_recent(self, limit: int = 50) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, created_at, customer_name, pickup_time, lines_json, total_cents "
                "FROM orders ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "order_id": row[0],
                "created_at": row[1],
                "customer_name": row[2],
                "pickup_time": row[3],
                "lines": json.loads(row[4]),
                "total": format_usd(row[5]),
            }
            for row in rows
        ]


def find_item_or_raise(restaurant: Restaurant, item_id: str) -> MenuItem:
    item = restaurant.get(item_id)
    if item is None:
        raise OrderError(f"No existe un producto con el código '{item_id}'. Revisa el menú.")
    return item
