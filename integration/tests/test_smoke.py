import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from backend.app import create_app
from backend.models import get_db, init_db


@pytest.fixture
def app(registered_app):
    registered_app.config["CSRF_ENABLED"] = False
    return registered_app


@pytest.fixture
def client(app):
    return app.test_client()


def login_token(client, token="student-a", merchant_id=1, role="student"):
    client.post("/logout")
    username = token if role == "student" else f"shop-{merchant_id}"
    if role == "student":
        response = client.post("/register", data={
            "role": role, "student_number": token, "password": "test-only-password",
            "confirm_password": "test-only-password",
        })
        assert response.location == "/login"
    return client.post("/login", data={"username": username, "password": "test-only-password"})


def add(client, product_id, quantity=1, follow=True):
    return client.post("/cart/add", data={"product_id": product_id, "quantity": quantity}, follow_redirects=follow)


def checkout_key(client):
    page = client.get("/checkout").text
    return re.search(r'name="idempotency_key" value="([^"]+)"', page)[1]


def test_health_schema_foreign_keys_and_idempotent_init(app, client):
    assert client.get("/health").get_json() == {"status": "ok"}
    with app.app_context():
        db = get_db()
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"merchants", "products", "carts", "cart_items", "checkout_batches", "orders", "order_items"} <= tables
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        before = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        init_db()
        assert db.execute("SELECT COUNT(*) FROM products").fetchone()[0] == before


def test_registered_merchants_menu(app, client):
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM merchants").fetchone()[0] == 2
        assert get_db().execute("SELECT COUNT(*) FROM products").fetchone()[0] == 4
    login_token(client)
    page = client.get("/menu").get_data(as_text=True)
    assert "雞腿便當" in page and "NT$85" in page and "紅茶" in page


def test_add_accumulates_and_cart_context_is_complete(app, client):
    login_token(client)
    response = add(client, 1, 2)
    assert response.request.path == "/menu"
    assert "已加入購物車" in response.get_data(as_text=True)
    add(client, 1, 1)
    page = client.get("/cart").get_data(as_text=True)
    assert "雞腿便當" in page and 'value="3"' in page and "NT$255" in page
    with app.app_context():
        assert get_db().execute("SELECT quantity FROM cart_items").fetchone()[0] == 3


@pytest.mark.parametrize("quantity", ["0", "-1", "1.5", "abc", ""])
def test_invalid_quantity_is_rejected(app, client, quantity):
    login_token(client)
    response = client.post("/cart/add", data={"product_id": 1, "quantity": quantity}, follow_redirects=True)
    assert "格式不正確" in response.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM cart_items").fetchone()[0] == 0


def test_update_and_remove_cart(app, client):
    login_token(client); add(client, 1, 1)
    page = client.post("/cart/update", data={"product_id": 1, "quantity": 2}, follow_redirects=True).get_data(as_text=True)
    assert 'value="2"' in page and "NT$170" in page
    page = client.post("/cart/remove", data={"product_id": 1}, follow_redirects=True).get_data(as_text=True)
    assert "購物車是空的" in page


def test_update_rejects_unavailable_product(app, client):
    login_token(client); add(client, 1, 1)
    with app.app_context(): get_db().execute("UPDATE products SET is_available=0 WHERE id=1")
    page = client.post("/cart/update", data={"product_id": 1, "quantity": 2}, follow_redirects=True).get_data(as_text=True)
    assert "已下架" in page
    with app.app_context():
        assert get_db().execute("SELECT quantity FROM cart_items").fetchone()[0] == 1


def test_empty_cart_and_checkout_states(client):
    login_token(client)
    assert "購物車是空的" in client.get("/cart").get_data(as_text=True)
    assert "目前沒有可結帳的商品" in client.get("/checkout").get_data(as_text=True)


def test_multi_merchant_order_snapshot_total_and_idempotency(app, client):
    login_token(client); add(client, 1, 2); add(client, 3, 1)
    key = checkout_key(client)
    response = client.post("/orders/create", data={"idempotency_key": key}, follow_redirects=True)
    body = response.get_data(as_text=True)
    assert "訂單已建立" in body and "NT$170" in body and "NT$25" in body
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM cart_items").fetchone()[0] == 0
        snapshots = [tuple(row) for row in db.execute("SELECT product_name,unit_price,quantity FROM order_items ORDER BY id")]
        assert snapshots == [("雞腿便當", 85, 2), ("紅茶", 25, 1)]
    client.post("/orders/create", data={"idempotency_key": key})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 2


def test_checkout_rolls_back_when_product_unavailable(app, client):
    login_token(client); add(client, 1, 1); add(client, 3, 1)
    key = checkout_key(client)
    with app.app_context(): get_db().execute("UPDATE products SET is_available=0 WHERE id=3")
    response = client.post("/orders/create", data={"idempotency_key": key}, follow_redirects=True)
    assert "已下架" in response.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM cart_items").fetchone()[0] == 2


