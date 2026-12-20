"""Create the synthetic e-commerce demo database (nexus_demo) and a SELECT-only role.

Deterministic (seeded RNG) so evaluation questions have stable expected answers.
All people, companies and figures are fictional. Patterns deliberately present in the
data, so analysis has something real to find:
  - Seasonality: Q4 peaks (festive season), slower Q1.
  - Year-over-year growth of ~18% from 2025 to 2026.
  - A Q3 2026 revenue dip concentrated in Electronics: the main electronics supplier
    (Voltline Components) had stock-outs in Jul-Sep 2026, and return rates for one product
    line rose. Other categories kept growing.
  - Marketing: the "Monsoon Mega Sale" campaign (Jul 2026) under-performed.

Run:  python -m app.demo.seed_demo_db            (idempotent: drops and recreates tables)
"""

from __future__ import annotations

import datetime as dt
import io
import random
import sys

import psycopg
from psycopg import sql

from app.config import get_settings

SEED = 42
START = dt.date(2025, 1, 1)
END = dt.date(2026, 11, 30)

CATEGORIES = [
    (1, "Electronics", "Phones, audio, accessories and smart devices"),
    (2, "Home & Kitchen", "Cookware, appliances and home essentials"),
    (3, "Fashion", "Apparel, footwear and accessories"),
    (4, "Beauty & Personal Care", "Skincare, haircare and grooming"),
    (5, "Sports & Outdoors", "Fitness equipment and outdoor gear"),
    (6, "Books & Stationery", "Books, notebooks and office supplies"),
]

SUPPLIERS = [
    (1, "Voltline Components", "Bengaluru", "India", 1, 14),
    (2, "Kitchenary Wholesale", "Pune", "India", 2, 10),
    (3, "Threadcraft Apparel", "Tiruppur", "India", 3, 21),
    (4, "Glowleaf Naturals", "Mumbai", "India", 4, 12),
    (5, "Peakform Sports", "Ludhiana", "India", 5, 18),
    (6, "Inkwell Publishers", "New Delhi", "India", 6, 7),
    (7, "Northstar Electronics Trading", "Chennai", "India", 1, 25),
]

PRODUCT_NAMES = {
    1: ["Aurora Wireless Earbuds", "Pulse Smartwatch", "Nimbus Bluetooth Speaker", "Volt 20W Charger",
        "Orbit Power Bank 10000mAh", "Echo Noise-Cancelling Headphones", "Flux USB-C Cable 2m", "Lumen Smart Bulb",
        "Vista 4K Action Camera", "Strata Phone Case"],
    2: ["Ember Non-stick Pan", "Brewmaster Coffee Maker", "Crisp Air Fryer 4L", "Steelline Knife Set",
        "Aroma Pressure Cooker 5L", "Pure Water Bottle 1L", "Nook Storage Jars (Set of 6)", "Breeze Table Fan"],
    3: ["Classic Cotton Tee", "Denim Straight Jeans", "Trail Runner Sneakers", "Monsoon Rain Jacket",
        "Kurta Linen Blend", "Leather Belt", "Silk Scarf", "Everyday Backpack"],
    4: ["Glow Vitamin C Serum", "Aloe Soothing Gel", "Herbal Shampoo 400ml", "Matte Lipstick",
        "Beard Grooming Kit", "Sunscreen SPF 50", "Rose Face Mist"],
    5: ["Flex Yoga Mat", "Iron Grip Dumbbells 5kg", "Summit Trekking Poles", "Sprint Skipping Rope",
        "Cyclone Cricket Bat", "Ridge Camping Tent 2P", "Hydro Sports Bottle"],
    6: ["Fieldnotes Hardcover Notebook", "Gel Pen Pack (10)", "Startup Playbook (Book)", "Desk Planner 2026",
        "Mystery of the Hills (Novel)", "Watercolour Set", "Data Analytics Basics (Book)"],
}

