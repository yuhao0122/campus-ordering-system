import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from backend.models import get_db

PASSWORD = "only-for-tests-123"


@pytest.fixture
def app(registered_app):
    return registered_app


def submit(client, path, **data):
    with client.session_transaction() as state:
        data["csrf_token"] = state["_csrf"]
    return client.post(path, data=data, follow_redirects=True)


def register(client, username="alice", role="student", name="Alice", number="A123"):
    page = client.get("/register").get_data(as_text=True)
    assert 'name="csrf_token"' in page
    return submit(client, "/register", role=role, username=username, display_name=name,
                  student_number=number, password=PASSWORD, confirm_password=PASSWORD)


def login(client, name):
    client.get("/login")
    return submit(client, "/login", username=name, password=PASSWORD, role="merchant")


def test_registration_and_history(app):
    c = app.test_client()
    assert "註冊成功" in register(c).text
    assert "已被使用" in register(c, "bob").text
    assert "已被使用" in register(c, "a123", "merchant", "不應建立").text
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT count(*) FROM merchants").fetchone()[0] == 2
        assert db.execute("SELECT password_hash FROM users").fetchone()[0] != PASSWORD
    assert login(c, "A123").request.path == "/menu"
    assert c.get("/merchant/orders").status_code == 403
    assert c.post("/cart/add", data={"product_id": 1, "quantity": 2}).status_code == 400
    submit(c, "/cart/add", product_id=1, quantity=2)
    submit(c, "/logout")
    other = app.test_client()
    login(other, "A123")
    checkout = other.get("/checkout").text
    assert "雞腿便當" in checkout
    key = re.search(r'name="idempotency_key" value="([^"]+)"', checkout)[1]
    submit(other, "/orders/create", idempotency_key=key)
    login(c, "A123")
    assert "雞腿便當" in c.get("/orders").text


def test_shop_registration_and_isolation(app):
    c = app.test_client()
    assert "已被使用" in register(c, "shop", "merchant", "校園食堂").text
    assert "註冊成功" in register(c, "shop", "merchant", "新店").text
    assert login(c, "shop").request.path == "/merchant/products"
    assert c.get("/menu").status_code == 403
    assert submit(c, "/merchant/select", merchant_id=1).status_code == 404
    submit(c, "/merchant/products", name="新品", price=35, merchant_id=1)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT merchant_id FROM products WHERE name='新品'").fetchone()[0] == 3
        db.execute("INSERT INTO orders(session_token,merchant_id,total_amount,payment_status) "
                   "VALUES ('legacy',1,10,'paid')")
    submit(c, "/merchant/orders/1/preparation", target_status="preparing")
    with app.app_context():
        assert get_db().execute("SELECT preparation_status FROM orders").fetchone()[0] == "pending"


def test_login_failure_and_limit(app):
    c = app.test_client()
    register(c)
    for _ in range(10):
        assert "帳號或密碼錯誤" in submit(c, "/login", role="merchant").text
    assert submit(c, "/login").status_code == 429
    assert c.get("/merchant/orders").status_code == 302


def test_student_only_needs_number_and_password(app):
    client = app.test_client()
    client.get("/register")
    assert "註冊成功" in submit(client, "/register", role="student", student_number="B001",
                            password=PASSWORD, confirm_password=PASSWORD).text
    assert submit(client, "/login", username="B001", password="incorrect").request.path == "/login"
    assert login(client, "b001").request.path == "/menu"
    assert login(app.test_client(), "demo-student").request.path == "/login"


def checkout_key(client):
    return re.search(r'name="idempotency_key" value="([^"]+)"', client.get("/checkout").text)[1]


def test_cart_forms_submit_rendered_csrf_token(app):
    student = app.test_client()
    register(student)
    login(student, "A123")
    submit(student, "/cart/add", product_id=1, quantity=1)
    for action, expected in [("update", "NT$170"), ("remove", "購物車是空的")]:
        path = f"/cart/{action}"
        form = student.get("/cart").text.split(f'action="{path}"', 1)[1].split("</form>", 1)[0]
        data = dict(re.findall(r'name="([^"]+)" value="([^"]*)"', form))
        assert data["csrf_token"] and data["product_id"] == "1"
        if action == "update":
            data["quantity"] = "2"
        assert student.post(path, data={**data, "csrf_token": ""}).status_code == 400
        assert expected in student.post(path, data=data, follow_redirects=True).text


