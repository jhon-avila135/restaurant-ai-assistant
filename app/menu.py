"""Restaurant information and menu, loaded from JSON files."""

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class MenuItem:
    id: str
    name: str
    category: str
    price: float
    description: str
    tags: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "price": self.price,
            "description": self.description,
            "tags": list(self.tags),
        }


def normalize(text: str) -> str:
    """Lowercase and strip accents so 'Limón' matches 'limon'."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


class Restaurant:
    def __init__(self, info: dict, items: list[MenuItem]):
        self.info = info
        self.items = items
        self._by_id = {item.id: item for item in items}

    @classmethod
    def from_directory(cls, data_dir: Path) -> "Restaurant":
        info = json.loads((data_dir / "restaurant.json").read_text(encoding="utf-8"))
        raw_items = json.loads((data_dir / "menu.json").read_text(encoding="utf-8"))
        items = [
            MenuItem(
                id=raw["id"],
                name=raw["name"],
                category=raw["category"],
                price=float(raw["price"]),
                description=raw["description"],
                tags=tuple(raw.get("tags", [])),
            )
            for raw in raw_items
        ]
        return cls(info, items)

    @property
    def name(self) -> str:
        return self.info["name"]

    @property
    def categories(self) -> list[str]:
        return sorted({item.category for item in self.items})

    def get(self, item_id: str) -> MenuItem | None:
        return self._by_id.get(item_id)

    def items_in(self, category: str | None) -> list[MenuItem]:
        if not category:
            return list(self.items)
        wanted = normalize(category)
        return [item for item in self.items if normalize(item.category) == wanted]

    def search(self, query: str) -> list[MenuItem]:
        """Items whose name, description or tags contain every word of the query."""
        words = normalize(query).split()
        matches = []
        for item in self.items:
            haystack = normalize(f"{item.name} {item.description} {' '.join(item.tags)}")
            if all(word in haystack for word in words):
                matches.append(item)
        return matches