PRICE_RANGE = {1: (499, 8999), 2: (299, 6999), 3: (399, 3999), 4: (199, 1499), 5: (249, 7999), 6: (99, 899)}
REGIONS = {
    "North": ["Delhi", "Jaipur", "Lucknow", "Chandigarh"],
    "South": ["Bengaluru", "Chennai", "Hyderabad", "Kochi"],
    "East": ["Kolkata", "Bhubaneswar", "Guwahati", "Patna"],
    "West": ["Mumbai", "Pune", "Ahmedabad", "Goa"],
}
FIRST = ["Aarav", "Diya", "Kabir", "Ananya", "Vihaan", "Isha", "Arjun", "Meera", "Rohan", "Sara", "Aditya", "Kavya",
         "Ishaan", "Riya", "Dev", "Nisha", "Karan", "Pooja", "Yash", "Tara", "Neel", "Zoya", "Rahul", "Leela"]
LAST = ["Sharma", "Iyer", "Patel", "Reddy", "Das", "Khan", "Mehta", "Nair", "Singh", "Gupta", "Bose", "Pillai",
        "Joshi", "Rao", "Kapoor", "Menon", "Verma", "Chopra"]

CAMPAIGNS = [
    (1, "New Year Kickoff", "email", dt.date(2025, 1, 1), dt.date(2025, 1, 15), 120000),
    (2, "Summer Essentials", "social", dt.date(2025, 4, 10), dt.date(2025, 5, 10), 350000),
    (3, "Monsoon Deals 2025", "search", dt.date(2025, 7, 1), dt.date(2025, 7, 31), 400000),
    (4, "Festive Bonanza 2025", "social", dt.date(2025, 10, 1), dt.date(2025, 11, 15), 1200000),
    (5, "Year End Clearance", "email", dt.date(2025, 12, 15), dt.date(2025, 12, 31), 200000),
    (6, "Spring Refresh", "influencer", dt.date(2026, 3, 1), dt.date(2026, 3, 31), 300000),
    (7, "Fitness Month", "social", dt.date(2026, 5, 1), dt.date(2026, 5, 31), 250000),
    (8, "Monsoon Mega Sale", "search", dt.date(2026, 7, 1), dt.date(2026, 7, 31), 900000),
    (9, "Festive Bonanza 2026", "social", dt.date(2026, 10, 1), dt.date(2026, 11, 15), 1500000),
]

