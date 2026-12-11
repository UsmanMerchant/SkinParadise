# Skinparadise website

A catalogue with categories, product pages, an order list sent through WhatsApp, and a private admin area.
Built with Python (Flask), SQLite and Caddy.

## Try it on your own computer (optional)

    python -m venv .venv
    .venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip
    .venv/bin/flask --app wsgi set-password
    .venv/bin/flask --app wsgi add-samples
    .venv/bin/flask --app wsgi run

Open http://127.0.0.1:5000 and http://127.0.0.1:5000/admin

## Put it on your Oracle server

Use an **Ubuntu 22.04 or 24.04** image. These steps assume nothing else is running a website on the server.

### 1. Open the ports in Oracle Cloud
Console: Networking > Virtual cloud networks > your network > your subnet > Security List > Add Ingress Rules.
Add two rules: source `0.0.0.0/0`, protocol TCP, destination port `80`, and the same for `443`.
(If your instance uses a Network Security Group, add the rules there.)

Make sure the instance's public IP is a **reserved** one, so it does not change.

### 2. Point the domain at the server
After buying skinparadise.in, add these DNS records at your registrar:

| Type | Name | Value |
|------|------|-------|
| A    | @    | your server's public IP |
| A    | www  | your server's public IP |

Remove any other A or AAAA records for these two names. Changes can take a few hours.

### 3. Upload and install
From your computer, in the folder holding the zip:

    scp -i your-key.key skinparadise.zip ubuntu@SERVER_IP:~
    ssh -i your-key.key ubuntu@SERVER_IP

On the server:

    sudo apt-get update && sudo apt-get install -y unzip
    unzip skinparadise.zip && cd skinparadise
    sudo bash deploy/install.sh
    sudo skinparadise set-password

Optional sample products: `sudo skinparadise add-samples`

Open https://skinparadise.in/admin. Caddy gets the HTTPS certificate automatically once DNS and ports are correct.

## Daily use (works from your phone)

| To do this | Go to |
|---|---|
| Add a category such as Creams | Admin > Categories |
| Add a product and photos | Admin > Products > Add product |
| Mark something out of stock | Tap its stock label in Products |
| Set the WhatsApp number | Admin > Settings |
| Change the logo | Admin > Settings > Logo (PNG, at least 300 px high, 600+ is best) |
| Edit About, FAQ and policies | Admin > Pages |
| Mark a new launch | Tick "New launch" on the product (badge shows for 30 days) |
| Show a product that is not ready | Tick "Coming soon" on the product |
| Offer another size | Add a product with exactly the same name and a different size |
| Add a bulk price hint | "Bulk price note" on the product; edit Admin > Pages > Bulk and gift orders |
| Change how big the logo is | Admin > Settings > Logo size |
| Download a backup | Admin > Account |

Work through the "Before you launch" box on the admin home page. Then place a test order from a phone.

iPhone photos in HEIC format are not accepted. Set Camera > Formats > Most Compatible, or convert to JPG.
Upload a few photos at a time (30 MB in total per save).

## Backups
- The server keeps 7 daily backups in `/var/backups/skinparadise`. These are lost if the server is lost.
- So download one from **Admin > Account** after making changes and keep it elsewhere.
- Restore: `sudo bash /opt/skinparadise/deploy/restore.sh FILE`

## Updating the website code
1. Change the files in `~/skinparadise` (or unzip an update over it with `unzip -o`).
2. Check what changed: `git status` and `git diff`.
3. Put it live: `bash deploy/update.sh`
   It copies the code into `/opt/skinparadise`, installs packages, restarts the site and checks it answers.
   Products, photos and settings in `/var/lib/skinparadise` are not touched.
   New database columns are added automatically on start-up.
4. Save it to GitHub: `git add -A && git commit -m "What changed" && git push`

Never edit `/opt/skinparadise` directly: the next update overwrites it.
Use `sudo bash deploy/install.sh` only for first-time setup or to repair the server.

## If something is wrong

| Problem | Check |
|---|---|
| Site does not open | Oracle ingress rules, DNS records, `sudo systemctl status caddy` |
| Certificate error | `sudo journalctl -u caddy -n 50` |
| "502 Bad Gateway" | `sudo journalctl -u skinparadise -n 50` |
| Forgot password | `sudo skinparadise set-password` |

## Keep it healthy
- Install system updates monthly: `sudo apt-get update && sudo apt-get upgrade`
- Log in to Oracle Cloud now and then. Oracle may reclaim free instances that stay idle.

## Adding payments later
Orders are not stored on the website today. A payment gateway will need an orders table, checkout page and
payment verification on the server, plus updated privacy, shipping and refund pages.

## Tests

    python -m unittest discover tests