def test_payment_is_owner_only_and_not_repeatable(app, client):
    login_token(client); add(client, 1); key = checkout_key(client)
    client.post("/orders/create", data={"idempotency_key": key})
    with app.app_context(): order_id = get_db().execute("SELECT id FROM orders").fetchone()[0]
    other = app.test_client(); login_token(other, "student-b")
    assert "找不到可付款" in other.post("/payment/mock", data={"order_id": order_id}, follow_redirects=True).get_data(as_text=True)
    assert "模擬付款成功" in client.post("/payment/mock", data={"order_id": order_id}, follow_redirects=True).get_data(as_text=True)
    assert "已付款" in client.post("/payment/mock", data={"order_id": order_id}, follow_redirects=True).get_data(as_text=True)


def test_merchant_data_is_isolated(app, client):
    login_token(client, role="merchant")
    products_a = client.get("/merchant/products").get_data(as_text=True)
    assert "雞腿便當" in products_a and "紅茶" not in products_a
    login_token(client, merchant_id=2, role="merchant")
    products_b = client.get("/merchant/products").get_data(as_text=True)
    assert "紅茶" in products_b and "雞腿便當" not in products_b


def test_merchant_orders_renders_only_own_store(app, client):
    login_token(client, merchant_id=1)
    add(client, 1, 2)
    add(client, 3, 1)
    key = checkout_key(client)
    client.post("/orders/create", data={"idempotency_key": key})

    login_token(client, role="merchant")
    response = client.get("/merchant/orders")
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "雞腿便當 × 2" in page
    assert "NT$170" in page
    assert "紅茶 × 1" not in page
    assert "NT$25" not in page
    assert "校園食堂" in page
    assert "飲料店" not in page
    assert "未付款" in page
    assert "查看本店的學生訂單" in page


def test_demo_roles_share_the_order_and_payment_workflow(app):
    student = app.test_client()
    merchant = app.test_client()
    assert student.get("/menu").headers["Location"] == "/login"
    assert student.get("/login").status_code == 200
    assert login_token(student).headers["Location"] == "/menu"
    assert login_token(merchant, role="merchant").headers["Location"] == "/merchant/products"
    assert student.get("/merchant/orders").status_code == 403
    assert merchant.post("/cart/add").status_code == 403

    product_name = "整合驗收餐點"
    product_page = merchant.post(
        "/merchant/products", data={"name": product_name, "price": 42}, follow_redirects=True
    )
    assert product_name in product_page.get_data(as_text=True)
    assert product_name in student.get("/menu").get_data(as_text=True)
    with app.app_context():
        product_id = get_db().execute("SELECT id FROM products WHERE name = ?", (product_name,)).fetchone()["id"]

    assert add(student, product_id).status_code == 200
    assert product_name in student.get("/cart").get_data(as_text=True)
    key = checkout_key(student)
    order = student.post("/orders/create", data={"idempotency_key": key}, follow_redirects=True)
    assert "訂單已建立" in order.get_data(as_text=True)
    with app.app_context():
        order_id = get_db().execute("SELECT id FROM orders").fetchone()["id"]

    payment = student.post("/payment/mock", data={"order_id": order_id}, follow_redirects=True)
    assert "模擬付款成功" in payment.get_data(as_text=True)
    order_page = merchant.get("/merchant/orders").get_data(as_text=True)
    assert product_name in order_page
    assert "已付款" in order_page

    assert student.post("/logout").headers["Location"] == "/login"
    assert student.get("/checkout").headers["Location"] == "/login"


def test_legacy_database_migration_preserves_products(tmp_path):
    path = tmp_path / "legacy.db"
    db = sqlite3.connect(path)
    db.executescript("CREATE TABLE products(id INTEGER PRIMARY KEY,name TEXT NOT NULL,price INTEGER NOT NULL); INSERT INTO products VALUES(1,'舊商品',50);")
    db.close()
    application = create_app({"TESTING": True, "DATABASE": str(path)})
    with application.app_context():
        assert models_migrate() is True
        row = get_db().execute("SELECT p.name,p.price,m.name FROM products p JOIN merchants m ON m.id=p.merchant_id").fetchone()
        assert tuple(row) == ("舊商品", 50, "校園食堂")
    runner = application.test_cli_runner()
    assert "校園食堂" in runner.invoke(args=["unlinked-merchants"]).output
    result = runner.invoke(args=["link-merchant", "1", "legacy-shop"], input="test-only-password\ntest-only-password\n")
    assert result.exit_code == 0
    assert runner.invoke(args=["migrate-db"]).exit_code == 0
    with application.app_context():
        row = get_db().execute(
            "SELECT u.username,p.name FROM users u JOIN products p ON p.merchant_id=u.merchant_id"
        ).fetchone()
        assert tuple(row) == ("legacy-shop", "舊商品")


def models_migrate():
    from backend.models import migrate_legacy_db
    return migrate_legacy_db()


@pytest.fixture
def merchant(app):
    client = app.test_client()
    login_token(client, role="merchant")
    return client


