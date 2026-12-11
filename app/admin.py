"""Private area for managing the shop."""
import io
import re
import sqlite3
import tempfile
import time
import zipfile
from decimal import Decimal, InvalidOperation
from functools import wraps
from pathlib import Path

from flask import (Blueprint, abort, current_app, flash, redirect, render_template,
                   request, send_file, session, url_for)
from werkzeug.security import check_password_hash

from . import images
from .db import (DEFAULT_SETTINGS, NEW_DAYS, get_db, set_admin_password, set_setting, settings,
                 unique_slug)

bp = Blueprint("admin", __name__)
MAX_FAILURES, WINDOW = 5, 15 * 60
MAX_PHOTOS = 6


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        version = settings().get("session_version")
        if not version or session.get("admin") != version:
            return redirect(url_for("admin.login"))
        return view(*args, **kwargs)
    return wrapped


@bp.route("/login", methods=["GET", "POST"])
def login():
    stored = settings().get("admin_password")
    if request.method == "POST":
        conn = get_db()
        ip, now = request.remote_addr or "?", int(time.time())
        conn.execute("DELETE FROM login_failures WHERE at < ?", (now - WINDOW,))
        # Count this attempt before checking it, so parallel guesses cannot slip through.
        attempt = conn.execute("INSERT INTO login_failures (ip, at) VALUES (?, ?)",
                               (ip, now)).lastrowid
        count = conn.execute("SELECT COUNT(*) FROM login_failures WHERE ip = ?", (ip,)).fetchone()[0]
        if count > MAX_FAILURES:
            conn.execute("DELETE FROM login_failures WHERE rowid = ?", (attempt,))
            conn.commit()
            flash("Too many attempts. Wait 15 minutes and try again.", "error")
            return render_template("admin/login.html", ready=bool(stored)), 429
        conn.commit()
        if stored and check_password_hash(stored, request.form.get("password", "")):
            conn.execute("DELETE FROM login_failures WHERE ip = ?", (ip,))
            conn.commit()
            session.clear()
            session.permanent = True
            session["admin"] = settings()["session_version"]
            return redirect(url_for("admin.dashboard"))
        flash("Wrong password.", "error")
    return render_template("admin/login.html", ready=bool(stored))


@bp.post("/logout")
@login_required
def logout():
    session.clear()
    return redirect(url_for("admin.login"))


@bp.get("/")
@login_required
def dashboard():
    conn = get_db()
    q = request.args.get("q", "").strip()[:80]
    rows = conn.execute(
        "SELECT p.*, c.name AS category_name, c.visible AS category_visible,"
        " (SELECT filename FROM images i WHERE i.product_id = p.id"
        "  ORDER BY position, id LIMIT 1) AS image"
        " FROM products p JOIN categories c ON c.id = p.category_id"
        " WHERE instr(lower(p.name), lower(?)) > 0 OR ? = ''"
        " ORDER BY c.position, p.position, p.name", (q, q)).fetchall()
    todo = []
    site = settings()
    if not site["whatsapp"]:
        todo.append(("Add your WhatsApp number. Customers can't order until you do.",
                     url_for("admin.shop_settings")))
    if not site["business_details"]:
        todo.append(("Add your business and manufacturer details.", url_for("admin.shop_settings")))
    if conn.execute("SELECT 1 FROM products WHERE name LIKE 'Sample %'").fetchone():
        todo.append(("Replace or delete the sample products.", url_for("admin.dashboard")))
    if conn.execute("SELECT 1 FROM products p WHERE visible = 1 AND NOT EXISTS"
                    " (SELECT 1 FROM images WHERE product_id = p.id)").fetchone():
        todo.append(("Add photos to products that have none.", url_for("admin.dashboard")))
    if conn.execute("SELECT 1 FROM pages WHERE body LIKE '%[%]%'").fetchone():
        todo.append(("Fill in the [bracketed] text on your pages.", url_for("admin.page_list")))
    return render_template("admin/dashboard.html", products=rows, todo=todo, q=q)


