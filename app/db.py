"""SQLite storage. One file, no database server."""
import re
import sqlite3
import unicodedata

from flask import current_app, g
from werkzeug.security import generate_password_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS categories (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  slug TEXT NOT NULL UNIQUE,
  description TEXT NOT NULL DEFAULT '',
  position INTEGER NOT NULL DEFAULT 0,
  visible INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  category_id INTEGER NOT NULL REFERENCES categories(id),
  name TEXT NOT NULL,
  slug TEXT NOT NULL UNIQUE,
  size TEXT NOT NULL DEFAULT '',
  price INTEGER,              -- in paise; empty means "ask on WhatsApp"
  mrp INTEGER,
  summary TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  ingredients TEXT NOT NULL DEFAULT '',
  how_to_use TEXT NOT NULL DEFAULT '',
  suited_for TEXT NOT NULL DEFAULT '',
  in_stock INTEGER NOT NULL DEFAULT 1,
  visible INTEGER NOT NULL DEFAULT 1,
  featured INTEGER NOT NULL DEFAULT 0,
  position INTEGER NOT NULL DEFAULT 0,
  new_since INTEGER NOT NULL DEFAULT 0,  -- unix time; shown as "New" for 30 days
  coming_soon INTEGER NOT NULL DEFAULT 0, -- visible, but cannot be ordered yet
  bulk_note TEXT NOT NULL DEFAULT ''      -- e.g. "10% off on 12 or more"
);
CREATE TABLE IF NOT EXISTS images (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pages (
  slug TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL, position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS login_failures (ip TEXT NOT NULL, at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS products_category ON products(category_id);
CREATE INDEX IF NOT EXISTS images_product ON images(product_id);
"""

# Columns added after the first release. Old databases get them on start-up,
# so existing products and photos are kept.
UPGRADES = {
    "products": {
        "new_since": "INTEGER NOT NULL DEFAULT 0",
        "coming_soon": "INTEGER NOT NULL DEFAULT 0",
        "bulk_note": "TEXT NOT NULL DEFAULT ''",
    },
}
NEW_DAYS = 30


def upgrade(conn):
    for table, columns in UPGRADES.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, kind in columns.items():
            if name not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


DEFAULT_SETTINGS = {
    "whatsapp": "",
    "tagline": "Soaps, oils and shampoos",
    "hero_title": "A little paradise for your daily bath",
    "hero_text": "Browse our soaps, oils and shampoos, then send your order to us on WhatsApp.",
    "announcement": "",
    "delivery_note": "Delivery charges and payment are confirmed on WhatsApp.",
    "email": "",
    "phone": "",
    "address": "",
    "instagram": "",
    "business_details": "",
}

DEFAULT_PAGES = [
    ("about", "About us", """[Tell your story: who makes Skinparadise, where, and why you started.]

## What we make

[Describe your soaps, oils and shampoos in your own words.]"""),
    ("faq", "Questions and answers", """## How do I order?

Add products to your order list, then tap "Send order on WhatsApp". We reply to confirm the total, delivery and payment. Your order is final only after we confirm it.

## How do I pay?

[List the payment methods you accept, for example UPI or cash on delivery.]

## Where do you deliver?

[Areas you deliver to and typical delivery time.]"""),
    ("shipping", "Shipping", """[Where you deliver, charges, and how many days it takes.]"""),
    ("returns", "Returns and refunds", """[When a customer can return or replace a product, how to ask, and how refunds are paid.]"""),
    ("privacy", "Privacy", """This website has no customer accounts and does not take payments. Your order list is saved in your own browser. The name, area and note you type on the order page are placed into a WhatsApp message and are not saved by this website.

Our web server may keep technical logs, such as IP addresses, to run and protect the site. When you message us, WhatsApp's own privacy policy applies, and we use your details to handle your order.

[Say how long you keep customer details and how a customer can ask you to delete them.]"""),
    ("terms", "Terms", """Products and prices on this website may change. An order is accepted only when we confirm it on WhatsApp.

[Add your business name, address and any other terms.]"""),
    ("bulk", "Bulk and gift orders", """We make soaps, shampoo and oil in small batches, so we can put together orders for weddings, festivals, return gifts, corporate gifting and shops.

## How to ask for a quote

Message us on WhatsApp with the products you want, how many, and the date you need them by. We reply with a price, packing options and a delivery date.

## Good to know

- Minimum order: [number] pieces.
- Please give us [number] days for bulk orders, as each batch is made by hand.
- [Custom labels or gift packing, if you offer them.]"""),
]


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_app(app):
    app.teardown_appcontext(close_db)
    with app.app_context():
        conn = get_db()
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        upgrade(conn)
        conn.executemany(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            DEFAULT_SETTINGS.items(),
        )
        conn.executemany(
            "INSERT OR IGNORE INTO pages (slug, title, body, position) VALUES (?, ?, ?, ?)",
            [(s, t, b, i) for i, (s, t, b) in enumerate(DEFAULT_PAGES)],
        )
        conn.commit()


def settings():
    return {r["key"]: r["value"] for r in get_db().execute("SELECT key, value FROM settings")}


def set_setting(key, value):
    get_db().execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def set_admin_password(password):
    set_setting("admin_password", generate_password_hash(password, method="pbkdf2:sha256:600000"))
    # Changing this signs out every existing session.
    version = int(settings().get("session_version", "0")) + 1
    set_setting("session_version", str(version))
    get_db().execute("DELETE FROM login_failures")
    get_db().commit()


def unique_slug(table, name, current_id=None):
    assert table in ("categories", "products")
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "item"
    slug, n = base, 2
    while True:
        row = get_db().execute(f"SELECT id FROM {table} WHERE slug = ?", (slug,)).fetchone()
        if row is None or row["id"] == current_id:
            return slug
        slug, n = f"{base}-{n}", n + 1


def add_samples():
    conn = get_db()
    if conn.execute("SELECT 1 FROM categories").fetchone():
        return "Categories already exist, so no samples were added."
    groups = [
        ("Soaps", "Bars for face and body.", ["Sample soap one", "Sample soap two"], "[weight] g"),
        ("Oils", "Oils for hair and skin.", ["Sample hair oil", "Sample body oil"], "[volume] ml"),
        ("Shampoos", "Everyday hair washing.", ["Sample shampoo"], "[volume] ml"),
    ]
    for pos, (cat, desc, names, size) in enumerate(groups):
        cat_id = conn.execute(
            "INSERT INTO categories (name, slug, description, position) VALUES (?, ?, ?, ?)",
            (cat, unique_slug("categories", cat), desc, pos),
        ).lastrowid
        for name in names:
            conn.execute(
                "INSERT INTO products (category_id, name, slug, size, summary, description,"
                " ingredients, how_to_use, featured) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
                (cat_id, name, unique_slug("products", name), size,
                 "Example product. Replace with your own.",
                 "[Describe this product.]", "[Full ingredient list.]", "[How to use it.]"),
            )
    conn.commit()
    return "Sample products added. Edit or delete them in the admin area before launch."
