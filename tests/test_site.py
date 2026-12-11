"""Run with: python -m unittest discover tests"""
import io
import sqlite3
import time
import re
import tempfile
import unittest
import zipfile

from PIL import Image

from app import create_app, db


class SiteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({"DATA_DIR": self.tmp.name, "SECRET_KEY": "test", "TESTING": True})
        self.c = self.app.test_client()
        with self.app.app_context():
            db.set_admin_password("correct-horse-battery")

    def tearDown(self):
        self.tmp.cleanup()

    def token(self, path="/admin/login"):
        return re.search(r'name="csrf" value="([^"]+)"', self.c.get(path).text).group(1)

    def post(self, url, data=None, form="/admin/account", **kw):
        return self.c.post(url, data={**(data or {}), "csrf": self.token(form)}, **kw)

    def login(self, password="correct-horse-battery"):
        return self.post("/admin/login", {"password": password}, form="/admin/login")

    def photo(self, size=(3000, 2000), fmt="JPEG"):
        buf = io.BytesIO()
        Image.new("RGB", size, "pink").save(buf, fmt)
        buf.seek(0)
        return (buf, "p.jpg")

    def add_category(self, name="Soaps"):
        self.post("/admin/categories", {"name": name, "visible": "on"})

    def add_product(self, **extra):
        data = {"name": "Neem soap", "category_id": "1", "price": "149.50", "visible": "on",
                "in_stock": "on", **extra}
        return self.post("/admin/product/new", data, content_type="multipart/form-data")

    def test_admin_is_private(self):
        for url in ("/admin/", "/admin/product/new", "/admin/settings", "/admin/account"):
            self.assertEqual(self.c.get(url).status_code, 302, url)
        with self.c.session_transaction() as s:
            s["csrf"] = "x"
        for url in ("/admin/backup", "/admin/categories", "/admin/product/1/delete"):
            r = self.c.post(url, data={"csrf": "x"})
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/admin/login", r.location)

    def test_forms_need_token(self):
        self.assertEqual(self.c.post("/admin/login", data={"password": "x"}).status_code, 400)

    def test_login_rate_limit(self):
        for _ in range(5):
            self.assertEqual(self.login("wrong").status_code, 200)
        self.assertEqual(self.login().status_code, 429)

    def test_password_change_signs_out_other_sessions(self):
        self.login()
        with self.app.app_context():
            db.set_admin_password("another-long-password")
        self.assertEqual(self.c.get("/admin/").status_code, 302)

    def test_product_flow(self):
        self.login()
        self.add_category()
        r = self.add_product(photos=[self.photo(), self.photo()])
        self.assertEqual(r.status_code, 302)
        page = self.c.get("/product/neem-soap").text
        self.assertIn("₹149.50", page)
        item = self.c.get("/api/products?ids=1,999,abc,²").get_json()
        self.assertEqual([(i["id"], i["price"]) for i in item], [(1, 14950)])
        media = self.c.get(item[0]["image"])
        self.assertEqual(media.mimetype, "image/webp")
        self.assertEqual(Image.open(io.BytesIO(media.data)).size, (480, 320))
        media.close()
        self.assertIn("Neem soap", self.c.get("/shop?q=neem").text)
        self.assertNotIn("Neem soap", self.c.get("/shop?q=%25").text)
        self.assertIn("/category/soaps", self.c.get("/sitemap.xml").text)
        self.post("/admin/product/1/stock")
        self.assertFalse(self.c.get("/api/products?ids=1").get_json()[0]["inStock"])
        self.post("/admin/categories/1/delete")  # refused: it has a product
        self.assertEqual(self.c.get("/category/soaps").status_code, 200)
        self.post("/admin/product/1/delete", {"confirm": "on"})
        self.assertEqual(self.c.get("/product/neem-soap").status_code, 404)
        self.assertEqual(list((self.app.config["DATA_DIR"] / "uploads").iterdir()), [])

    def test_hidden_items_are_not_public(self):
        self.login()
        self.add_category()
        self.add_product(visible="")
        self.assertEqual(self.c.get("/product/neem-soap").status_code, 404)
        self.assertEqual(self.c.get("/api/products?ids=1").get_json(), [])

    def test_bad_input(self):
        self.login()
        self.add_category()
        for extra in ({"price": "abc"}, {"price": "NaN"}, {"price": "-1"},
                      {"price": "200", "mrp": "100"}, {"category_id": "99"}, {"name": ""},
                      {"photos": [(io.BytesIO(b"<svg/>"), "x.jpg")]},
                      {"photos": [self.photo(), (io.BytesIO(b"bad"), "y.jpg")]}):
            self.assertEqual(self.add_product(**extra).status_code, 400, extra)
        self.assertEqual(list((self.app.config["DATA_DIR"] / "uploads").iterdir()), [])
        self.assertEqual(self.add_product(price="", position="--").status_code, 302)

    def test_text_is_escaped(self):
        self.login()
        self.add_category()
        evil = '</script><script>alert(1)</script>'
        self.add_product(name=evil, summary=evil, description="## " + evil)
        pid = self.c.get("/api/products?ids=1").get_json()[0]
        self.assertNotIn(evil, self.c.get(pid["url"]).text)

    def test_whatsapp_setting(self):
        self.login()
        self.assertEqual(self.post("/admin/settings", {"whatsapp": "123"}).status_code, 400)
        self.post("/admin/settings", {"whatsapp": "90000 00000"})
        self.assertIn('data-whatsapp="919000000000"', self.c.get("/order").text)

    def test_backup_has_no_password(self):
        self.login()
        r = self.post("/admin/backup")
        with zipfile.ZipFile(io.BytesIO(r.data)) as zf:
            self.assertIn("shop.db", zf.namelist())
            self.assertNotIn(b"pbkdf2:", zf.read("shop.db"))
        r.close()

    def test_logo(self):
        self.login()
        self.post("/admin/logo", {"logo": self.photo((900, 300), "PNG"), "has_name": "on"},
                  content_type="multipart/form-data")
        self.assertIn('class="logo-full logo-large"', self.c.get("/").text)
        self.post("/admin/settings", {"tagline": "x"})  # must not erase the logo
        self.assertIn('class="logo-full logo-large"', self.c.get("/").text)
        self.post("/admin/logo", {"remove": "on"})
        self.assertIn("img/icon.svg", self.c.get("/").text)
        self.assertEqual(list((self.app.config["DATA_DIR"] / "uploads").iterdir()), [])

    def logo_upload(self, img, **form):
        buf = io.BytesIO()
        img.save(buf, "PNG")
        buf.seek(0)
        return self.post("/admin/logo", {"logo": (buf, "logo.png"), **form},
                         content_type="multipart/form-data", follow_redirects=True)

    def saved_logo(self):
        uploads = self.app.config["DATA_DIR"] / "uploads"
        name = next(p.name for p in uploads.iterdir() if p.suffix == ".webp")
        return Image.open(uploads / name), Image.open(uploads / name.replace(".webp", "-icon.png"))

    def test_logo_is_sharp_and_trimmed(self):
        self.login()
        img = Image.new("RGBA", (3000, 1400), (0, 0, 0, 0))   # transparent margins
        img.paste(Image.new("RGBA", (2400, 900), "green"), (300, 250))
        self.logo_upload(img, logo_size="xlarge")
        logo, icon = self.saved_logo()
        self.assertEqual(logo.size, (1600, 600))   # kept big, margins gone
        self.assertEqual(icon.size, (192, 192))
        page = self.c.get("/").text
        self.assertIn("logo-xlarge", page)
        self.assertIn("-icon.png", page)

    def test_logo_white_margins_and_warning(self):
        self.login()
        img = Image.new("RGBA", (800, 400), "white")
        img.paste(Image.new("RGBA", (400, 200), "red"), (200, 100))
        r = self.logo_upload(img, logo_size="bogus")
        self.assertIn("only 200 px high", r.text)
        logo, _ = self.saved_logo()
        self.assertEqual(logo.size, (400, 200))
        self.assertIn("logo-large", self.c.get("/").text)   # bad size falls back to large

    def test_logo_files_removed_and_backed_up(self):
        self.login()
        self.logo_upload(Image.new("RGBA", (900, 400), "blue"))
        r = self.post("/admin/backup")
        with zipfile.ZipFile(io.BytesIO(r.data)) as zf:
            self.assertEqual(sum(n.endswith("-icon.png") for n in zf.namelist()), 1)
        r.close()
        self.logo_upload(Image.new("RGBA", (900, 400), "red"))  # replacing deletes old files
        self.assertEqual(len(list((self.app.config["DATA_DIR"] / "uploads").iterdir())), 2)
        self.post("/admin/logo", {"remove": "on"})
        self.assertEqual(list((self.app.config["DATA_DIR"] / "uploads").iterdir()), [])

    def test_new_launch_badge(self):
        self.login()
        self.add_category()
        self.add_product(new_launch="on")
        self.add_product(name="Old soap")          # not ticked
        home = self.c.get("/").text
        self.assertIn("New arrivals", home)
        self.assertEqual(home.count('class="badge"'), 2)   # arrivals row + Our picks
        badge_heading = re.compile(r'class="badge">New</span>\s*<h1>')
        self.assertRegex(self.c.get("/product/neem-soap").text, badge_heading)
        self.assertNotRegex(self.c.get("/product/old-soap").text, badge_heading)
        self.assertTrue(self.c.get("/api/products?ids=1").get_json()[0]["isNew"])
        with self.app.app_context():                   # 31 days later
            conn = db.get_db()
            conn.execute("UPDATE products SET new_since = ?", (int(time.time()) - 31 * 86400,))
            conn.commit()
        self.assertNotIn("New arrivals", self.c.get("/").text)
        self.post("/admin/product/1", {"name": "Neem soap", "category_id": "1", "visible": "on"},
                  content_type="multipart/form-data")       # saved with box unticked
        self.assertFalse(self.c.get("/api/products?ids=1").get_json()[0]["isNew"])

    def test_old_database_is_upgraded(self):
        old = tempfile.TemporaryDirectory()
        self.addCleanup(old.cleanup)
        conn = sqlite3.connect(f"{old.name}/shop.db")
        conn.executescript("""
            CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
              slug TEXT NOT NULL UNIQUE, description TEXT NOT NULL DEFAULT '',
              position INTEGER NOT NULL DEFAULT 0, visible INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE products (id INTEGER PRIMARY KEY AUTOINCREMENT,
              category_id INTEGER NOT NULL REFERENCES categories(id), name TEXT NOT NULL,
              slug TEXT NOT NULL UNIQUE, size TEXT NOT NULL DEFAULT '', price INTEGER, mrp INTEGER,
              summary TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
              ingredients TEXT NOT NULL DEFAULT '', how_to_use TEXT NOT NULL DEFAULT '',
              suited_for TEXT NOT NULL DEFAULT '', in_stock INTEGER NOT NULL DEFAULT 1,
              visible INTEGER NOT NULL DEFAULT 1, featured INTEGER NOT NULL DEFAULT 0,
              position INTEGER NOT NULL DEFAULT 0);
            INSERT INTO categories (name, slug) VALUES ('Soaps', 'soaps');
            INSERT INTO products (category_id, name, slug, price) VALUES (1, 'Rose soap', 'rose-soap', 9900);
        """)
        conn.commit()
        conn.close()
        app = create_app({"DATA_DIR": old.name, "SECRET_KEY": "t", "TESTING": True})
        page = app.test_client().get("/product/rose-soap")
        self.assertIn("₹99", page.text)               # product kept
        self.assertNotIn('class="badge"', page.text)  # old products are not "new"
        self.assertEqual(app.test_client().get("/page/bulk").status_code, 200)  # new page added

    def test_coming_soon(self):
        self.login()
        self.post("/admin/settings", {"whatsapp": "9000000000"})
        self.add_category()
        self.add_product(coming_soon="on")
        page = self.c.get("/product/neem-soap").text
        self.assertIn("Tell me when it is ready", page)
        self.assertIn("please%20tell%20me%20when%20Neem%20soap", page)
        self.assertNotIn('data-add="1"', page)                    # cannot be ordered
        self.assertIn("OutOfStock", page)
        self.assertIn("Coming soon", self.c.get("/shop").text)    # still listed
        self.assertFalse(self.c.get("/api/products?ids=1").get_json()[0]["inStock"])
        self.assertIn("coming soon", self.c.get("/admin/").text)

    def test_bulk_orders(self):
        self.login()
        self.post("/admin/settings", {"whatsapp": "9000000000"})
        self.add_category()
        self.add_product(bulk_note="Special price on 12 or more")
        page = self.c.get("/product/neem-soap").text
        self.assertIn("Special price on 12 or more", page)
        self.assertIn("bulk%20quote%20for%20Neem%20soap", page)
        self.assertIn("Quantity%3A", page)
        self.assertIn("Bulk and gift orders", self.c.get("/page/bulk").text)
        self.assertIn("/page/bulk", self.c.get("/sitemap.xml").text)

    def test_other_sizes(self):
        self.login()
        self.add_category()
        self.add_product(size="100 g", price="149")
        self.add_product(size="200 g", price="249")
        self.add_product(name="Rose soap")
        page = self.c.get("/product/neem-soap").text
        self.assertIn('href="/product/neem-soap-2">200 g · ₹249', page)
        self.assertNotIn('href="/product/neem-soap">', page)      # not linked to itself
        self.assertIn('href="/product/neem-soap">100 g · ₹149', self.c.get("/product/neem-soap-2").text)
        self.assertNotIn("Other sizes", self.c.get("/product/rose-soap").text)

    def test_public_pages(self):
        for url in ("/", "/shop", "/order", "/page/about", "/page/privacy", "/robots.txt"):
            self.assertEqual(self.c.get(url).status_code, 200, url)
        self.assertEqual(self.c.get("/media/../shop.db").status_code, 404)
        self.assertEqual(self.c.get("/media/..%2Fshop.db").status_code, 404)


if __name__ == "__main__":
    unittest.main()