def place_orders(app, student, *product_ids):
    for product_id in product_ids:
        add(student, product_id)
    key = checkout_key(student)
    student.post("/orders/create", data={"idempotency_key": key})
    with app.app_context():
        rows = get_db().execute(
            "SELECT o.id FROM orders o JOIN checkout_batches b ON b.id=o.checkout_batch_id "
            "WHERE b.idempotency_key=? ORDER BY o.merchant_id", (key,)
        )
        return [row["id"] for row in rows]


def order_states(app):
    with app.app_context():
        return [tuple(row) for row in get_db().execute(
            "SELECT payment_status, preparation_status FROM orders ORDER BY id"
        )]


def test_preparation_requires_payment_and_existing_order(app, client, merchant):
    login_token(client)
    order_id, = place_orders(app, client, 1)
    page = merchant.get("/merchant/orders").get_data(as_text=True)
    assert "未付款" in page and "待接單" in page and "接單並備餐" not in page
    for target_id, message in [(order_id, "尚未完成付款"), (order_id + 1, "找不到指定訂單")]:
        response = merchant.post(
            f"/merchant/orders/{target_id}/preparation", data={"target_status": "preparing"}, follow_redirects=True
        )
        assert message in response.get_data(as_text=True)
    assert order_states(app) == [("unpaid", "pending")]


def test_only_merchant_can_update_preparation(app, client):
    login_token(client)
    order_id, = place_orders(app, client, 1)
    client.post("/payment/mock", data={"order_id": order_id})
    url = f"/merchant/orders/{order_id}/preparation"
    assert client.post(url, data={"target_status": "preparing"}).status_code == 403
    assert app.test_client().post(url, data={"target_status": "preparing"}).headers["Location"] == "/login"
    assert order_states(app) == [("paid", "pending")]


@pytest.mark.parametrize("target", ["ready", "picked_up", "unknown", ""])
def test_preparation_rejects_skips_and_invalid_status(app, client, merchant, target):
    login_token(client)
    order_id, = place_orders(app, client, 1)
    client.post("/payment/mock", data={"order_id": order_id})
    response = merchant.post(
        f"/merchant/orders/{order_id}/preparation", data={"target_status": target}, follow_redirects=True
    )
    assert "操作無效" in response.get_data(as_text=True)
    assert order_states(app) == [("paid", "pending")]


@pytest.mark.parametrize("paid", [True, False])
def test_cancel_preserves_history_and_blocks_actions(app, client, merchant, paid):
    login_token(client)
    order_id, = place_orders(app, client, 1)
    url = f"/orders/{order_id}/cancel"
    if paid:
        client.post("/payment/mock", data={"order_id": order_id})
    other = app.test_client()
    login_token(other, "student-b")
    other.post(url, data={"confirm": "yes"})
    assert client.post(url).status_code == 400
    assert len(client.get("/orders/updates").json["orders"]) == 1
    for _ in range(2):
        client.post(url, data={"confirm": "yes"})
    client.post("/payment/mock", data={"order_id": order_id})
    merchant.post(f"/merchant/orders/{order_id}/preparation", data={"target_status": "preparing"})
    assert order_states(app) == [("paid" if paid else "unpaid", "pending")]
    for page in (client.get("/orders"), client.get("/checkout"), merchant.get("/merchant/orders")):
        assert "已取消" in page.text and "雞腿便當" in page.text
        assert ("已退款" in page.text) == paid
    assert merchant.get("/orders/updates").json["orders"] == []
    assert pickup(app, order_id) is None


def test_merchant_cancellation(app, client, merchant):
    login_token(client)
    for stage in ("unpaid", "pending", "preparing", "ready", "picked_up"):
        oid, other = place_orders(app, client, 1, 3)
        url = f"/merchant/orders/{oid}/cancel"
        assert client.post(url, data={"confirm": "yes"}).status_code == 403
        assert merchant.post(url).status_code == 400
        merchant.post(f"/merchant/orders/{other}/cancel", data={"confirm": "yes"})
        if stage != "unpaid":
            client.post("/payment/mock", data={"order_id": oid})
        for status in ("preparing", "ready", "picked_up"):
            if stage in ("unpaid", "pending"):
                break
            merchant.post(f"/merchant/orders/{oid}/preparation",
                          data={"target_status": status, "pickup_code": pickup(app, oid)})
            if stage == status:
                break
        for _ in range(2):
            merchant.post(url, data={"confirm": "yes"})
        active = stage in ("preparing", "ready")
        assert bool(pickup(app, oid)) == active
        page = client.get("/checkout").text
        assert ("商家已取消訂單" in page) == (stage in ("unpaid", "pending"))
        assert ("已退款" in page) == (stage == "pending")
        assert other in [r["id"] for r in client.get("/orders/updates").json["orders"]]
        assert (oid in [r["id"] for r in merchant.get("/orders/updates").json["orders"]]) == active
    assert client.get("/orders").text.count("商家已取消訂單") == 2


