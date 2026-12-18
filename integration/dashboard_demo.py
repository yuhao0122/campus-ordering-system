"""Run the merchant dashboard with disposable sample data for browser acceptance."""

from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from pathlib import Path

from backend.app import create_app
from backend.auth import create_account
from backend.models import get_db, init_db


def main():
    with TemporaryDirectory(prefix="campus-dashboard-") as directory:
        app = create_app({"DATABASE": str(Path(directory) / "demo.db")})
        with app.app_context():
            init_db()
            create_account("demo-shop", "dashboard-demo-123", "merchant", "儀表板測試店")
            create_account("other-shop", "dashboard-demo-123", "merchant", "其他測試店")
            create_account("", "dashboard-demo-123", "student", "", "S123")
            db = get_db()
            db.executemany("INSERT INTO products(id,merchant_id,name,price) VALUES (?,?,?,?)", [
                (1, 1, "雞腿便當", 85), (2, 1, "排骨便當", 90), (3, 2, "紅茶", 25)
            ])
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            for i in range(12):
                merchant = 2 if i == 11 else 1
                product = 3 if merchant == 2 else 1 + i % 2
                name, price = {1: ("雞腿便當", 85), 2: ("排骨便當", 90), 3: ("紅茶", 25)}[product]
                quantity = 1 + i % 3
                created = (now - timedelta(days=i // 2, minutes=i)).strftime("%Y-%m-%d %H:%M:%S")
                order = db.execute(
                    "INSERT INTO orders(session_token,merchant_id,total_amount,payment_status,preparation_status,created_at) "
                    "VALUES ('demo',?,?,'paid',?,?)",
                    (merchant, price * quantity, ("pending", "preparing", "ready", "picked_up")[i % 4], created)
                ).lastrowid
                db.execute("INSERT INTO order_items(order_id,product_id,product_name,quantity,unit_price) "
                           "VALUES (?,?,?,?,?)", (order, product, name, quantity, price))
            db.execute("UPDATE orders SET order_status='cancelled' WHERE id=4")
            db.execute("UPDATE orders SET refunded_at=? WHERE id=5", (now.strftime("%Y-%m-%d %H:%M:%S"),))
        app.run(host="127.0.0.1", port=5055, use_reloader=False)


if __name__ == "__main__":
    main()
