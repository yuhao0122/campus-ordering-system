"""AI-authored cross-feature regressions for the FrontUI integration."""

import pytest

from backend import dashboard, models


def report(merchant_id):
    return dashboard.merchant_dashboard(merchant_id, *dashboard.resolve_range("today"))


def test_split_checkout_pause_refund_and_pickup(registered_app):
    with registered_app.app_context():
        db = models.get_db()
        db.execute("UPDATE products SET stock=5")
        models.add_cart_item("student", 1, 2)
        models.add_cart_item("student", 3, 1)
        key = models.get_cart_summary("student")[2]
        models.set_business_status(1, "paused")
        with pytest.raises(models.DomainError, match="暫停接單"):
            models.create_orders_from_cart("student", key)
        assert db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
        assert db.execute("SELECT MIN(stock) FROM products").fetchone()[0] == 5
        models.set_business_status(1, "open")
        batch, replay = models.create_orders_from_cart("student", key)
        assert not replay
        assert models.create_orders_from_cart("student", key) == (batch, True)
        orders = models.get_orders_by_batch("student", batch)
        ids = {o["merchant_id"]: o["order_id"] for o in orders}
        for oid in ids.values():
            models.pay_order("student", oid)
        assert [report(shop)["revenue"] for shop in (1, 2)] == [170, 25]
        models.cancel_order("student", ids[1])
        first = report(1)
        assert first["progress"]["cancelled"] == 1
        assert (first["revenue"], first["average"], first["count"], first["products"]) == (0, 0, 0, [])
        assert first["chart"][0]["value"] == 0
        assert [row[0] for row in db.execute("SELECT stock FROM products WHERE id IN (1,3) ORDER BY id")] == [5, 4]
        models.set_business_status(2, "closed")
        second = ids[2]
        code = next(o["pickup_code"] for o in models.list_orders_by_student("student") if o["order_id"] == second)
        models.advance_preparation(2, second, "preparing", minutes=12)
        models.set_minutes(2, 20, second)
        models.advance_preparation(2, second, "ready")
        models.advance_preparation(2, second, "picked_up", pickup_code=code)
        final = report(2)
        assert final["revenue"] == 25 and final["progress"]["picked_up"] == 1
        assert final["products"][0]["quantity"] == 1


def test_expiry_is_not_pending_or_a_sale(registered_app):
    with registered_app.app_context():
        db = models.get_db()
        db.execute("UPDATE products SET stock=1 WHERE id=1")
        models.add_cart_item("student", 1, 1)
        models.create_orders_from_cart("student", models.get_cart_summary("student")[2])
        assert report(1)["progress"]["pending"] == 1
        db.execute("UPDATE orders SET expires_at=CURRENT_TIMESTAMP")
        models.expire_orders()
        assert sum(report(1)["progress"].values()) == 0
        assert report(1)["count"] == 0
        assert db.execute("SELECT stock FROM products WHERE id=1").fetchone()[0] == 1
