import hashlib
import json
import sqlite3
from collections import OrderedDict
from pathlib import Path

from flask import current_app, g

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATABASE = REPO_ROOT / "instance" / "campus_ordering.db"

BUSINESS_LABELS = {"open": "營業中", "paused": "暫停接單", "closed": "已打烊"}


def business_status(merchant_id):
    return get_db().execute("SELECT business_status FROM merchants WHERE id=?", (merchant_id,)).fetchone()[0]


def set_business_status(merchant_id, status):
    if status not in BUSINESS_LABELS:
        raise DomainError("無效的營業狀態。")
    get_db().execute("UPDATE merchants SET business_status=? WHERE id=?", (status, merchant_id))


PREPARATION_LABELS = {
    "pending": "待接單",
    "preparing": "備餐中",
    "ready": "可取餐",
    "picked_up": "已取餐",
}
NEXT_PREPARATION_STATUS = {
    "pending": "preparing",
    "preparing": "ready",
    "ready": "picked_up",
}


class DomainError(Exception):
    """An expected validation or ownership failure safe to show to users."""


def get_db():
    if "db" not in g:
        database = Path(current_app.config.get("DATABASE", DEFAULT_DATABASE))
        database.parent.mkdir(parents=True, exist_ok=True)
        g.db = sqlite3.connect(database, isolation_level=None)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    """Create missing tables and report whether existing orders were upgraded."""
    db = get_db()
    existing = {row[1] for row in db.execute("PRAGMA table_info(products)")}
    if existing and "merchant_id" not in existing:
        raise RuntimeError("偵測到舊版資料庫；請先執行 flask --app app migrate-db。")
    added_users = not _table_exists(db, "users")
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    db.executescript(schema)
    changed_items = upgrade_order_items(db, schema)
    order_columns = {row[1] for row in db.execute("PRAGMA table_info(orders)")}
    upgrades = {
        "preparation_status": "TEXT NOT NULL DEFAULT 'pending' CHECK (preparation_status IN ('pending', 'preparing', 'ready', 'picked_up'))",
        "order_status": "TEXT NOT NULL DEFAULT 'active' CHECK (order_status IN ('active', 'cancelled'))",
        "refunded_at": "TEXT",
    }
    changed = False
    for column, definition in upgrades.items():
        if column not in order_columns:
            db.execute(f"ALTER TABLE orders ADD COLUMN {column} {definition}")
            changed = True
    if "business_status" not in {row[1] for row in db.execute("PRAGMA table_info(merchants)")}:
        db.execute("ALTER TABLE merchants ADD COLUMN business_status TEXT NOT NULL DEFAULT 'open' CHECK (business_status IN ('open','paused','closed'))")
        changed = True
    if "stock" not in {row[1] for row in db.execute("PRAGMA table_info(products)")}:
        db.execute("ALTER TABLE products ADD COLUMN stock INTEGER CHECK (stock IS NULL OR (typeof(stock)='integer' AND stock>=0))")
        changed = True
    return added_users or changed_items or changed


def upgrade_order_items(db, schema):
    """Keep the purchase snapshot even when a product is removed."""
    if not any(row[1] == "product_id" and row[3] for row in db.execute("PRAGMA table_info(order_items)")):
        return False
    create_items = next(sql for sql in schema.split(";") if "CREATE TABLE IF NOT EXISTS order_items" in sql)
    db.execute("SAVEPOINT upgrade_items")
    try:
        db.execute("ALTER TABLE order_items RENAME TO old_order_items")
        db.execute(create_items)
        db.execute("INSERT INTO order_items SELECT id,order_id,product_id,product_name,quantity,unit_price FROM old_order_items")
        db.execute("DROP TABLE old_order_items")
    except Exception:
        db.execute("ROLLBACK TO upgrade_items")
        raise
    finally:
        db.execute("RELEASE upgrade_items")
    return True


