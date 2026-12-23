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
            token = db.execute("SELECT owner_token FROM users WHERE role='student'").fetchone()[0]
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            for i in range(12):
                merchant = 2 if i == 11 else 1
                product = 3 if merchant == 2 else 1 + i % 2
                name, price = {1: ("雞腿便當", 85), 2: ("排骨便當", 90), 3: ("紅茶", 25)}[product]
                quantity = 1 + i % 3
                created = (now - timedelta(days=i // 2, minutes=i)).strftime("%Y-%m-%d %H:%M:%S")
                order = db.execute(
                    "INSERT INTO orders(session_token,merchant_id,total_amount,payment_status,preparation_status,created_at) "
                    "VALUES (?,?,?,'paid',?,?)",
                    (token, merchant, price * quantity, ("pending", "preparing", "ready", "picked_up")[i % 4], created)
                ).lastrowid
                db.execute("INSERT INTO order_items(order_id,product_id,product_name,quantity,unit_price) "
                           "VALUES (?,?,?,?,?)", (order, product, name, quantity, price))
            db.execute("UPDATE orders SET closed_reason='cancelled', preparation_status='pending' WHERE id IN (4,5)")
            db.execute("INSERT INTO order_fulfillment(order_id,merchant_id,refunded_at) VALUES (5,1,CURRENT_TIMESTAMP)")
            init_db()  # Issue codes for open paid sample orders.
        app.run(host="127.0.0.1", port=5055, use_reloader=False)


if __name__ == "__main__":
    main()