def parse_price(text, label, errors):
    text = text.replace(",", "").replace("₹", "").strip()
    if not text:
        return None
    try:
        value = Decimal(text)
        if not value.is_finite() or value <= 0 or value > 1_000_000 or value != round(value, 2):
            raise InvalidOperation
    except InvalidOperation:
        errors.append(f"{label} must be a number such as 149 or 149.50.")
        return None
    return int(value * 100)


def parse_position(text):
    text = text.strip()
    return int(text) if re.fullmatch(r"-?[0-9]{1,6}", text) else 0


TEXT_LIMITS = {"name": 100, "size": 40, "summary": 160, "description": 4000,
               "ingredients": 2000, "how_to_use": 2000, "suited_for": 200, "bulk_note": 300}


@bp.route("/product/new", methods=["GET", "POST"])
@bp.route("/product/<int:product_id>", methods=["GET", "POST"])
@login_required
def edit_product(product_id=None):
    conn = get_db()
    row = None
    if product_id is not None:
        row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if row is None:
            abort(404)
    categories = conn.execute("SELECT * FROM categories ORDER BY position, name").fetchall()
    if not categories:
        flash("Create a category first, such as Soaps.", "error")
        return redirect(url_for("admin.category_list"))
    photos = conn.execute("SELECT * FROM images WHERE product_id = ? ORDER BY position, id",
                          (product_id,)).fetchall()
    form = dict(row) if row else {"visible": 1, "in_stock": 1}
    now = int(time.time())
    was_new = bool(row) and row["new_since"] > now - NEW_DAYS * 86400
    form["new_launch"] = was_new if row else True
    for key in ("price", "mrp"):
        if form.get(key) is not None:
            form[key] = f"{form[key] / 100:.2f}".removesuffix(".00")

    if request.method == "POST":
        errors = []
        data = {k: request.form.get(k, "").strip()[:n] for k, n in TEXT_LIMITS.items()}
        for key in ("visible", "in_stock", "featured", "coming_soon"):
            data[key] = 1 if request.form.get(key) else 0
        data["position"] = parse_position(request.form.get("position", ""))
        if not request.form.get("new_launch"):
            data["new_since"] = 0
        else:  # keep the original launch date while it is still new
            data["new_since"] = row["new_since"] if was_new else now
        form = {**form, **data, "new_launch": bool(request.form.get("new_launch")), "price": request.form.get("price", ""),
                "mrp": request.form.get("mrp", ""),
                "category_id": request.form.get("category_id", type=int)}
        data["category_id"] = form["category_id"]
        data["price"] = parse_price(form["price"], "Price", errors)
        data["mrp"] = parse_price(form["mrp"], "MRP", errors)
        if not data["name"]:
            errors.append("Enter a product name.")
        if data["category_id"] not in [c["id"] for c in categories]:
            errors.append("Choose a category.")
        if data["mrp"] is not None and data["price"] is not None and data["price"] > data["mrp"]:
            errors.append("Price cannot be higher than MRP.")

        remove = set(request.form.getlist("remove_photo", type=int))
        uploads = [f for f in request.files.getlist("photos") if f.filename]
        kept = [p for p in photos if p["id"] not in remove]
        if len(kept) + len(uploads) > MAX_PHOTOS:
            errors.append(f"A product can have up to {MAX_PHOTOS} photos.")
        saved = []
        if not errors:
            try:
                for upload in uploads:
                    saved.append(images.save(upload))
            except images.BadImage as exc:
                errors.append(str(exc))
        if errors:
            for name in saved:
                images.delete(name)
            for message in errors:
                flash(message, "error")
            if uploads:
                flash("Choose your new photos again before saving.", "error")
            return render_template("admin/product.html", form=form, categories=categories,
                                   photos=photos, product_id=product_id), 400

        data["slug"] = row["slug"] if row else unique_slug("products", data["name"])
        columns = list(data)  # keys come from this function, never from the visitor
        if row:
            conn.execute(f"UPDATE products SET {', '.join(c + ' = ?' for c in columns)}"
                         " WHERE id = ?", [data[c] for c in columns] + [product_id])
        else:
            product_id = conn.execute(
                f"INSERT INTO products ({', '.join(columns)})"
                f" VALUES ({', '.join('?' * len(columns))})",
                [data[c] for c in columns]).lastrowid
        removed_files = []
        for photo in photos:
            if photo["id"] in remove:
                conn.execute("DELETE FROM images WHERE id = ?", (photo["id"],))
                removed_files.append(photo["filename"])
        main = request.form.get("main_photo", type=int)
        order = sorted(kept, key=lambda p: p["id"] != main) if main else kept
        for pos, photo in enumerate(order):
            conn.execute("UPDATE images SET position = ? WHERE id = ?", (pos, photo["id"]))
        for pos, name in enumerate(saved, start=len(order)):
            conn.execute("INSERT INTO images (product_id, filename, position) VALUES (?, ?, ?)",
                         (product_id, name, pos))
        conn.commit()
        for name in removed_files:
            images.delete(name)
        flash("Product saved.", "ok")
        return redirect(url_for("admin.edit_product", product_id=product_id))

    return render_template("admin/product.html", form=form, categories=categories,
                           photos=photos, product_id=product_id)


