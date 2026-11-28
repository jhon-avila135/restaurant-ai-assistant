import pytest

from app.orders import Cart, OrderError


def test_total_is_computed_in_cents_without_float_errors(restaurant):
    cart = Cart()
    cart.add(restaurant.get("cola"), 3)  # 3 x 1.75
    cart.add(restaurant.get("limonada"), 1)  # 2.50

    assert cart.total_cents == 775
    assert cart.summary()["total"] == "$7.75"


def test_adding_the_same_item_twice_merges_quantity_and_notes(restaurant):
    cart = Cart()
    cart.add(restaurant.get("seco-de-pollo"), 1, "sin aguacate")
    cart.add(restaurant.get("seco-de-pollo"), 2, "extra maduro")

    line = cart.summary()["lines"][0]
    assert line["quantity"] == 3
    assert line["notes"] == "sin aguacate; extra maduro"


@pytest.mark.parametrize("quantity", [0, -1])
def test_quantity_below_one_is_rejected(restaurant, quantity):
    with pytest.raises(OrderError):
        Cart().add(restaurant.get("cola"), quantity)


def test_quantity_above_the_limit_is_rejected(restaurant):
    cart = Cart()
    cart.add(restaurant.get("cola"), 20)
    with pytest.raises(OrderError):
        cart.add(restaurant.get("cola"), 1)


def test_remove_some_units_or_the_whole_line(restaurant):
    cart = Cart()
    cart.add(restaurant.get("cola"), 3)

    cart.remove("cola", 1)
    assert cart.lines["cola"].quantity == 2

    cart.remove("cola")
    assert cart.is_empty


def test_removing_an_item_not_in_the_order_fails(restaurant):
    with pytest.raises(OrderError):
        Cart().remove("cola")


def test_placing_an_order_saves_it_and_empties_the_cart(restaurant, repository):
    cart = Cart()
    cart.add(restaurant.get("lomo-fino"), 2)

    placed = repository.place(cart, "  Ana  ", "19:30")

    assert placed["customer_name"] == "Ana"
    assert placed["total"] == "$32.00"
    assert cart.is_empty
    saved = repository.list_recent()
    assert saved[0]["order_id"] == placed["order_id"]
    assert saved[0]["lines"][0]["name"] == "Lomo fino a la brasa"


@pytest.mark.parametrize(("name", "pickup"), [("", "19:30"), ("Ana", " ")])
def test_placing_an_order_needs_name_and_pickup_time(restaurant, repository, name, pickup):
    cart = Cart()
    cart.add(restaurant.get("cola"), 1)
    with pytest.raises(OrderError):
        repository.place(cart, name, pickup)
    assert not cart.is_empty


def test_an_empty_order_cannot_be_placed(repository):
    with pytest.raises(OrderError):
        repository.place(Cart(), "Ana", "19:30")