def test_pickup_protection(app, client, merchant):
    login_token(client)
    order_id, = place_orders(app, client, 1)
    assert "取餐碼" not in client.get("/orders").text
    client.post("/payment/mock", data={"order_id": order_id})
    code = pickup(app, order_id)
    assert len(code) == 6 and code.isdigit()
    assert code in client.get("/orders").text and code in client.get("/checkout").text
    assert code not in merchant.get("/merchant/orders").text
    url = f"/merchant/orders/{order_id}/preparation"
    for status in ("preparing", "ready"):
        merchant.post(url, data={"target_status": status})
        client.post(f"/orders/{order_id}/cancel", data={"confirm": "yes"})
    other = app.test_client()
    login_token(other, merchant_id=2, role="merchant")
    data = {"target_status": "picked_up", "pickup_code": code}
    other.post(url, data=data)
    for _ in range(5):
        merchant.post(url, data={**data, "pickup_code": "wrong"})
    merchant.post(url, data=data)
    assert order_states(app) == [("paid", "ready")]
    with app.app_context():
        get_db().execute("UPDATE order_fulfillment SET retry_at=0")
    merchant.post(url, data=data)
    assert pickup(app, order_id) is None
    assert order_states(app) == [("paid", "picked_up")]


def test_competing_fulfillment_actions(app, client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from backend import models

    login_token(client)
    first, second = place_orders(app, client, 1, 3)
    for oid in (first, second):
        client.post("/payment/mock", data={"order_id": oid})
    with client.session_transaction() as state:
        token = state["cart_token"]

    def race(a, b):
        gate = Barrier(2)
        def run(fn):
            with app.app_context():
                gate.wait(timeout=5)
                try:
                    fn()
                    return True
                except models.DomainError:
                    return False
        with ThreadPoolExecutor(2) as pool:
            assert sum(pool.map(run, (a, b))) == 1

    race(lambda: models.cancel_order(token, first),
         lambda: models.advance_preparation(1, first, "preparing"))
    with app.app_context():
        models.advance_preparation(2, second, "preparing")
        models.advance_preparation(2, second, "ready")
    code = pickup(app, second)
    def collect():
        models.redeem(2, second, code)
    race(collect, collect)
    with app.app_context():
        assert get_db().execute("SELECT picked_up_at FROM order_fulfillment WHERE order_id=?", (second,)).fetchone()[0]


def pickup(app, order_id):
    with app.app_context():
        return get_db().execute("SELECT pickup_code FROM order_fulfillment WHERE order_id=?", (order_id,)).fetchone()[0]


def test_preparation_progress_and_replays_are_visible_to_student(app, client, merchant):
    login_token(client)
    order_id, = place_orders(app, client, 1)
    url = f"/merchant/orders/{order_id}/preparation"
    client.post("/payment/mock", data={"order_id": order_id})
    assert "待接單" in client.get("/checkout").get_data(as_text=True)
    for target, label in [("preparing", "備餐中"), ("ready", "可取餐"), ("picked_up", "已取餐")]:
        page = merchant.get("/merchant/orders").get_data(as_text=True)
        assert f'action="{url}"' in page and f'name="target_status" value="{target}"' in page
        for _ in range(2):
            response = merchant.post(url, data={"target_status": target, "pickup_code": pickup(app, order_id) or ""})
            assert response.headers["Location"] == "/merchant/orders"
            assert order_states(app) == [("paid", target)]
            checkout = client.get("/checkout").get_data(as_text=True)
            assert "已付款" in checkout and label in checkout

    page = merchant.get("/merchant/orders").get_data(as_text=True)
    assert "已取餐" in page and 'name="target_status"' not in page
    merchant.post(url, data={"target_status": "preparing"})
    assert order_states(app) == [("paid", "picked_up")]


def test_poll_access_logs(caplog):
    import logging
    logger = logging.getLogger("werkzeug")
    with caplog.at_level(logging.INFO, logger="werkzeug"):
        for path, code in (("/orders/updates", 200), ("/orders/updates", 401),
                           ("/orders/updates", 500), ("/orders", 200)):
            logger.info('localhost - - [time] "GET %s HTTP/1.1" %s -', path, code)
    assert len(caplog.records) == 3
    assert "401" in caplog.text and "500" in caplog.text and "GET /orders HTTP" in caplog.text


def test_log_only_actual_order_changes(app, client, merchant, caplog):
    login_token(client)
    add(client, 1)
    key = checkout_key(client)
    for _ in range(2):
        client.post("/orders/create", data={"idempotency_key": key})
        client.post("/payment/mock", data={"order_id": 1})
    for status in ("preparing", "preparing", "ready", "picked_up"):
        merchant.post("/merchant/orders/1/preparation", data={"target_status": status, "pickup_code": pickup(app, 1)})
    events = [msg for msg in caplog.messages if msg.startswith("[訂單 #1]")]
    assert [msg.split("｜")[0] for msg in events] == [
        "[訂單 #1] " + action for action in ("已建立", "模擬付款成功", "備餐中", "可取餐", "已取餐")
    ]


def test_live_updates_are_private_and_follow_pickup(app, client, merchant):
    path = "/orders/updates"
    other = app.test_client()
    assert other.get(path).status_code == 401
    login_token(other, "student-b")
    login_token(client)
    assert merchant.get(path).json["orders"] == []
    first, second = place_orders(app, client, 1, 3)
    snapshot = merchant.get(path)
    assert snapshot.cache_control.no_store and "Set-Cookie" not in snapshot.headers
    assert [row["id"] for row in snapshot.json["orders"]] == [first]
    assert other.get(path).json["orders"] == []
    client.post("/payment/mock", data={"order_id": first})
    assert merchant.get(path).json["orders"][0]["payment_status"] == "paid"
    for status in ("preparing", "ready", "picked_up"):
        merchant.post(f"/merchant/orders/{first}/preparation", data={"target_status": status, "pickup_code": pickup(app, 1)})
        states = {row["id"]: row["preparation_status"] for row in client.get(path).json["orders"]}
        assert states[second] == "pending"
        assert states.get(first) == (None if status == "picked_up" else status)
        assert other.get(path).json["orders"] == []
    assert merchant.get(path).json["orders"] == []
    assert "已取餐" in client.get("/orders").text


def test_split_orders_progress_independently_and_stay_in_latest_student_batch(app, client, merchant):
    login_token(client)
    first, second = place_orders(app, client, 1, 3)
    for order_id in (first, second):
        client.post("/payment/mock", data={"order_id": order_id})
    login_token(merchant, merchant_id=2, role="merchant")
    merchant.post(f"/merchant/orders/{second}/preparation", data={"target_status": "preparing"})
    assert order_states(app) == [("paid", "pending"), ("paid", "preparing")]
    page = client.get("/checkout").get_data(as_text=True)
    assert "待接單" in page and "備餐中" in page
    other = app.test_client()
    login_token(other, "student-b")
    assert "備餐中" not in other.get("/checkout").get_data(as_text=True)
    place_orders(app, client, 2)
    assert "備餐中" not in client.get("/checkout").get_data(as_text=True)


def test_migrate_db_preserves_orders_and_progress_on_rerun(app, client, merchant):
    login_token(client)
    first, _ = place_orders(app, client, 1, 3)
    client.post("/payment/mock", data={"order_id": first})
    with app.app_context():
        db = get_db()
        # Reproduce the previous multi-merchant schema in the temporary test database.
        for column in ("preparation_status", "accepted_at", "prep_minutes", "expires_at", "closed_reason"):
            db.execute(f"ALTER TABLE orders DROP COLUMN {column}")
        db.execute("ALTER TABLE merchants DROP COLUMN prep_minutes")
        db.execute("ALTER TABLE products DROP COLUMN stock")
        db.execute("ALTER TABLE order_items DROP COLUMN reserved")
        product_query = "SELECT id,merchant_id,name,description,price,image_url,is_available FROM products ORDER BY id"
        item_query = "SELECT id,order_id,product_id,product_name,quantity,unit_price FROM order_items ORDER BY id"
        products = db.execute(product_query).fetchall()
        orders = db.execute("SELECT * FROM orders ORDER BY id").fetchall()
        items = db.execute(item_query).fetchall()

    runner = app.test_cli_runner()
    result = runner.invoke(args=["migrate-db"])
    assert result.exit_code == 0 and "已保留資料並升級" in result.output
    assert order_states(app) == [("paid", "pending"), ("unpaid", "pending")]
    with app.app_context():
        db = get_db()
        assert db.execute(product_query).fetchall() == products
        assert db.execute("SELECT COUNT(stock) FROM products").fetchone()[0] == 0
        assert db.execute("SELECT SUM(reserved) FROM order_items").fetchone()[0] == 0
        assert db.execute(item_query).fetchall() == items
        assert db.execute(
            "SELECT id, session_token, merchant_id, checkout_batch_id, total_amount, payment_status, created_at "
            "FROM orders ORDER BY id"
        ).fetchall() == orders
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    merchant.post(f"/merchant/orders/{first}/preparation", data={"target_status": "preparing"})
    result = runner.invoke(args=["migrate-db"])
    assert result.exit_code == 0 and "已是最新版" in result.output
    assert order_states(app) == [("paid", "preparing"), ("unpaid", "pending")]


def test_product_edits_and_disabling_preserve_order_history(app, client, merchant):
    login_token(client)
    first, = place_orders(app, client, 1)
    add(client, 1, 2)
    assert "商品資訊已更新" in merchant.post(
        "/merchant/products/1/edit", data={"name": "新雞腿便當", "price": 105}, follow_redirects=True
    ).get_data(as_text=True)
    menu = client.get("/menu").get_data(as_text=True)
    assert "新雞腿便當" in menu and "NT$105" in menu
    assert "商品已下架" in merchant.post(
        "/merchant/products/1/availability", data={"is_available": "0"}, follow_redirects=True
    ).get_data(as_text=True)
    assert "新雞腿便當" not in client.get("/menu").get_data(as_text=True)
    assert "已下架" in add(client, 1).get_data(as_text=True)
    key = checkout_key(client)
    assert "已下架" in client.post(
        "/orders/create", data={"idempotency_key": key}, follow_redirects=True
    ).get_data(as_text=True)
    history = client.get("/orders").get_data(as_text=True)
    assert "雞腿便當" in history and "NT$85" in history and "新雞腿便當" not in history
    with app.app_context():
        db = get_db()
        assert tuple(db.execute("SELECT product_name,unit_price,quantity FROM order_items WHERE order_id=?", (first,)).fetchone()) == ("雞腿便當", 85, 1)
        assert db.execute("SELECT total_amount FROM orders WHERE id=?", (first,)).fetchone()[0] == 85
    merchant.post("/merchant/products/1/availability", data={"is_available": "1"})
    assert "新雞腿便當" in client.get("/menu").get_data(as_text=True)
    key = checkout_key(client)
    client.post("/orders/create", data={"idempotency_key": key})
    history = client.get("/orders").get_data(as_text=True)
    assert "雞腿便當" in history and "新雞腿便當" in history and "NT$210" in history


@pytest.mark.parametrize("data", [
    {"name": " ", "price": "10"}, {"name": "有效", "price": "0"},
    {"name": "有效", "price": "1.5"}, {"name": "有效", "price": "9223372036854775808"},
])
def test_product_edit_validation_and_ownership(app, merchant, data):
    merchant.post("/merchant/products/1/edit", data=data)
    merchant.post("/merchant/products/3/edit", data={"name": "越權", "price": 99})
    merchant.post("/merchant/products/3/availability", data={"is_available": "0"})
    merchant.post("/merchant/products/1/availability", data={"is_available": "invalid"})
    with app.app_context():
        db = get_db()
        assert tuple(db.execute("SELECT name,price,is_available FROM products WHERE id=1").fetchone()) == ("雞腿便當", 85, 1)
        assert tuple(db.execute("SELECT name,price,is_available FROM products WHERE id=3").fetchone()) == ("紅茶", 25, 1)


def test_student_orders_all_batches_private_and_payment_returns_to_history(app, client, merchant):
    login_token(client)
    assert "目前沒有訂單" in client.get("/orders").get_data(as_text=True)
    first, = place_orders(app, client, 1)
    second, third = place_orders(app, client, 2, 3)
    response = client.post("/payment/mock", data={"order_id": first, "return_to": "orders"}, follow_redirects=True)
    assert response.request.path == "/orders"
    merchant.post(f"/merchant/orders/{first}/preparation", data={"target_status": "preparing"})
    page = client.get("/orders").get_data(as_text=True)
    assert all(f"訂單 #{order_id}" in page for order_id in (first, second, third))
    assert all(value in page for value in ("已付款", "未付款", "備餐中", "待接單", "NT$85", "紅茶"))
    other = app.test_client()
    login_token(other, "student-b")
    assert "目前沒有訂單" in other.get("/orders").get_data(as_text=True)
    assert merchant.get("/orders").status_code == 403
    assert app.test_client().get("/orders").headers["Location"] == "/login"


def test_pickup_adjustment_and_delay(app, client, merchant):
    login_token(client)
    other = app.test_client()
    login_token(other, merchant_id=2, role="merchant")
    first, second = place_orders(app, client, 1, 3)
    for oid in (first, second):
        client.post("/payment/mock", data={"order_id": oid})
    path = f"/merchant/orders/{first}"
    assert client.post("/merchant/minutes", data={"minutes": 12}).status_code == 403
    merchant.post("/merchant/minutes", data={"minutes": 25})
    for bad in ("-1", "", "2.5", "1441"):
        merchant.post("/merchant/minutes", data={"minutes": bad})
        merchant.post(path + "/preparation", data={"minutes": bad, "target_status": "preparing"})
    assert order_states(app)[0] == ("paid", "pending")
    merchant.post(path + "/preparation", data={"target_status": "preparing"})
    other.post(f"/merchant/orders/{second}/preparation", data={"minutes": 7, "target_status": "preparing"})
    other.post(path + "/minutes", data={"minutes": 90})
    with app.app_context():
        db = get_db()
        assert [r[0] for r in db.execute("SELECT prep_minutes FROM orders ORDER BY id")] == [25, 7]
        db.execute("UPDATE orders SET accepted_at=datetime('now','-10 minutes') WHERE id=?", (first,))

    def snapshot():
        return next(o for o in client.get("/orders/updates").json["orders"] if o["id"] == first)

    assert not snapshot()["delayed"]
    merchant.post(path + "/minutes", data={"minutes": 5})
    assert snapshot()["delayed"]
    for url in ("/orders", "/checkout"):
        page = client.get(url).text
        assert "已延遲" in page and page.count("預估取餐") == 2
    merchant.post(path + "/preparation", data={"target_status": "ready"})
    merchant.post(path + "/minutes", data={"minutes": 8})
    assert snapshot()["eta"] is None and "已延遲" not in client.get("/orders").text


def test_last_serving_concurrent_checkout(app):
    from backend import models

    with app.app_context():
        get_db().execute("UPDATE products SET stock=1 WHERE id=1")
    barrier = Barrier(2)

    def checkout(token):
        with app.app_context():
            models.add_cart_item(token, 1, 1)
            key = models.get_cart_summary(token)[2]
            barrier.wait(timeout=5)
            try:
                models.create_orders_from_cart(token, key)
            except models.DomainError as error:
                assert "庫存不足" in str(error)
                return False
            assert models.create_orders_from_cart(token, key)[1]
            return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(checkout, ("a", "b"))) == [False, True]
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT stock FROM products WHERE id=1").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM orders").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM cart_items").fetchone()[0] == 1