DDL = """
DROP TABLE IF EXISTS returns, payments, order_items, orders, inventory, products, customers,
    marketing_campaigns, suppliers, categories CASCADE;

CREATE TABLE categories (
    category_id   integer PRIMARY KEY,
    name          text NOT NULL UNIQUE,
    description   text
);
COMMENT ON TABLE categories IS 'Product categories';

CREATE TABLE suppliers (
    supplier_id     integer PRIMARY KEY,
    name            text NOT NULL,
    city            text,
    country         text,
    primary_category_id integer REFERENCES categories(category_id),
    lead_time_days  integer NOT NULL
);
COMMENT ON TABLE suppliers IS 'Companies that supply products';

CREATE TABLE products (
    product_id    integer PRIMARY KEY,
    sku           text NOT NULL UNIQUE,
    name          text NOT NULL,
    category_id   integer NOT NULL REFERENCES categories(category_id),
    supplier_id   integer NOT NULL REFERENCES suppliers(supplier_id),
    unit_price    numeric(10,2) NOT NULL,
    unit_cost     numeric(10,2) NOT NULL,
    launched_on   date NOT NULL,
    is_active     boolean NOT NULL DEFAULT true
);
COMMENT ON TABLE products IS 'Product catalog. unit_price is the list selling price, unit_cost the purchase cost (INR)';
COMMENT ON COLUMN products.unit_cost IS 'Purchase cost per unit in INR, used for profit calculations';

CREATE TABLE customers (
    customer_id   integer PRIMARY KEY,
    full_name     text NOT NULL,
    email         text NOT NULL UNIQUE,
    city          text NOT NULL,
    region        text NOT NULL,
    segment       text NOT NULL,
    signup_date   date NOT NULL
);
COMMENT ON TABLE customers IS 'Registered customers (synthetic)';
COMMENT ON COLUMN customers.segment IS 'consumer | small_business | premium';

CREATE TABLE marketing_campaigns (
    campaign_id   integer PRIMARY KEY,
    name          text NOT NULL,
    channel       text NOT NULL,
    start_date    date NOT NULL,
    end_date      date NOT NULL,
    spend         numeric(12,2) NOT NULL
);
COMMENT ON TABLE marketing_campaigns IS 'Marketing campaigns and their spend in INR';

CREATE TABLE orders (
    order_id      integer PRIMARY KEY,
    customer_id   integer NOT NULL REFERENCES customers(customer_id),
    order_date    date NOT NULL,
    status        text NOT NULL,
    channel       text NOT NULL,
    campaign_id   integer REFERENCES marketing_campaigns(campaign_id),
    shipping_fee  numeric(10,2) NOT NULL DEFAULT 0
);
COMMENT ON TABLE orders IS 'Customer orders. status: completed | cancelled | refunded | pending';
COMMENT ON COLUMN orders.channel IS 'web | app | marketplace';

CREATE TABLE order_items (
    order_item_id integer PRIMARY KEY,
    order_id      integer NOT NULL REFERENCES orders(order_id),
    product_id    integer NOT NULL REFERENCES products(product_id),
    quantity      integer NOT NULL,
    unit_price    numeric(10,2) NOT NULL,
    discount      numeric(10,2) NOT NULL DEFAULT 0
);
COMMENT ON TABLE order_items IS 'Line items. Line revenue = quantity * unit_price - discount';
COMMENT ON COLUMN order_items.discount IS 'Total discount for the line in INR';

CREATE TABLE payments (
    payment_id    integer PRIMARY KEY,
    order_id      integer NOT NULL REFERENCES orders(order_id),
    method        text NOT NULL,
    amount        numeric(12,2) NOT NULL,
    status        text NOT NULL,
    paid_at       timestamp NOT NULL
);
COMMENT ON TABLE payments IS 'Payments. status: captured | failed | refunded';

CREATE TABLE returns (
    return_id     integer PRIMARY KEY,
    order_item_id integer NOT NULL REFERENCES order_items(order_item_id),
    return_date   date NOT NULL,
    reason        text NOT NULL,
    refund_amount numeric(10,2) NOT NULL,
    status        text NOT NULL
);
COMMENT ON TABLE returns IS 'Returned line items and refunds. status: approved | rejected';

CREATE TABLE inventory (
    product_id    integer NOT NULL REFERENCES products(product_id),
    warehouse     text NOT NULL,
    on_hand       integer NOT NULL,
    reorder_point integer NOT NULL,
    avg_daily_sales numeric(8,2) NOT NULL,
    updated_at    date NOT NULL,
    PRIMARY KEY (product_id, warehouse)
);
COMMENT ON TABLE inventory IS 'Current stock per product and warehouse (snapshot as of updated_at)';

CREATE INDEX ON orders(order_date);
CREATE INDEX ON orders(customer_id);
CREATE INDEX ON order_items(order_id);
CREATE INDEX ON order_items(product_id);
"""


def _daterange(a: dt.date, b: dt.date):
    d = a
    while d <= b:
        yield d
        d += dt.timedelta(days=1)


