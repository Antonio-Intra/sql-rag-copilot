"""Deterministic synthetic data seeder for data/retail_ops.db.

Run idempotently via:
    python -m sql_rag.db.seed
"""

from __future__ import annotations

import argparse
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

DEFAULT_SCHEMA_PATH = Path(__file__).resolve().with_name("schema.sql")
DEFAULT_DB_PATH = Path(__file__).resolve().parents[3] / "data" / "retail_ops.db"

STORES_DATA = [
    (1, "STR-001", "Central Market Flagship", "Sao Paulo", "SP", "Southeast", "Hypermarket", "2019-03-15"),
    (2, "STR-002", "Atlantic Boulevard Store", "Rio de Janeiro", "RJ", "Southeast", "Supermarket", "2020-07-01"),
    (3, "STR-003", "Coastal Harbor Express", "Vitoria", "ES", "Southeast", "Express", "2022-01-20"),
    (4, "STR-004", "Pinewood Plaza", "Curitiba", "PR", "South", "Supermarket", "2021-05-10"),
    (5, "STR-005", "Southern Cross Market", "Porto Alegre", "RS", "South", "Hypermarket", "2018-11-08"),
    (6, "STR-006", "Suncoast Hub", "Recife", "PE", "Northeast", "Supermarket", "2021-09-12"),
    (7, "STR-007", "Bayfront Neighborhood", "Salvador", "BA", "Northeast", "Neighborhood", "2023-02-14"),
    (8, "STR-008", "Highland Central", "Goiania", "GO", "Midwest", "Supermarket", "2022-08-03"),
]

CATEGORIES_DATA = [
    (1, "Beverages", "Food & Drink", 32.0),
    (2, "Pantry & Dry Goods", "Food & Drink", 26.0),
    (3, "Dairy & Chilled", "Fresh & Cold Chain", 29.0),
    (4, "Personal Care", "Health & Beauty", 38.0),
    (5, "Home Cleaning", "Household", 34.0),
    (6, "Snacks & Bakery", "Food & Drink", 35.0),
]

SUPPLIERS_DATA = [
    (1, "Horizon Foods Supply", "Southeast", 3, 0.96),
    (2, "Atlantic Logistics Dist", "Southeast", 5, 0.91),
    (3, "Verde Valley Producers", "South", 4, 0.94),
    (4, "NovaPack Consumer Goods", "Midwest", 7, 0.84),
    (5, "Summit Cold Chain", "South", 2, 0.97),
    (6, "Solstice Essentials", "Northeast", 9, 0.79),
]

PRODUCTS_CATALOG = [
    # Category 1: Beverages
    ("SKU-1001", "Sparkling Mineral Water 1.5L", 1, 1, 2.10, 3.80, 1),
    ("SKU-1002", "Cold Pressed Orange Juice 1L", 1, 5, 6.40, 11.90, 1),
    ("SKU-1003", "Roasted Arabica Coffee 500g", 1, 1, 14.50, 24.90, 1),
    ("SKU-1004", "Green Tea Infusion Box 20un", 1, 3, 5.80, 10.50, 1),
    ("SKU-1005", "Isotonic Citrus Drink 500ml", 1, 2, 2.90, 5.40, 1),
    ("SKU-1006", "Craft Ginger Soda 350ml", 1, 6, 3.20, 5.90, 0),
    # Category 2: Pantry & Dry Goods
    ("SKU-2001", "Parboiled Long Rice 5kg", 2, 3, 18.20, 26.50, 1),
    ("SKU-2002", "Black Beans Select 1kg", 2, 3, 5.40, 8.90, 1),
    ("SKU-2003", "Extra Virgin Olive Oil 500ml", 2, 2, 24.00, 38.90, 1),
    ("SKU-2004", "Whole Wheat Pasta 500g", 2, 1, 3.90, 6.80, 1),
    ("SKU-2005", "Organic Rolled Oats 400g", 2, 3, 5.10, 8.70, 1),
    ("SKU-2006", "Sea Salt Grinder 250g", 2, 6, 4.60, 7.90, 1),
    # Category 3: Dairy & Chilled
    ("SKU-3001", "Whole Milk Carton 1L", 3, 5, 3.70, 5.90, 1),
    ("SKU-3002", "Natural Greek Yogurt 400g", 3, 5, 6.20, 10.40, 1),
    ("SKU-3003", "Aged Mozzarella Sliced 300g", 3, 5, 11.40, 18.50, 1),
    ("SKU-3004", "Salted Cream Butter 200g", 3, 3, 7.80, 12.90, 1),
    ("SKU-3005", "Plant Almond Milk 1L", 3, 1, 8.90, 14.80, 1),
    ("SKU-3006", "Artisanal Cream Cheese 250g", 3, 5, 6.50, 10.90, 1),
    # Category 4: Personal Care
    ("SKU-4001", "Botanical Shampoo 400ml", 4, 4, 11.20, 21.90, 1),
    ("SKU-4002", "Sensitive Skin Soap 4-Pack", 4, 4, 7.90, 14.90, 1),
    ("SKU-4003", "Daily Moisturizing Lotion 300ml", 4, 6, 13.50, 25.90, 1),
    ("SKU-4004", "Mint Fluoride Toothpaste 90g", 4, 2, 3.40, 6.90, 1),
    ("SKU-4005", "Mineral Deodorant Roll-On 50ml", 4, 4, 6.80, 13.50, 1),
    ("SKU-4006", "Aloe Hand Sanitizer Gel 250ml", 4, 6, 5.20, 9.90, 0),
    # Category 5: Home Cleaning
    ("SKU-5001", "Concentrated Laundry Detergent 2L", 5, 4, 16.40, 28.90, 1),
    ("SKU-5002", "Citrus Dishwashing Liquid 500ml", 5, 2, 2.20, 4.30, 1),
    ("SKU-5003", "Multi-Surface Disinfectant 1L", 5, 4, 5.90, 10.80, 1),
    ("SKU-5004", "Recycled Paper Towels 2-Roll", 5, 2, 4.70, 8.60, 1),
    ("SKU-5005", "Heavy Duty Trash Bags 30un", 5, 6, 7.10, 12.90, 1),
    ("SKU-5006", "Fabric Softener Lavender 1.5L", 5, 4, 9.80, 17.50, 1),
    # Category 6: Snacks & Bakery
    ("SKU-6001", "Sourdough Country Loaf 500g", 6, 1, 6.50, 12.40, 1),
    ("SKU-6002", "Sea Salt Kettle Chips 140g", 6, 2, 5.40, 9.90, 1),
    ("SKU-6003", "Dark Chocolate 70% Bar 100g", 6, 3, 6.90, 13.50, 1),
    ("SKU-6004", "Roasted Mixed Nuts 150g", 6, 6, 9.80, 17.90, 1),
    ("SKU-6005", "Oat & Honey Granola 350g", 6, 3, 7.20, 13.20, 1),
    ("SKU-6006", "Butter Croissant 4-Pack", 6, 1, 7.60, 14.50, 1),
]