def migrate_legacy_db():
    db = get_db()
    columns = {row[1] for row in db.execute("PRAGMA table_info(products)")}
    if not columns or "merchant_id" in columns:
        return init_db()
    db.execute("PRAGMA foreign_keys = OFF")
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("ALTER TABLE products RENAME TO legacy_products")
        if _table_exists(db, "order_items"):
            db.execute("ALTER TABLE order_items RENAME TO legacy_order_items")
        if _table_exists(db, "orders"):
            db.execute("ALTER TABLE orders RENAME TO legacy_orders")
        for statement in Path(__file__).with_name("schema.sql").read_text(encoding="utf-8").split(";"):
            if statement.strip():
                db.execute(statement)
        merchant_id = db.execute("INSERT INTO merchants(name) VALUES (?)", ("校園食堂",)).lastrowid
        db.execute(
            "INSERT INTO products(id, merchant_id, name, price) SELECT id, ?, name, price FROM legacy_products",
            (merchant_id,),
        )
        if _table_exists(db, "legacy_orders"):
            db.execute(
                "INSERT INTO orders(id, session_token, merchant_id, total_amount, payment_status, created_at) "
                "SELECT id, 'legacy', ?, total_amount, payment_status, created_at FROM legacy_orders",
                (merchant_id,),
            )
        if _table_exists(db, "legacy_order_items"):
            db.execute(
                "INSERT INTO order_items(id, order_id, product_id, product_name, quantity, unit_price) "
                "SELECT oi.id, oi.order_id, oi.product_id, p.name, oi.quantity, oi.unit_price "
                "FROM legacy_order_items oi JOIN legacy_products p ON p.id = oi.product_id"
            )
        for table in ("legacy_order_items", "legacy_orders", "legacy_products"):
            if _table_exists(db, table):
                db.execute(f"DROP TABLE {table}")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA foreign_keys = ON")
    return True


def _table_exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def list_merchants():
    return [dict(row) for row in get_db().execute("SELECT id, name FROM merchants ORDER BY id")]


def list_products():
    rows = get_db().execute(
        "SELECT p.id, p.merchant_id, m.name merchant_name, p.name, p.description, p.price, "
        "p.image_url, m.business_status, p.stock, p.is_available FROM products p JOIN merchants m ON m.id=p.merchant_id "
        "JOIN users u ON u.merchant_id=m.id WHERE p.is_available=1 ORDER BY p.id"
    )
    return [_product_dict(row) for row in rows]


def list_products_by_merchant(merchant_id):
    rows = get_db().execute(
        "SELECT id, name, price, is_available FROM products WHERE merchant_id=? ORDER BY id", (merchant_id,)
    )
    return [{**dict(row), "is_available": bool(row["is_available"])} for row in rows]


def create_product(merchant_id, name, price):
    cursor = get_db().execute(
        "INSERT INTO products(merchant_id, name, price) VALUES (?, ?, ?)", (merchant_id, name, price)
    )
    return cursor.lastrowid


def update_product(merchant_id, product_id, name, price):
    cursor = get_db().execute(
        "UPDATE products SET name=?, price=? WHERE id=? AND merchant_id=?",
        (name, price, product_id, merchant_id),
    )
    if cursor.rowcount != 1:
        raise DomainError("找不到此商家的商品。")


def set_product_availability(merchant_id, product_id, available):
    cursor = get_db().execute(
        "UPDATE products SET is_available=? WHERE id=? AND merchant_id=?",
        (int(available), product_id, merchant_id),
    )
    if cursor.rowcount != 1:
        raise DomainError("找不到此商家的商品。")


def _product_dict(row):
    value = dict(row)
    value["is_available"] = bool(value["is_available"])
    return value


def get_or_create_cart(session_token):
    db = get_db()
    db.execute("INSERT OR IGNORE INTO carts(session_token) VALUES (?)", (session_token,))
    return db.execute("SELECT id FROM carts WHERE session_token=?", (session_token,)).fetchone()["id"]


def add_cart_item(session_token, product_id, quantity):
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        _add_cart_item(db, session_token, product_id, quantity)