@bp.post("/product/<int:product_id>/stock")
@login_required
def toggle_stock(product_id):
    conn = get_db()
    conn.execute("UPDATE products SET in_stock = 1 - in_stock WHERE id = ?", (product_id,))
    conn.commit()
    flash("Stock status updated.", "ok")
    return redirect(url_for("admin.dashboard"))


@bp.post("/product/<int:product_id>/delete")
@login_required
def delete_product(product_id):
    if not request.form.get("confirm"):
        flash("Tick the box to confirm before deleting.", "error")
        return redirect(url_for("admin.edit_product", product_id=product_id))
    conn = get_db()
    names = [r["filename"] for r in conn.execute(
        "SELECT filename FROM images WHERE product_id = ?", (product_id,))]
    conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
    conn.commit()
    for name in names:
        images.delete(name)
    flash("Product deleted.", "ok")
    return redirect(url_for("admin.dashboard"))


@bp.route("/categories", methods=["GET", "POST"])
@login_required
def category_list():
    conn = get_db()
    if request.method == "POST":
        cat_id = request.form.get("id", type=int)
        name = request.form.get("name", "").strip()[:60]
        values = (name, request.form.get("description", "").strip()[:200],
                  parse_position(request.form.get("position", "")))
        if not name:
            flash("Enter a category name.", "error")
        elif cat_id:
            conn.execute("UPDATE categories SET name=?, description=?, position=?, visible=?"
                         " WHERE id=?",
                         values + (1 if request.form.get("visible") else 0, cat_id))
            flash("Category saved.", "ok")
        else:
            conn.execute("INSERT INTO categories (name, description, position, slug)"
                         " VALUES (?, ?, ?, ?)", values + (unique_slug("categories", name),))
            flash("Category added.", "ok")
        conn.commit()
        return redirect(url_for("admin.category_list"))
    rows = conn.execute(
        "SELECT c.*, COUNT(p.id) AS total FROM categories c"
        " LEFT JOIN products p ON p.category_id = c.id GROUP BY c.id"
        " ORDER BY c.position, c.name").fetchall()
    return render_template("admin/categories.html", categories=rows)


