CREATE TABLE IF NOT EXISTS merchants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_status TEXT NOT NULL DEFAULT 'open' CHECK (business_status IN ('open','paused','closed')),
    prep_minutes INTEGER NOT NULL DEFAULT 15 CHECK (prep_minutes BETWEEN 0 AND 1440),
    name TEXT NOT NULL UNIQUE CHECK (length(trim(name)) > 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stock INTEGER CHECK (stock IS NULL OR (typeof(stock)='integer' AND stock >= 0)),
    merchant_id INTEGER NOT NULL,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    description TEXT,
    price INTEGER NOT NULL CHECK (typeof(price) = 'integer' AND price > 0),
    image_url TEXT,
    is_available INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1)),
    FOREIGN KEY (merchant_id) REFERENCES merchants(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS carts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS cart_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cart_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL CHECK (typeof(quantity) = 'integer' AND quantity > 0),
    UNIQUE (cart_id, product_id),
    FOREIGN KEY (cart_id) REFERENCES carts(id) ON DELETE CASCADE,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS checkout_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_token TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (session_token, idempotency_key)
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    accepted_at TEXT,
    prep_minutes INTEGER CHECK (prep_minutes BETWEEN 0 AND 1440),
    expires_at TEXT,
    closed_reason TEXT CHECK (closed_reason IN ('cancelled','expired')),
    session_token TEXT NOT NULL,
    merchant_id INTEGER NOT NULL,
    checkout_batch_id INTEGER,
    total_amount INTEGER NOT NULL CHECK (typeof(total_amount) = 'integer' AND total_amount > 0),
    payment_status TEXT NOT NULL DEFAULT 'unpaid' CHECK (payment_status IN ('unpaid', 'paid', 'failed')),
    preparation_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (preparation_status IN ('pending', 'preparing', 'ready', 'picked_up')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (merchant_id) REFERENCES merchants(id) ON DELETE RESTRICT,
    FOREIGN KEY (checkout_batch_id) REFERENCES checkout_batches(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reserved INTEGER NOT NULL DEFAULT 0 CHECK (reserved IN (0,1)),
    order_id INTEGER NOT NULL,
    product_id INTEGER,
    product_name TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (typeof(quantity) = 'integer' AND quantity > 0),
    unit_price INTEGER NOT NULL CHECK (typeof(unit_price) = 'integer' AND unit_price > 0),
    FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('student','merchant')),
    display_name TEXT NOT NULL,
    student_number TEXT UNIQUE COLLATE NOCASE,
    merchant_id INTEGER UNIQUE REFERENCES merchants(id),
    owner_token TEXT UNIQUE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((role='student' AND student_number IS NOT NULL AND owner_token IS NOT NULL AND merchant_id IS NULL)
        OR (role='merchant' AND student_number IS NULL AND owner_token IS NULL AND merchant_id IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS order_fulfillment (
    order_id INTEGER PRIMARY KEY REFERENCES orders(id) ON DELETE CASCADE,
    merchant_id INTEGER NOT NULL REFERENCES merchants(id),
    pickup_code TEXT CHECK(length(pickup_code)=6),
    failures INTEGER NOT NULL DEFAULT 0,
    retry_at INTEGER NOT NULL DEFAULT 0,
    picked_up_at TEXT,
    cancelled_at TEXT,
    cancelled_by TEXT CHECK(cancelled_by IN ('student','merchant')),
    refunded_at TEXT,
    UNIQUE(merchant_id, pickup_code)
);
