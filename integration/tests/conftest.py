import pytest

from backend.app import create_app
from backend.models import get_db, init_db


@pytest.fixture
def registered_app(tmp_path):
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "test.db")})
    with app.app_context():
        init_db()
        for table in ("users", "merchants", "products"):
            assert not get_db().execute(f"SELECT 1 FROM {table}").fetchone()

    for i, (name, products) in enumerate((
        ("校園食堂", (("雞腿便當", 85), ("排骨便當", 90))),
        ("飲料店", (("紅茶", 25), ("奶茶", 35))),
    ), 1):
        client = app.test_client()
        client.get("/register")

        def post(path, **data):
            with client.session_transaction() as state:
                data["csrf_token"] = state["_csrf"]
            return client.post(path, data=data, follow_redirects=True)

        credentials = dict(username=f"shop-{i}", password="test-only-password")
        assert post("/register", role="merchant", display_name=name,
                    confirm_password=credentials["password"], **credentials).request.path == "/login"
        assert post("/login", **credentials).request.path == "/merchant/products"
        for product, price in products:
            assert "商品新增成功" in post("/merchant/products", name=product, price=price).text
    return app