def generate() -> dict[str, list[tuple]]:
    rng = random.Random(SEED)
    data: dict[str, list[tuple]] = {k: [] for k in
                                    ["categories", "suppliers", "products", "customers", "marketing_campaigns",
                                     "orders", "order_items", "payments", "returns", "inventory"]}
    data["categories"] = CATEGORIES
    data["suppliers"] = SUPPLIERS
    data["marketing_campaigns"] = CAMPAIGNS

    pid = 0
    products = []
    for cat, names in PRODUCT_NAMES.items():
        for name in names:
            pid += 1
            lo, hi = PRICE_RANGE[cat]
            price = round(rng.uniform(lo, hi) / 10) * 10 - 1
            margin = rng.uniform(0.25, 0.55)
            cost = round(price * (1 - margin), 2)
            if cat == 1:
                supplier = 1 if pid % 3 != 0 else 7
            else:
                supplier = cat
            launched = START - dt.timedelta(days=rng.randint(30, 700)) if pid % 9 else dt.date(2025, rng.randint(3, 10), 1)
            products.append((pid, f"SKU-{cat:02d}{pid:03d}", name, cat, supplier, float(price), cost, launched, True))
    data["products"] = products
    weights = [rng.uniform(0.4, 2.2) for _ in products]

    customers = []
    for cid in range(1, 2401):
        region = rng.choice(list(REGIONS))
        signup = START - dt.timedelta(days=200) + dt.timedelta(days=int(rng.triangular(0, (END - START).days + 200, 300)))
        signup = min(signup, END)
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        seg = rng.choices(["consumer", "small_business", "premium"], [0.78, 0.12, 0.10])[0]
        customers.append((cid, name, f"customer{cid}@example.com", rng.choice(REGIONS[region]), region, seg, signup))
    data["customers"] = customers

    # Churn propensity: a subset of customers stops buying after a point
    churn_after = {c[0]: (c[6] + dt.timedelta(days=rng.randint(120, 500))) if rng.random() < 0.3 else None
                   for c in customers}

    oid = item_id = pay_id = ret_id = 0
    for day in _daterange(START, END):
        month = day.month
        season = {1: 0.8, 2: 0.85, 3: 0.95, 4: 1.0, 5: 1.0, 6: 0.95, 7: 1.05, 8: 1.0, 9: 1.0, 10: 1.35, 11: 1.45, 12: 1.2}[month]
        growth = 1.0 + 0.18 * ((day - START).days / 365)
        weekend = 1.15 if day.weekday() >= 5 else 1.0
        n_orders = max(0, int(rng.gauss(30 * season * growth * weekend, 5)))
        campaign = next((c for c in CAMPAIGNS if c[3] <= day <= c[4]), None)
        if campaign and campaign[0] != 8:
            n_orders = int(n_orders * 1.12)
        elif campaign and campaign[0] == 8:
            n_orders = int(n_orders * 1.02)  # under-performing campaign
        voltline_stockout = dt.date(2026, 7, 1) <= day <= dt.date(2026, 9, 30)
        eligible = [c for c in customers if c[6] <= day and (churn_after[c[0]] is None or day <= churn_after[c[0]])]
        if not eligible:
            continue
        for _ in range(n_orders):
            cust = rng.choice(eligible)
            oid += 1
            status = rng.choices(["completed", "cancelled", "refunded", "pending"], [0.88, 0.06, 0.04, 0.02])[0]
            if day > END - dt.timedelta(days=5) and rng.random() < 0.5:
                status = "pending"
            channel = rng.choices(["web", "app", "marketplace"], [0.45, 0.35, 0.20])[0]
            camp_id = campaign[0] if campaign and rng.random() < 0.35 else None
            fee = 0.0 if rng.random() < 0.6 else 49.0
            data["orders"].append((oid, cust[0], day, status, channel, camp_id, fee))
            total = 0.0
            for _ in range(rng.choices([1, 2, 3, 4], [0.55, 0.28, 0.12, 0.05])[0]):
                p = rng.choices(products, weights)[0]
                if voltline_stockout and p[4] == 1 and rng.random() < 0.7:
                    continue  # out of stock: sale lost
                qty = rng.choices([1, 2, 3], [0.8, 0.15, 0.05])[0]
                unit = p[5]
                disc = round(unit * qty * rng.choice([0, 0, 0, 0.05, 0.1, 0.15]), 2)
                if camp_id:
                    disc = round(disc + unit * qty * 0.05, 2)
                item_id += 1
                data["order_items"].append((item_id, oid, p[0], qty, unit, disc))
                line = unit * qty - disc
                total += line
                ret_p = 0.05
                if p[3] == 3:
                    ret_p = 0.11
                if p[2] == "Echo Noise-Cancelling Headphones" and day >= dt.date(2026, 6, 1):
                    ret_p = 0.22  # quality issue in a newer batch
                if status == "completed" and rng.random() < ret_p:
                    ret_id += 1
                    rdate = min(day + dt.timedelta(days=rng.randint(2, 20)), END)
                    reason = rng.choice(["defective", "wrong size", "not as described", "changed mind", "late delivery"])
                    if p[2] == "Echo Noise-Cancelling Headphones" and day >= dt.date(2026, 6, 1):
                        reason = rng.choice(["defective", "defective", "not as described"])
                    rstatus = "approved" if rng.random() < 0.9 else "rejected"
                    data["returns"].append((ret_id, item_id, rdate, reason, round(line if rstatus == "approved" else 0, 2), rstatus))
            if total == 0:
                # every line was out of stock; keep order as cancelled with a placeholder-free state
                data["orders"][-1] = (oid, cust[0], day, "cancelled", channel, camp_id, 0.0)
                continue
            pay_id += 1
            method = rng.choices(["upi", "card", "netbanking", "cod", "wallet"], [0.45, 0.25, 0.1, 0.12, 0.08])[0]
            pstatus = {"completed": "captured", "pending": "captured", "cancelled": "failed", "refunded": "refunded"}[status]
            paid_at = dt.datetime.combine(day, dt.time(rng.randint(7, 23), rng.randint(0, 59)))
            data["payments"].append((pay_id, oid, method, round(total + fee, 2), pstatus, paid_at))

    for p in products:
        for wh in ["Bhiwandi", "Hoskote"]:
            avg = round(rng.uniform(0.5, 6.0), 2)
            reorder = int(avg * 14)
            on_hand = int(rng.uniform(0, 70) * avg)
            if p[4] == 1:
                on_hand = int(on_hand * 0.25)
            data["inventory"].append((p[0], wh, on_hand, reorder, avg, END))
    return data


