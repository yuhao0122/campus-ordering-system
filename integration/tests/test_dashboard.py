from datetime import date

import pytest

from backend import dashboard
from backend.models import get_db, init_db


@pytest.fixture
def report_app(registered_app, monkeypatch):
    monkeypatch.setattr(dashboard, "today_in_taipei", lambda: date(2026, 12, 18))
    with registered_app.app_context():
        db = get_db()
        # Taiwan midnight is 16:00 UTC on the previous day.
        rows = [
            (1, 100, "paid", "active", None, "pending", "2026-12-17 15:59:59"),
            (1, 120, "paid", "active", None, "pending", "2026-12-17 16:00:00"),
            (1, 180, "paid", "active", None, "preparing", "2026-12-18 15:59:59"),
            (1, 40, "unpaid", "active", None, "ready", "2026-12-18 01:00:00"),
            (1, 60, "paid", "active", None, "picked_up", "2026-12-18 02:00:00"),
            (1, 900, "paid", "cancelled", None, "pending", "2026-12-18 03:00:00"),
            (1, 800, "paid", "active", "2026-12-18 05:00:00", "pending", "2026-12-18 04:00:00"),
            (1, 700, "unpaid", "active", None, "pending", "2026-12-18 06:00:00"),
            (1, 500, "paid", "active", None, "pending", "2026-12-18 16:00:00"),
            (2, 9999, "paid", "active", None, "pending", "2026-12-18 07:00:00"),
        ]
        for i, (merchant, amount, payment, status, refund, prep, created) in enumerate(rows, 1):
            db.execute(
                "INSERT INTO orders(id,session_token,merchant_id,total_amount,payment_status,closed_reason,"
                "preparation_status,created_at) VALUES (?,?,?,?,?,?,?,?)",
                (i, "test", merchant, amount, payment, None if status == "active" else status, prep, created),
            )
            if refund:
                db.execute("INSERT INTO order_fulfillment(order_id,merchant_id,refunded_at) VALUES (?,?,?)",
                           (i, merchant, refund))
            product = 3 if merchant == 2 else (2 if i == 3 else 1)
            name = {1: "雞腿便當", 2: "排骨便當", 3: "紅茶"}[product]
            db.execute("INSERT INTO order_items(order_id,product_id,product_name,quantity,unit_price) "
                       "VALUES (?,?,?,?,?)", (i, product, name, 2 if i == 2 else 1, amount))
    return registered_app


def login(app, shop):
    client = app.test_client()
    client.get("/login")
    with client.session_transaction() as session:
        token = session["_csrf"]
    response = client.post("/login", data={"csrf_token": token, "username": f"shop-{shop}",
                                           "password": "test-only-password"})
    assert response.status_code == 302
    return client


def test_dashboard_ranges_and_scope(report_app):
    with report_app.app_context():
        args = dashboard.resolve_range("today")
        report = dashboard.merchant_dashboard(1, *args)
        assert (report["revenue"], report["count"], report["average"]) == (360, 3, 120)
        assert report["progress"] == {"pending": 2, "preparing": 1, "ready": 1, "picked_up": 1, "cancelled": 1}
        assert [(p["name"], p["quantity"]) for p in report["products"]] == [("雞腿便當", 3), ("排骨便當", 1)]
        assert [(p["day"], p["value"]) for p in report["chart"]] == [("2026-12-18", 360)]
        for period, days in (("week", 7), ("month", 30)):
            result = dashboard.merchant_dashboard(1, *dashboard.resolve_range(period))
            assert result["revenue"] == 460
            assert len(result["chart"]) == days
        custom = dashboard.merchant_dashboard(1, *dashboard.resolve_range("custom", "2026-12-18", "2026-12-19"))
        assert [p["value"] for p in custom["chart"]] == [360, 500]
        empty = dashboard.merchant_dashboard(1, *dashboard.resolve_range("custom", "2025-01-01", "2025-01-02"))
        assert (empty["revenue"], empty["count"], empty["average"], empty["products"]) == (0, 0, 0, [])


def test_dashboard_auth_validation_and_no_store(report_app):
    assert report_app.test_client().get("/merchant/dashboard").status_code == 302
    client = login(report_app, 1)
    response = client.get("/merchant/dashboard?merchant_id=2")
    assert response.status_code == 200 and response.cache_control.no_store
    assert "雞腿便當" in response.text and "紅茶" not in response.text and "NT$360" in response.text
    assert "紅茶" in login(report_app, 2).get("/merchant/dashboard").text
    for query in ("period=invalid", "period=custom", "period=custom&start=2026-12-20&end=2026-12-18",
                  "period=custom&start=2026-02-30&end=2026-03-01"):
        assert client.get("/merchant/dashboard?" + query).status_code == 400
    assert client.post("/merchant/products", data={"name": "x", "price": 1}).status_code == 400
    with client.session_transaction() as session:
        session["user_id"] = 999999
    assert client.get("/merchant/dashboard").status_code == 302


def test_dashboard_migration_is_repeatable_and_preserves_data(registered_app):
    with registered_app.app_context():
        db = get_db()
        db.execute("INSERT INTO orders(session_token,merchant_id,total_amount,payment_status) VALUES ('x',1,50,'paid')")
        db.execute("ALTER TABLE merchants DROP COLUMN business_status")
        assert init_db() is True
        assert tuple(db.execute("SELECT total_amount,payment_status,closed_reason FROM orders").fetchone()) == (50, "paid", None)
        db.execute("UPDATE orders SET closed_reason='cancelled'")
        db.execute("UPDATE order_fulfillment SET pickup_code=NULL,refunded_at='2026-12-18 00:00:00'")
        assert init_db() is False
        assert db.execute("SELECT refunded_at FROM order_fulfillment").fetchone()[0] == "2026-12-18 00:00:00"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_cancelled_and_refunded_orders_cannot_be_paid_or_advanced(registered_app):
    from backend.models import DomainError, advance_preparation, pay_order

    with registered_app.app_context():
        db = get_db()
        # Emulate the two legacy FrontUI columns and verify migration before use.
        db.execute("ALTER TABLE orders ADD COLUMN order_status TEXT DEFAULT 'active'")
        db.execute("ALTER TABLE orders ADD COLUMN refunded_at TEXT")
        db.execute("INSERT INTO orders(session_token,merchant_id,total_amount,order_status) VALUES ('x',1,50,'cancelled')")
        db.execute("INSERT INTO orders(session_token,merchant_id,total_amount,payment_status,refunded_at) "
                   "VALUES ('x',1,50,'paid','2026-12-18 00:00:00')")
        assert init_db() is True
        assert not init_db()
        assert db.execute("SELECT count(*) FROM orders WHERE closed_reason='cancelled'").fetchone()[0] == 2
        assert tuple(db.execute("SELECT refunded_at,pickup_code FROM order_fulfillment WHERE order_id=2").fetchone()) == (
            "2026-12-18 00:00:00", None)
        for order_id in (1, 2):
            with pytest.raises(DomainError):
                pay_order("x", order_id)
            with pytest.raises(DomainError):
                advance_preparation(1, order_id, "preparing")
