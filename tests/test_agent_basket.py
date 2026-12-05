"""A list of several products goes to plan_basket by code, not by the small model's choice of tool."""
from app.agents import buyer_agent as ba


def test_basket_items_and_budget() -> None:
    t = "Собери для дачи: триммер, шланг и колонку до 15 000 ₽"
    assert ba.basket_items(t) == ["триммер", "шланг", "колонку"]
    assert ba.basket_budget(t) == "15000.00"
    assert ba.basket_items("Нужны: бур 8 мм; перчатки") == ["бур 8 мм", "перчатки"]
    assert ba.basket_items("наушники и чехол") == []          # an ordinary search, no «собери/нужны …:»
    assert ba.basket_items("перфоратор до 10 000") == []
    assert ba.basket_budget("до 15 тыс") == "15000.00"


def test_basket_reply_uses_plan_numbers() -> None:
    plan = {"ok_plan": True, "budget": "15000.00", "fits_budget": True,
            "best": {"total": "8870.00", "shops": 2, "groups": [
                {"shop_name": "Дача и Сад", "items": [{"name": "Триммер"}, {"name": "Шланг"}]},
                {"shop_name": "ТехноДом", "items": [{"name": "Колонка"}]}]},
            "fewest_shops": {"extra_vs_best": "5300.00"}}
    r = ba.basket_reply(plan)
    assert "8 870 ₽" in r and "2 магазина" in r and "5 300 ₽" in r and "Укладывается" in r
    assert "превышен" in ba.basket_reply(plan | {"fits_budget": False, "over_budget_by": "100.00"})