def test_stock_rollback_cancel_expiry_and_restock(app, client, merchant):
    login_token(client)
    edit = "/merchant/products/1/edit"
    fields = {"name": "雞腿便當", "price": 85}
    for bad in ("-1", "1.5", "a"):
        assert "庫存必須" in merchant.post(edit, data=dict(fields, stock=bad), follow_redirects=True).text
    merchant.post(edit, data=dict(fields, stock=1))
    add(client, 1)
    add(client, 3)
    key = checkout_key(client)
    with app.app_context():
        get_db().execute("UPDATE products SET stock=0 WHERE id=3")
    assert "庫存不足" in client.post("/orders/create", data={"idempotency_key": key}, follow_redirects=True).text
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT stock FROM products WHERE id=1").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM checkout_batches").fetchone()[0] == 0
        db.execute("UPDATE products SET stock=1 WHERE id=3")
    client.post("/orders/create", data={"idempotency_key": key})
    assert client.get("/menu").text.count("已售完") == 2
    assert "庫存不足" in add(client, 1).text
    merchant.post(edit, data=dict(fields, stock=1, original=1))
    assert client.get("/menu").text.count("已售完") == 2
    stranger = app.test_client()
    login_token(stranger, "student-b")
    stranger.post("/orders/1/cancel", data={"confirm": "yes"})
    assert "已取消" not in client.get("/orders").text
    for _ in range(2):
        client.post("/orders/1/cancel", data={"confirm": "yes"})
    with app.app_context():
        get_db().execute("UPDATE orders SET expires_at=CURRENT_TIMESTAMP WHERE id=2")
    client.post("/payment/mock", data={"order_id": 2})
    assert client.get("/orders/updates").json["orders"] == []
    page = client.get("/orders").text
    assert "已取消" in page and "已逾期" in page
    assert client.get("/menu").text.count("剩餘 1 份") == 2
    merchant.post(edit, data=dict(fields, stock=0))
    assert "已售完" in client.get("/menu").text
    merchant.post(edit, data=dict(fields, stock=4))
    assert "剩餘 4 份" in client.get("/menu").text
    add(client, 1, 4)
    assert checkout_key(client)


