"""Run with: python -m unittest discover tests"""
import io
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
        self.assertIn('class="logo-full"', self.c.get("/").text)
        self.post("/admin/settings", {"tagline": "x"})  # must not erase the logo
        self.assertIn('class="logo-full"', self.c.get("/").text)
        self.post("/admin/logo", {"remove": "on"})
        self.assertIn("img/icon.svg", self.c.get("/").text)
        self.assertEqual(list((self.app.config["DATA_DIR"] / "uploads").iterdir()), [])

    def test_public_pages(self):
        for url in ("/", "/shop", "/order", "/page/about", "/page/privacy", "/robots.txt"):
            self.assertEqual(self.c.get(url).status_code, 200, url)
        self.assertEqual(self.c.get("/media/../shop.db").status_code, 404)
        self.assertEqual(self.c.get("/media/..%2Fshop.db").status_code, 404)


if __name__ == "__main__":
    unittest.main()
