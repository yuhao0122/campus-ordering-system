import re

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