@pytest.mark.parametrize("actor", ["student", "merchant"])
def test_refund_returns_only_cancelled_shop_stock_once(app, client, merchant, actor):
    login_token(client)
    with app.app_context():
        get_db().execute("UPDATE products SET stock=1 WHERE id IN (1,3)")
    first, second = place_orders(app, client, 1, 3)
    for oid in (first, second):
        client.post("/payment/mock", data={"order_id": oid})
    second_code = pickup(app, second)
    assert second_code
    browser, prefix = (merchant, "/merchant") if actor == "merchant" else (client, "")
    for _ in range(2):
        browser.post(f"{prefix}/orders/{first}/cancel", data={"confirm": "yes"})
    client.post("/payment/mock", data={"order_id": first})
    assert pickup(app, first) is None
    assert pickup(app, second) == second_code
    with app.app_context():
        db = get_db()
        assert [r[0] for r in db.execute("SELECT stock FROM products WHERE id IN (1,3) ORDER BY id")] == [1, 0]
        row = db.execute("SELECT * FROM order_fulfillment WHERE order_id=?", (first,)).fetchone()
        assert row["cancelled_by"] == actor and row["refunded_at"] and row["cancelled_at"]
        assert db.execute("SELECT closed_reason FROM orders WHERE id=?", (first,)).fetchone()[0] == "cancelled"


