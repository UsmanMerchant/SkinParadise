"""Public pages."""
import re

from flask import (Blueprint, Response, abort, current_app, jsonify, render_template,
                   request, send_from_directory, url_for)
from markupsafe import Markup, escape

from .db import NEW_DAYS, get_db, settings

bp = Blueprint("shop", __name__)

# Works on old SQLite too (unixepoch() needs 3.38; Ubuntu 22.04 has 3.37).
IS_NEW = f"(p.new_since > CAST(strftime('%s', 'now') AS INTEGER) - {NEW_DAYS * 86400})"
PRODUCT_SQL = f"""
SELECT p.*, c.name AS category_name, c.slug AS category_slug,
  {IS_NEW} AS is_new,
  (p.in_stock AND NOT p.coming_soon) AS can_order,
  (SELECT filename FROM images i WHERE i.product_id = p.id
    ORDER BY i.position, i.id LIMIT 1) AS image
FROM products p JOIN categories c ON c.id = p.category_id
WHERE p.visible = 1 AND c.visible = 1
"""
ORDER_SQL = " ORDER BY can_order DESC, p.coming_soon DESC, p.position, c.position, p.name"


def products(where="", args=(), limit="", order=ORDER_SQL):
    return get_db().execute(PRODUCT_SQL + where + order + limit, args).fetchall()


def full_url(path):
    base = current_app.config["SITE_URL"] or request.url_root.rstrip("/")
    return base + path


@bp.app_template_filter("richtext")
def richtext(text):
    """Plain text with '## headings' and '- lists'. All HTML is escaped."""
    out = []
    for block in re.split(r"\n\s*\n", (text or "").replace("\r\n", "\n").strip()):
        paragraph, items = [], []

        def flush():
            if paragraph:
                out.append(Markup("<p>%s</p>") % Markup("<br>").join(paragraph))
                paragraph.clear()
            if items:
                out.append(Markup("<ul>%s</ul>") % Markup("").join(
                    Markup("<li>%s</li>") % i for i in items))
                items.clear()

        for line in block.split("\n"):
            if line.startswith("## "):
                flush()
                out.append(Markup("<h2>%s</h2>") % line[3:])
            elif line.startswith("- "):
                if paragraph:
                    flush()
                items.append(escape(line[2:]))
            elif line.strip():
                if items:
                    flush()
                paragraph.append(escape(line))
        flush()
    return Markup("\n").join(out)


@bp.app_context_processor
def shared():
    conn = get_db()
    return {
        "site": settings(),
        "nav_categories": conn.execute(
            "SELECT * FROM categories WHERE visible = 1 ORDER BY position, name").fetchall(),
        "nav_pages": conn.execute("SELECT slug, title FROM pages ORDER BY position").fetchall(),
        "full_url": full_url,
    }


@bp.get("/")
def home():
    featured = products(" AND p.featured = 1", limit=" LIMIT 8") or products(limit=" LIMIT 8")
    covers = {}
    for p in products():
        if p["image"]:
            covers.setdefault(p["category_id"], p["image"])
    arrivals = products(" AND " + IS_NEW, order=" ORDER BY p.new_since DESC", limit=" LIMIT 8")
    return render_template("shop/home.html", featured=featured, covers=covers, arrivals=arrivals)


@bp.get("/shop")
def catalogue():
    q = request.args.get("q", "").strip()[:80]
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        found = products(
            " AND (p.name LIKE ? ESCAPE '\\' OR p.summary LIKE ? ESCAPE '\\'"
            " OR p.ingredients LIKE ? ESCAPE '\\' OR c.name LIKE ? ESCAPE '\\')", (like,) * 4)
    else:
        found = products()
    return render_template("shop/catalogue.html", products=found, category=None, q=q)


@bp.get("/category/<slug>")
def category(slug):
    row = get_db().execute(
        "SELECT * FROM categories WHERE slug = ? AND visible = 1", (slug,)).fetchone()
    if row is None:
        abort(404)
    found = products(" AND p.category_id = ?", (row["id"],))
    return render_template("shop/catalogue.html", products=found, category=row, q="")


@bp.get("/product/<slug>")
def product(slug):
    found = products(" AND p.slug = ?", (slug,))
    if not found:
        abort(404)
    item = found[0]
    photos = get_db().execute(
        "SELECT filename FROM images WHERE product_id = ? ORDER BY position, id",
        (item["id"],)).fetchall()
    sizes = products(" AND lower(p.name) = lower(?) AND p.id != ?", (item["name"], item["id"]),
                     order=" ORDER BY p.price IS NULL, p.price, p.size")
    related = products(" AND p.category_id = ? AND lower(p.name) != lower(?)",
                       (item["category_id"], item["name"]), " LIMIT 4")
    schema = {"@context": "https://schema.org", "@type": "Product", "name": item["name"],
              "description": item["summary"] or item["name"],
              "brand": {"@type": "Brand", "name": "Skinparadise"}}
    if photos:
        schema["image"] = [full_url(url_for("shop.media", name=f"{r['filename']}-large.webp"))
                           for r in photos]
    if item["price"] is not None:
        schema["offers"] = {
            "@type": "Offer", "priceCurrency": "INR", "price": f"{item['price'] / 100:.2f}",
            "availability": "https://schema.org/" + ("InStock" if item["can_order"] else "OutOfStock"),
            "url": full_url(url_for("shop.product", slug=slug)),
        }
    return render_template("shop/product.html", p=item, photos=photos, related=related, sizes=sizes,
                           schema=schema)


@bp.get("/order")
def order():
    return render_template("shop/order.html")


@bp.get("/api/products")
def api_products():
    """Current names and prices for the items in a visitor's order list."""
    ids = [int(i) for i in request.args.get("ids", "").split(",")
           if i.isascii() and i.isdigit() and len(i) < 10][:50]
    found = products(f" AND p.id IN ({','.join('?' * len(ids))})", ids) if ids else []
    return jsonify([{
        "id": p["id"], "name": p["name"], "size": p["size"], "price": p["price"],
        "inStock": bool(p["can_order"]), "isNew": bool(p["is_new"]),
        "url": url_for("shop.product", slug=p["slug"]),
        "image": url_for("shop.media", name=f"{p['image']}-small.webp") if p["image"]
        else url_for("static", filename="img/placeholder.svg"),
    } for p in found])


@bp.get("/page/<slug>")
def page(slug):
    row = get_db().execute("SELECT * FROM pages WHERE slug = ?", (slug,)).fetchone()
    if row is None:
        abort(404)
    return render_template("shop/page.html", page=row)


@bp.get("/media/<name>")
def media(name):
    return send_from_directory(current_app.config["DATA_DIR"] / "uploads", name)


@bp.get("/robots.txt")
def robots():
    text = f"User-agent: *\nDisallow: /admin\nSitemap: {full_url('/sitemap.xml')}\n"
    return Response(text, mimetype="text/plain")


@bp.get("/sitemap.xml")
def sitemap():
    conn = get_db()
    paths = [url_for("shop.home"), url_for("shop.catalogue")]
    paths += [url_for("shop.category", slug=r["slug"]) for r in
              conn.execute("SELECT slug FROM categories WHERE visible = 1")]
    paths += [url_for("shop.product", slug=r["slug"]) for r in products()]
    paths += [url_for("shop.page", slug=r["slug"]) for r in conn.execute("SELECT slug FROM pages")]
    body = "".join(f"<url><loc>{escape(full_url(p))}</loc></url>" for p in paths)
    return Response('<?xml version="1.0" encoding="UTF-8"?>'
                    f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>',
                    mimetype="application/xml")