@bp.post("/categories/<int:cat_id>/delete")
@login_required
def delete_category(cat_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM categories WHERE id = ?", (cat_id,))
        conn.commit()
        flash("Category deleted.", "ok")
    except sqlite3.IntegrityError:
        flash("Move or delete this category's products first.", "error")
    return redirect(url_for("admin.category_list"))


@bp.route("/settings", methods=["GET", "POST"])
@login_required
def shop_settings():
    form = settings()
    if request.method == "POST":
        form = {k: request.form.get(k, "").strip()[:600] for k in DEFAULT_SETTINGS}
        errors = []
        digits = re.sub(r"[\s+\-()]", "", form["whatsapp"])
        if digits:
            if len(digits) == 10 and digits[0] in "6789":
                digits = "91" + digits  # Indian mobile without country code
            if not re.fullmatch(r"[1-9][0-9]{10,14}", digits):
                errors.append("Enter the WhatsApp number with country code, such as 91XXXXXXXXXX.")
        form["whatsapp"] = digits
        handle = form["instagram"].rstrip("/").split("/")[-1].lstrip("@").split("?")[0]
        if handle and not re.fullmatch(r"[A-Za-z0-9._]{1,30}", handle):
            errors.append("Enter your Instagram username, without spaces.")
        form["instagram"] = handle
        if errors:
            for message in errors:
                flash(message, "error")
            return render_template("admin/settings.html", form={**settings(), **form}), 400
        for key, value in form.items():
            set_setting(key, value)
        get_db().commit()
        flash("Settings saved.", "ok")
        return redirect(url_for("admin.shop_settings"))
    return render_template("admin/settings.html", form=form)


LOGO_SIZES = ("small", "medium", "large", "xlarge")


@bp.post("/logo")
@login_required
def logo():
    old = settings().get("logo", "")
    upload = request.files.get("logo")
    if request.form.get("remove"):
        new = ""
    elif upload and upload.filename:
        try:
            new, warning = images.save_logo(upload)
        except images.BadImage as exc:
            flash(str(exc), "error")
            return redirect(url_for("admin.shop_settings"))
        if warning:
            flash(warning, "error")
    else:
        new = old
    size = request.form.get("logo_size", "large")
    set_setting("logo", new)
    set_setting("logo_has_name", "1" if request.form.get("has_name") else "")
    set_setting("logo_size", size if size in LOGO_SIZES else "large")
    get_db().commit()
    if old and old != new:
        images.delete_logo(old)
    flash("Logo saved.", "ok")
    return redirect(url_for("admin.shop_settings"))


@bp.get("/pages")
@login_required
def page_list():
    rows = get_db().execute("SELECT * FROM pages ORDER BY position").fetchall()
    return render_template("admin/pages.html", pages=rows)


@bp.route("/pages/<slug>", methods=["GET", "POST"])
@login_required
def edit_page(slug):
    conn = get_db()
    row = conn.execute("SELECT * FROM pages WHERE slug = ?", (slug,)).fetchone()
    if row is None:
        abort(404)
    if request.method == "POST":
        title = request.form.get("title", "").strip()[:80] or row["title"]
        conn.execute("UPDATE pages SET title = ?, body = ? WHERE slug = ?",
                     (title, request.form.get("body", "").strip()[:20000], slug))
        conn.commit()
        flash("Page saved.", "ok")
        return redirect(url_for("admin.edit_page", slug=slug))
    return render_template("admin/page.html", page=row)


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    if request.method == "POST":
        new = request.form.get("new", "")
        if not check_password_hash(settings()["admin_password"], request.form.get("current", "")):
            flash("Current password is wrong.", "error")
        elif len(new) < 10:
            flash("Use at least 10 characters.", "error")
        elif new != request.form.get("repeat", ""):
            flash("The new passwords don't match.", "error")
        else:
            set_admin_password(new)
            session["admin"] = settings()["session_version"]
            flash("Password changed.", "ok")
            return redirect(url_for("admin.account"))
    return render_template("admin/account.html")


@bp.post("/backup")
@login_required
def backup():
    """Download products, settings and photos as one zip."""
    data = Path(current_app.config["DATA_DIR"])
    archive = tempfile.TemporaryFile(dir=data)  # on disk, to spare memory
    with tempfile.TemporaryDirectory(dir=data) as tmp:
        copy = Path(tmp) / "shop.db"
        target = sqlite3.connect(copy)
        get_db().backup(target)
        target.execute("DELETE FROM login_failures")
        target.execute("DELETE FROM settings WHERE key = 'admin_password'")
        target.commit()
        target.execute("VACUUM")
        target.close()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as zf:
            zf.write(copy, "shop.db")
            for photo in sorted((data / "uploads").glob("*")):
                if photo.suffix in (".webp", ".png"):
                    zf.write(photo, f"uploads/{photo.name}")
    archive.seek(0)
    return send_file(archive, mimetype="application/zip", as_attachment=True,
                     download_name=f"skinparadise-backup-{time.strftime('%Y-%m-%d')}.zip")