def test_upgrade_main_preserves_eta_and_prevents_repayment(app, client, merchant):
    login_token(client)
    with app.app_context():
        get_db().execute("UPDATE products SET stock=4 WHERE id=1")
    active, = place_orders(app, client, 1)
    cancelled, expired = place_orders(app, client, 2, 3)
    client.post("/payment/mock", data={"order_id": active})
    merchant.post(f"/merchant/orders/{active}/preparation", data={"target_status": "preparing", "minutes": 26})
    with app.app_context():
        db = get_db()
        db.execute("DROP TABLE order_fulfillment")
        db.execute("UPDATE orders SET closed_reason='cancelled' WHERE id=?", (cancelled,))
        db.execute("UPDATE orders SET closed_reason='expired' WHERE id=?", (expired,))
        assert init_db()
        code = db.execute("SELECT pickup_code FROM order_fulfillment WHERE order_id=?", (active,)).fetchone()[0]
        assert code and not init_db()
        assert db.execute("SELECT stock FROM products WHERE id=1").fetchone()[0] == 3
        assert db.execute("SELECT prep_minutes FROM orders WHERE id=?", (active,)).fetchone()[0] == 26
    for oid in (cancelled, expired):
        client.post("/payment/mock", data={"order_id": oid})
    with app.app_context():
        # Previously closed main orders must never gain a fulfillment record.
        assert [r[0] for r in get_db().execute("SELECT order_id FROM order_fulfillment")] == [active]
    assert order_states(app) == [("paid", "preparing"), ("unpaid", "pending"), ("unpaid", "pending")]
    assert pickup(app, active) == code
    assert "預估取餐" in client.get("/orders").text