def test_same_account_new_cart_and_stale_checkout(app):
    a, b = app.test_client(), app.test_client()
    register(a)
    login(a, "A123")
    login(b, "A123")
    submit(a, "/cart/add", product_id=1, quantity=1)
    original = checkout_key(a)
    submit(a, "/orders/create", idempotency_key=original)
    submit(b, "/cart/add", product_id=1, quantity=1)
    second = checkout_key(a)
    assert second != original
    assert second == checkout_key(b)
    assert "未重複送出" in submit(a, "/orders/create", idempotency_key=original).text
    submit(a, "/orders/create", idempotency_key=second)
    submit(b, "/cart/add", product_id=1, quantity=1)
    stale = checkout_key(a)
    submit(b, "/cart/update", product_id=1, quantity=2)
    assert "已變更" in submit(a, "/orders/create", idempotency_key=stale).text
    assert "NT$170" in a.get("/cart").text
    submit(a, "/orders/create", idempotency_key=checkout_key(a))
    with app.app_context():
        assert [r[0] for r in get_db().execute("SELECT total_amount FROM orders ORDER BY id")] == [85, 85, 170]


def test_simultaneous_checkout_creates_one_batch(app):
    a, b = app.test_client(), app.test_client()
    register(a)
    login(a, "A123")
    login(b, "A123")
    for product_id in (1, 3):
        submit(a, "/cart/add", product_id=product_id, quantity=1)
    barrier = Barrier(2)

    def place(client):
        key = checkout_key(client)
        barrier.wait(timeout=5)
        return submit(client, "/orders/create", idempotency_key=key).text

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(place, (a, b)))
    assert sum("未重複送出" in response for response in responses) == 1
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM checkout_batches").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM cart_items").fetchone()[0] == 0


def test_unlinked_shop_blocks_new_business_until_local_provisioning(app):
    student = app.test_client()
    register(student)
    login(student, "A123")
    submit(student, "/cart/add", product_id=1, quantity=1)
    submit(student, "/orders/create", idempotency_key=checkout_key(student))
    submit(student, "/cart/add", product_id=1, quantity=1)
    # Simulate a pre-account merchant with a pending payment and an existing cart.
    with app.app_context():
        get_db().execute("DELETE FROM users WHERE merchant_id=1")
    runner = app.test_cli_runner()
    assert "校園食堂" in runner.invoke(args=["unlinked-merchants"]).output
    assert "雞腿便當" not in student.get("/menu").text
    assert "暫停接單" in student.get("/cart").text
    assert "找不到指定商品" in submit(student, "/cart/add", product_id=1, quantity=1).text
    assert "暫停接單" in submit(student, "/orders/create", idempotency_key=checkout_key(student)).text
    assert "暫時無法付款" in student.get("/orders").text
    assert not student.get("/orders/updates").json["orders"][0]["merchant_linked"]
    assert "暫時無法付款" in submit(student, "/payment/mock", order_id=1).text
    with app.app_context():
        assert [r[0] for r in get_db().execute("SELECT payment_status FROM orders")] == ["unpaid"]

    def link(username):
        return runner.invoke(args=["link-merchant", "1", username], input=f"{PASSWORD}\n{PASSWORD}\n")

    assert link("shop-2").exit_code != 0
    assert link("old-shop").exit_code == 0
    assert link("another-shop").exit_code != 0
    assert "校園食堂" not in runner.invoke(args=["unlinked-merchants"]).output
    assert "雞腿便當" in student.get("/menu").text
    assert student.get("/orders/updates").json["orders"][0]["merchant_linked"]
    assert "模擬付款成功" in submit(student, "/payment/mock", order_id=1).text
    shop = app.test_client()
    assert "雞腿便當" in login(shop, "old-shop").text
    assert "備餐中" in submit(shop, "/merchant/orders/1/preparation", target_status="preparing").text
    assert "備餐中" in student.get("/orders").text
