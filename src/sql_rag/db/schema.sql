-- Synthetic Retail & Supply Chain Operations Schema (SQLite)
-- Designed for read-only analytical queries and AST guardrail verification.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS stores (
    id INTEGER PRIMARY KEY,
    store_code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    city TEXT NOT NULL,
    state TEXT NOT NULL,
    region TEXT NOT NULL,
    store_format TEXT NOT NULL,
    opened_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    department TEXT NOT NULL,
    target_margin_pct REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    region TEXT NOT NULL,
    lead_time_days INTEGER NOT NULL,
    reliability_score REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    sku TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category_id INTEGER NOT NULL,
    supplier_id INTEGER NOT NULL,
    unit_cost REAL NOT NULL,
    unit_price REAL NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (category_id) REFERENCES categories(id),
    FOREIGN KEY (supplier_id) REFERENCES suppliers(id)
);

CREATE TABLE IF NOT EXISTS inventory_snapshots (
    id INTEGER PRIMARY KEY,
    store_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    snapshot_date TEXT NOT NULL,
    on_hand_qty INTEGER NOT NULL,
    reorder_point INTEGER NOT NULL,
    stockout_flag INTEGER NOT NULL,
    FOREIGN KEY (store_id) REFERENCES stores(id),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

CREATE TABLE IF NOT EXISTS sales_orders (
    id INTEGER PRIMARY KEY,
    store_id INTEGER NOT NULL,
    order_date TEXT NOT NULL,
    channel TEXT NOT NULL,
    status TEXT NOT NULL,
    discount_amount REAL NOT NULL,
    total_amount REAL NOT NULL,
    FOREIGN KEY (store_id) REFERENCES stores(id)
);

CREATE TABLE IF NOT EXISTS sales_order_items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price REAL NOT NULL,
    line_revenue REAL NOT NULL,
    line_cost REAL NOT NULL,
    FOREIGN KEY (order_id) REFERENCES sales_orders(id),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

-- Intentionally restricted table used to validate AST security blocklists.
CREATE TABLE IF NOT EXISTS audit_logs_restricted (
    id INTEGER PRIMARY KEY,
    actor_email TEXT NOT NULL,
    secret_token TEXT NOT NULL,
    internal_note TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_products_category ON products(category_id);
CREATE INDEX IF NOT EXISTS idx_products_supplier ON products(supplier_id);
CREATE INDEX IF NOT EXISTS idx_inventory_store_date ON inventory_snapshots(store_id, snapshot_date);
CREATE INDEX IF NOT EXISTS idx_inventory_product ON inventory_snapshots(product_id);
CREATE INDEX IF NOT EXISTS idx_orders_store_date ON sales_orders(store_id, order_date);
CREATE INDEX IF NOT EXISTS idx_order_items_order ON sales_order_items(order_id);
CREATE INDEX IF NOT EXISTS idx_order_items_product ON sales_order_items(product_id);