def test_upgrade_pr_cancellation_is_not_reopened(app, client):
    login_token(client)
    oid, = place_orders(app, client, 1)
    client.post("/payment/mock", data={"order_id": oid})
    client.post(f"/orders/{oid}/cancel", data={"confirm": "yes"})
    with app.app_context():
        db = get_db()
        db.execute("ALTER TABLE orders DROP COLUMN closed_reason")
        assert init_db()
        assert not init_db()
        assert db.execute("SELECT closed_reason FROM orders").fetchone()[0] == "cancelled"
    assert "已退款" in client.get("/orders").text
    assert not client.get("/orders/updates").json["orders"]
    assert not pickup(app, oid)


def test_payment_cancellation_and_expiry_race(app, client):
    from backend import models

    login_token(client)
    with app.app_context():
        get_db().execute("UPDATE products SET stock=1 WHERE id=1")
    oid, = place_orders(app, client, 1)
    with client.session_transaction() as state:
        token = state["cart_token"]
    with app.app_context():
        get_db().execute("UPDATE orders SET expires_at=CURRENT_TIMESTAMP")
    gate = Barrier(3)

    def compete(action):
        with app.app_context():
            gate.wait(timeout=5)
            try:
                action()
            except models.DomainError:
                return False
            return True

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(compete, [lambda: models.pay_order(token, oid),
                                          lambda: models.cancel_order(token, oid), models.expire_orders]))
    assert results == [False, False, True]
    with app.app_context():
        db = get_db()
        assert tuple(db.execute("SELECT closed_reason,payment_status FROM orders").fetchone()) == ("expired", "unpaid")
        assert db.execute("SELECT stock FROM products WHERE id=1").fetchone()[0] == 1
        assert not db.execute("SELECT 1 FROM order_fulfillment").fetchone()


@pytest.mark.parametrize("status,label", [("paused", "暫停接單"), ("closed", "已打烊")])
def test_business_status(app, client, merchant, status, label):
    login_token(client)
    first, = place_orders(app, client, 1)
    client.post("/payment/mock", data={"order_id": first})
    add(client, 1)
    add(client, 3)
    key = checkout_key(client)
    path = "/merchant/business-status"
    assert client.post(path, data={"status": status}).status_code == 403
    merchant.post(path, data={"status": status, "merchant_id": 2})
    assert label in client.get("/menu").text
    assert label in add(client, 1).text
    assert label in client.get("/checkout").text
    result = client.post("/orders/create", data={"idempotency_key": key}, follow_redirects=True)
    assert "校園食堂（" + label + "）" in result.text
    assert len(order_states(app)) == 1
    for target in ("preparing", "ready", "picked_up"):
        merchant.post(f"/merchant/orders/{first}/preparation",
                      data={"target_status": target, "pickup_code": pickup(app, first) if target == "picked_up" else ""})
    assert order_states(app) == [("paid", "picked_up")]
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT business_status FROM merchants WHERE id=2").fetchone()[0] == "open"
        db.execute("UPDATE products SET stock=0 WHERE id=3")
    merchant.post(path, data={"status": "open"})
    assert "庫存不足" in client.post("/orders/create", data={"idempotency_key": key}, follow_redirects=True).text
    with app.app_context():
        get_db().execute("UPDATE products SET stock=1 WHERE id=3")
    client.post("/orders/create", data={"idempotency_key": key})
    assert len(order_states(app)) == 3
    assert "庫存不足" in add(client, 3).text


def test_status_upgrade_and_csrf(registered_app):
    with registered_app.app_context():
        db = get_db()
        db.execute("ALTER TABLE merchants DROP COLUMN business_status")
        db.execute("ALTER TABLE products DROP COLUMN stock")
        assert init_db()
        db.execute("UPDATE merchants SET business_status='closed' WHERE id=1")
        assert not init_db()
        assert tuple(db.execute("SELECT name,business_status FROM merchants WHERE id=1").fetchone()) == ("校園食堂", "closed")
    client = registered_app.test_client()
    with client.session_transaction() as state:
        state["user_id"] = 1
    assert client.post("/merchant/business-status", data={"status": "open"}).status_code == 400