def _copy(cur, table: str, rows: list[tuple]) -> None:
    with cur.copy(sql.SQL("COPY {} FROM STDIN").format(sql.Identifier(table))) as cp:
        for r in rows:
            cp.write_row(r)


def seed(verbose: bool = True) -> dict[str, int]:
    s = get_settings()
    data = generate()
    with psycopg.connect(host=s.demo_database_host, port=s.demo_database_port, dbname=s.demo_database_name,
                         user=s.demo_admin_user, password=s.demo_admin_password, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(DDL)
            for table in ["categories", "suppliers", "products", "customers", "marketing_campaigns",
                          "orders", "order_items", "payments", "returns", "inventory"]:
                _copy(cur, table, data[table])
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (s.demo_readonly_user,))
            if not cur.fetchone():
                cur.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(s.demo_readonly_user), sql.Literal(s.demo_readonly_password)))
            ro = sql.Identifier(s.demo_readonly_user)
            cur.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM PUBLIC"))
            cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(s.demo_database_name), ro))
            cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(ro))
            cur.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(ro))
            cur.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(ro))
            cur.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '30s'").format(ro))
            cur.execute("ANALYZE")
        conn.commit()
    counts = {k: len(v) for k, v in data.items()}
    if verbose:
        print("demo database seeded:", counts)
    return counts


def is_seeded() -> bool:
    s = get_settings()
    with psycopg.connect(host=s.demo_database_host, port=s.demo_database_port, dbname=s.demo_database_name,
                         user=s.demo_admin_user, password=s.demo_admin_password) as conn:
        return conn.execute("SELECT to_regclass('public.orders') IS NOT NULL").fetchone()[0]


if __name__ == "__main__":
    # --if-missing: used by the container entrypoint so restarts don't rebuild the demo data.
    if "--if-missing" in sys.argv and is_seeded():
        print("demo database already seeded; skipping")
    else:
        seed()
    sys.exit(0)