def _add_cart_item(db, session_token, product_id, quantity):
    product = db.execute(
        "SELECT p.is_available, p.stock, m.name, m.business_status FROM products p "
        "JOIN merchants m ON m.id=p.merchant_id JOIN users u ON u.merchant_id=p.merchant_id WHERE p.id=?",
        (product_id,),
    ).fetchone()
    if product is None:
        raise DomainError("找不到指定商品。")
    if product["business_status"] != "open":
        raise DomainError(f"{product['name']}目前{BUSINESS_LABELS[product['business_status']]}。")
    if not product["is_available"]:
        raise DomainError("此商品已下架，無法加入購物車。")
    cart_id = get_or_create_cart(session_token)
    if product["stock"] is not None:
        existing = db.execute("SELECT quantity FROM cart_items WHERE cart_id=? AND product_id=?",
                              (cart_id, product_id)).fetchone()
        if quantity + (existing[0] if existing else 0) > product["stock"]:
            raise DomainError("商品庫存不足。")
    db.execute(
        "INSERT INTO cart_items(cart_id, product_id, quantity) VALUES (?, ?, ?) "
        "ON CONFLICT(cart_id, product_id) DO UPDATE SET quantity=quantity+excluded.quantity",
        (cart_id, product_id, quantity),
    )
    db.execute("UPDATE carts SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (cart_id,))


def update_cart_item(session_token, product_id, quantity):
    db = get_db()
    item = db.execute(
        "SELECT p.is_available, p.stock, ci.quantity, m.business_status FROM cart_items ci JOIN carts c ON c.id=ci.cart_id "
        "JOIN products p ON p.id=ci.product_id JOIN merchants m ON m.id=p.merchant_id JOIN users u ON u.merchant_id=p.merchant_id "
        "WHERE c.session_token=? AND ci.product_id=?",
        (session_token, product_id),
    ).fetchone()
    if item is None:
        raise DomainError("購物車中沒有這項商品。")
    if quantity > item["quantity"] and item["business_status"] != "open":
        raise DomainError("店家目前無法接單。")
    if item["stock"] is not None and quantity > item["stock"]:
        raise DomainError("商品庫存不足。")
    if not item["is_available"]:
        raise DomainError("此商品已下架，請從購物車移除。")
    cursor = db.execute(
        "UPDATE cart_items SET quantity=? WHERE product_id=? AND cart_id=(SELECT id FROM carts WHERE session_token=?)",
        (quantity, product_id, session_token),
    )
    if cursor.rowcount == 0:
        raise DomainError("購物車更新失敗。")


def remove_cart_item(session_token, product_id):
    cursor = get_db().execute(
        "DELETE FROM cart_items WHERE product_id=? AND cart_id=(SELECT id FROM carts WHERE session_token=?)",
        (product_id, session_token),
    )
    return cursor.rowcount > 0


def _cart_rows(session_token):
    return get_db().execute(
        "SELECT c.id cart_id, ci.id item_id, p.merchant_id, m.name merchant_name, p.id product_id, "
        "m.business_status, p.stock, p.name, p.price unit_price, ci.quantity, p.is_available, u.id merchant_user_id "
        "FROM carts c JOIN cart_items ci ON ci.cart_id=c.id JOIN products p ON p.id=ci.product_id "
        "JOIN merchants m ON m.id=p.merchant_id LEFT JOIN users u ON u.merchant_id=m.id "
        "WHERE c.session_token=? ORDER BY p.merchant_id, p.id",
        (session_token,),
    ).fetchall()


def _checkout_key(rows):
    # The same snapshot has one key on all devices. AUTOINCREMENT item IDs
    # distinguish a new purchase even when its contents match an earlier one.
    snapshot = json.dumps([[row[k] for k in row.keys() if k not in ("business_status", "stock")] for row in rows])
    return hashlib.sha256(snapshot.encode()).hexdigest()


def get_cart_summary(session_token):
    rows = _cart_rows(session_token)
    groups = OrderedDict()
    total = 0
    for row in rows:
        subtotal = row["unit_price"] * row["quantity"]
        group = groups.setdefault(row["merchant_id"], {
            "merchant_id": row["merchant_id"], "merchant_name": row["merchant_name"],
            "business_status": row["business_status"],
            "merchant_linked": row["merchant_user_id"] is not None, "items": [], "subtotal": 0,
        })
        group["items"].append({"merchant_id": row["merchant_id"], "product_id": row["product_id"], "name": row["name"], "unit_price": row["unit_price"], "quantity": row["quantity"], "subtotal": subtotal})
        group["subtotal"] += subtotal
        total += subtotal
    return list(groups.values()), total, _checkout_key(rows) if rows else None


def create_orders_from_cart(session_token, idempotency_key):
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")
        batch = db.execute("SELECT id FROM checkout_batches WHERE session_token=? AND idempotency_key=?", (session_token, idempotency_key)).fetchone()
        if batch:
            db.commit()
            return batch["id"], True
        rows = _cart_rows(session_token)
        if not rows:
            raise DomainError("購物車是空的，無法建立訂單。")
        blocked = {}
        for row in rows:
            status = row["business_status"] if row["merchant_user_id"] else "paused"
            if status != "open":
                blocked[row["merchant_name"]] = BUSINESS_LABELS[status]
        if blocked:
            names = "、".join(f"{name}（{label}）" for name, label in blocked.items())
            raise DomainError(f"無法接單：{names}。請移除相關商品或稍後再試。")
        if any(not row["is_available"] for row in rows):
            raise DomainError("購物車內有商品已下架，請移除後再結帳。")
        if idempotency_key != _checkout_key(rows):
            raise DomainError("購物車或商品已變更，請重新確認後再送出訂單。")
        for row in rows:
            if row["stock"] is not None:
                if row["quantity"] > row["stock"]:
                    raise DomainError(f"{row['name']}庫存不足。")
                db.execute("UPDATE products SET stock=stock-? WHERE id=?", (row["quantity"], row["product_id"]))
        batch_id = db.execute("INSERT INTO checkout_batches(session_token,idempotency_key) VALUES (?,?)", (session_token,idempotency_key)).lastrowid
        groups = OrderedDict()
        for row in rows:
            groups.setdefault(row["merchant_id"], []).append(row)
        created = []
        for merchant_id, items in groups.items():
            total = sum(item["unit_price"] * item["quantity"] for item in items)
            order_id = db.execute(
                "INSERT INTO orders(session_token,merchant_id,checkout_batch_id,total_amount) VALUES (?,?,?,?)",
                (session_token, merchant_id, batch_id, total),
            ).lastrowid
            created.append((order_id, merchant_id, total))
            db.executemany(
                "INSERT INTO order_items(order_id,product_id,product_name,quantity,unit_price) VALUES (?,?,?,?,?)",
                [(order_id, item["product_id"], item["name"], item["quantity"], item["unit_price"]) for item in items],
            )
        db.execute("DELETE FROM cart_items WHERE cart_id=?", (rows[0]["cart_id"],))
        db.commit()
        for order_id, merchant_id, total in created:
            current_app.logger.info("[訂單 #%s] 已建立｜商家 #%s｜NT$%s", order_id, merchant_id, total)
        return batch_id, False
    except Exception:
        db.rollback()
        raise


def get_orders_by_batch(session_token, batch_id):
    return _load_orders("o.session_token=? AND o.checkout_batch_id=?", (session_token, batch_id))


def get_recent_orders(session_token):
    row = get_db().execute("SELECT id FROM checkout_batches WHERE session_token=? ORDER BY id DESC LIMIT 1", (session_token,)).fetchone()
    return get_orders_by_batch(session_token, row["id"]) if row else []


def list_orders_by_student(session_token):
    return _load_orders("o.session_token=?", (session_token,))


def list_orders_by_merchant(merchant_id):
    return _load_orders("o.merchant_id=?", (merchant_id,))


def order_updates(user):
    """Only active orders are needed to detect new, changed or collected meals."""
    if user["role"] == "merchant":
        scope, owner = "o.merchant_id", user["merchant_id"]
    else:
        scope, owner = "o.session_token", user["owner_token"]
    rows = get_db().execute(
        "SELECT o.id, m.name, o.payment_status, o.preparation_status, "
        "EXISTS (SELECT 1 FROM users WHERE merchant_id=o.merchant_id) AS merchant_linked "
        "FROM orders o JOIN merchants m ON m.id=o.merchant_id "
        f"WHERE {scope}=? AND o.preparation_status!='picked_up' AND o.order_status='active' "
        "AND o.refunded_at IS NULL ORDER BY o.id DESC",
        (owner,),
    )
    return [dict(row) for row in rows]


def list_orders():
    return _load_orders("1=1", ())


def _load_orders(where, params):
    db = get_db()
    rows = list(db.execute(
        "SELECT o.id order_id,o.merchant_id,m.name merchant_name,o.created_at,o.total_amount total,"
        "o.payment_status,o.preparation_status,o.order_status,o.refunded_at,u.id IS NOT NULL AS merchant_linked "
        "FROM orders o JOIN merchants m ON m.id=o.merchant_id LEFT JOIN users u ON u.merchant_id=m.id "
        "WHERE " + where + " ORDER BY o.id DESC", params
    ))
    result = []
    for row in rows:
        order = dict(row)
        order["preparation_label"] = PREPARATION_LABELS[row["preparation_status"]]
        order["next_preparation_status"] = NEXT_PREPARATION_STATUS.get(row["preparation_status"])
        order["items"] = [{**dict(item), "subtotal": item["unit_price"] * item["quantity"]} for item in db.execute(
            "SELECT product_id,product_name name,unit_price,quantity FROM order_items WHERE order_id=? ORDER BY id", (row["order_id"],)
        )]
        result.append(order)
    return result


def advance_preparation(merchant_id, order_id, target_status):
    db = get_db()
    order = db.execute(
        "SELECT payment_status, preparation_status, order_status, refunded_at FROM orders WHERE id=? AND merchant_id=?", (order_id, merchant_id)
    ).fetchone()
    if order is None:
        raise DomainError("找不到指定訂單。")
    if order["order_status"] == "cancelled" or order["refunded_at"] is not None:
        raise DomainError("訂單已取消或退款，無法更新備餐狀態。")
    if order["payment_status"] != "paid":
        raise DomainError("訂單尚未完成付款，無法更新備餐狀態。")
    current = order["preparation_status"]
    if not target_status or NEXT_PREPARATION_STATUS.get(current) != target_status:
        raise DomainError("備餐狀態已變更或操作無效，請確認最新進度。")

    # Another submission may have advanced this order since the SELECT.
    cursor = db.execute(
        "UPDATE orders SET preparation_status=? WHERE id=? AND payment_status='paid' AND preparation_status=? AND merchant_id=? "
        "AND order_status='active' AND refunded_at IS NULL",
        (target_status, order_id, current, merchant_id),
    )
    if cursor.rowcount != 1:
        raise DomainError("訂單狀態已變更，請確認最新進度。")
    current_app.logger.info("[訂單 #%s] %s｜商家 #%s", order_id, PREPARATION_LABELS[target_status], merchant_id)


def pay_order(session_token, order_id):
    db = get_db()
    row = db.execute(
        "SELECT o.payment_status, o.order_status, o.refunded_at, u.id merchant_user_id FROM orders o LEFT JOIN users u ON u.merchant_id=o.merchant_id "
        "WHERE o.id=? AND o.session_token=?", (order_id, session_token)
    ).fetchone()
    if row is None:
        raise DomainError("找不到可付款的訂單。")
    if row["order_status"] == "cancelled" or row["refunded_at"] is not None:
        raise DomainError("訂單已取消或退款，無法付款。")
    if row["payment_status"] == "paid":
        return False
    if row["merchant_user_id"] is None:
        raise DomainError("店家暫停接單，暫時無法付款。")
    cursor = db.execute("UPDATE orders SET payment_status='paid' WHERE id=? AND session_token=? AND payment_status='unpaid' "
                        "AND order_status='active' AND refunded_at IS NULL", (order_id, session_token))
    if not cursor.rowcount:
        return False
    current_app.logger.info("[訂單 #%s] 模擬付款成功", order_id)
    return True
