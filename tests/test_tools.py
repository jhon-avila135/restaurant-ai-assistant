import json

from app.orders import Cart
from app.tools import ToolExecutor, build_tool_definitions


def test_every_tool_definition_is_strict_and_has_a_matching_handler(restaurant, repository):
    executor = ToolExecutor(restaurant, Cart(), repository)
    for tool in build_tool_definitions(restaurant):
        assert tool["strict"] is True
        assert tool["input_schema"]["additionalProperties"] is False
        assert hasattr(executor, f"_tool_{tool['name']}")


def test_menu_categories_in_the_schema_come_from_the_menu(restaurant):
    get_menu = next(tool for tool in build_tool_definitions(restaurant) if tool["name"] == "get_menu")
    assert set(get_menu["input_schema"]["properties"]["category"]["enum"]) == {*restaurant.categories, "todas"}


def test_add_then_view_returns_system_computed_totals(restaurant, repository):
    executor = ToolExecutor(restaurant, Cart(), repository)

    executor.execute("add_to_order", {"item_id": "llapingachos", "quantity": 2, "notes": ""})
    result = executor.execute("view_order", {})

    order = json.loads(result.content)["order"]
    assert not result.is_error
    assert order["total"] == "$18.00"


def test_unknown_item_is_reported_as_a_tool_error(restaurant, repository):
    result = ToolExecutor(restaurant, Cart(), repository).execute(
        "add_to_order", {"item_id": "pizza", "quantity": 1, "notes": ""}
    )
    assert result.is_error
    assert "pizza" in result.content


def test_unknown_tool_and_bad_arguments_are_errors_not_exceptions(restaurant, repository):
    executor = ToolExecutor(restaurant, Cart(), repository)
    assert executor.execute("delete_database", {}).is_error
    assert executor.execute("add_to_order", {"item_id": "cola"}).is_error


def test_search_ignores_accents_and_case(restaurant, repository):
    result = ToolExecutor(restaurant, Cart(), repository).execute("search_menu", {"query": "LIMÓN"})
    names = [item["name"] for item in json.loads(result.content)["items"]]
    assert "Ensalada de quinua" in names


def test_place_order_records_the_placed_order(restaurant, repository):
    executor = ToolExecutor(restaurant, Cart(), repository)
    executor.execute("add_to_order", {"item_id": "cola", "quantity": 1, "notes": ""})

    result = executor.execute("place_order", {"customer_name": "Luis", "pickup_time": "13:00"})

    assert not result.is_error
    assert executor.placed_order["customer_name"] == "Luis"