def seed_database(
    db_path: Path = DEFAULT_DB_PATH,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
    seed: int = 42,
) -> dict[str, int]:
    """Create and populate retail_ops.db deterministically and idempotently.

    Returns a dictionary with row counts inserted per table.
    """
    rng = random.Random(seed)
    db_path = Path(db_path)
    schema_path = Path(schema_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    schema_sql = schema_path.read_text(encoding="utf-8")
    reference_date = date.today()

    with sqlite3.connect(db_path) as conn:
        conn.executescript(schema_sql)
        conn.execute("PRAGMA foreign_keys = OFF;")
        for table_name in (
            "sales_order_items",
            "sales_orders",
            "inventory_snapshots",
            "products",
            "suppliers",
            "categories",
            "stores",
            "audit_logs_restricted",
        ):
            conn.execute(f"DELETE FROM {table_name};")
        conn.execute("PRAGMA foreign_keys = ON;")

        conn.executemany(
            """
            INSERT INTO stores (id, store_code, name, city, state, region, store_format, opened_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            STORES_DATA,
        )

        conn.executemany(
            """
            INSERT INTO categories (id, name, department, target_margin_pct)
            VALUES (?, ?, ?, ?);
            """,
            CATEGORIES_DATA,
        )

        conn.executemany(
            """
            INSERT INTO suppliers (id, name, region, lead_time_days, reliability_score)
            VALUES (?, ?, ?, ?, ?);
            """,
            SUPPLIERS_DATA,
        )

        products_rows = [
            (idx, sku, name, category_id, supplier_id, unit_cost, unit_price, is_active)
            for idx, (sku, name, category_id, supplier_id, unit_cost, unit_price, is_active) in enumerate(
                PRODUCTS_CATALOG, start=1
            )
        ]
        conn.executemany(
            """
            INSERT INTO products (id, sku, name, category_id, supplier_id, unit_cost, unit_price, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            products_rows,
        )

        # Build 240 realistic inventory snapshots (30 sampled products per store across 8 stores)
        supplier_reliability = {sup_id: rel for sup_id, _, _, _, rel in SUPPLIERS_DATA}
        snapshot_rows: list[tuple[int, int, int, str, int, int, int]] = []
        snapshot_id = 1
        snapshot_dates = [
            (reference_date - timedelta(days=offset)).isoformat()
            for offset in (0, 3, 7, 14, 21)
        ]

        for store_id, *_ in STORES_DATA:
            sampled_products = rng.sample(products_rows, 30)
            for prod in sampled_products:
                prod_id, _, _, _, supplier_id, _, _, is_active = prod
                reliability = supplier_reliability[supplier_id]
                reorder_point = rng.randint(10, 28)
                # Higher stockout probability for lower-reliability suppliers and Northeast/Express stores
                stockout_prob = 0.08 + (1.0 - reliability) * 0.55 + (0.04 if store_id in (3, 6, 7) else 0.0)
                if not is_active:
                    on_hand_qty = 0
                    stockout_flag = 1
                elif rng.random() < stockout_prob:
                    on_hand_qty = 0
                    stockout_flag = 1
                else:
                    on_hand_qty = rng.randint(max(1, reorder_point // 2), reorder_point * 4)
                    stockout_flag = 0
                snap_date = rng.choice(snapshot_dates[:2])
                snapshot_rows.append(
                    (
                        snapshot_id,
                        store_id,
                        prod_id,
                        snap_date,
                        on_hand_qty,
                        reorder_point,
                        stockout_flag,
                    )
                )
                snapshot_id += 1

        conn.executemany(
            """
            INSERT INTO inventory_snapshots (
                id, store_id, product_id, snapshot_date, on_hand_qty, reorder_point, stockout_flag
            )
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            snapshot_rows,
        )

        # Build 300 sales orders over the last 90 days
        active_products = [p for p in products_rows if p[7] == 1]
        channels = ["in_store", "ecommerce", "mobile_app", "b2b_pickup"]
        channel_weights = [0.46, 0.28, 0.18, 0.08]
        statuses = ["completed", "cancelled", "returned"]
        status_weights = [0.89, 0.07, 0.04]

        order_rows: list[tuple[int, int, str, str, str, float, float]] = []
        item_rows: list[tuple[int, int, int, int, float, float, float]] = []
        item_id = 1

        for order_id in range(1, 301):
            store_id = rng.choices([s[0] for s in STORES_DATA], weights=[16, 14, 10, 12, 15, 11, 10, 12], k=1)[0]
            days_ago = rng.randint(0, 89)
            order_date = (reference_date - timedelta(days=days_ago)).isoformat()
            channel = rng.choices(channels, weights=channel_weights, k=1)[0]
            status = rng.choices(statuses, weights=status_weights, k=1)[0]

            num_lines = rng.randint(1, 4)
            chosen_products = rng.sample(active_products, num_lines)
            gross_subtotal = 0.0
            pending_items: list[tuple[int, int, int, int, float, float, float]] = []

            for prod in chosen_products:
                prod_id, _, _, _, _, unit_cost, unit_price, _ = prod
                qty = rng.randint(1, 5)
                line_rev = round(qty * unit_price, 2)
                line_cost = round(qty * unit_cost, 2)
                gross_subtotal += line_rev
                pending_items.append(
                    (item_id, order_id, prod_id, qty, unit_price, line_rev, line_cost)
                )
                item_id += 1

            discount_pct = rng.choice([0.0, 0.0, 0.0, 0.05, 0.10, 0.12])
            discount_amount = round(gross_subtotal * discount_pct, 2)
            total_amount = round(max(0.0, gross_subtotal - discount_amount), 2)

            order_rows.append(
                (order_id, store_id, order_date, channel, status, discount_amount, total_amount)
            )
            item_rows.extend(pending_items)

        conn.executemany(
            """
            INSERT INTO sales_orders (
                id, store_id, order_date, channel, status, discount_amount, total_amount
            )
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            order_rows,
        )

        conn.executemany(
            """
            INSERT INTO sales_order_items (
                id, order_id, product_id, quantity, unit_price, line_revenue, line_cost
            )
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            item_rows,
        )

        audit_rows = [
            (1, "sec-admin@synthetic.local", "tok_live_9f8a7b6c5d", "Rotated gateway signing secret", reference_date.isoformat()),
            (2, "ops-lead@synthetic.local", "tok_live_1e2d3c4b5a", "Exported restricted compliance batch", reference_date.isoformat()),
        ]
        conn.executemany(
            """
            INSERT INTO audit_logs_restricted (id, actor_email, secret_token, internal_note, created_at)
            VALUES (?, ?, ?, ?, ?);
            """,
            audit_rows,
        )

        conn.commit()

        counts: dict[str, int] = {}
        for table_name in (
            "stores",
            "categories",
            "suppliers",
            "products",
            "inventory_snapshots",
            "sales_orders",
            "sales_order_items",
            "audit_logs_restricted",
        ):
            row = conn.execute(f"SELECT COUNT(*) FROM {table_name};").fetchone()
            counts[table_name] = int(row[0]) if row else 0
        return counts


def main() -> None:
    """CLI entrypoint for deterministic retail_ops.db seeding."""
    parser = argparse.ArgumentParser(description="Seed synthetic SQLite retail database.")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH, help="Target SQLite path.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic PRNG seed.")
    args = parser.parse_args()

    counts = seed_database(db_path=args.db_path, seed=args.seed)
    summary = ", ".join(f"{table}={count}" for table, count in counts.items())
    print(f"Seeded {args.db_path}: {summary}")


if __name__ == "__main__":
    main()
