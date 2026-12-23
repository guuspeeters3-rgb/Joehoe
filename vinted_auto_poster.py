"""
PokéScan & Vinted Pro — Automatische Vinted Bridge (Cloud & PC)
---------------------------------------------------------------
Geoptimaliseerd voor gratis cloud-hosting (Render.com Free Tier - 512MB RAM)
en lokaal gebruik op PC.
"""

import base64
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import sync_playwright

PORT = int(os.environ.get("PORT", 5050))
HEADLESS = True
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SESSION_DIR = os.path.join(BASE_DIR, "vinted_session_profile")
TOKEN_FILE = os.path.join(BASE_DIR, "vinted_session_token.json")
BROWSER_LOCK = threading.Lock()
TUNNEL_URL = None

# Geheugenzuinige Chromium-instellingen voor gratis 512MB cloud-servers
BROWSER_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-extensions",
    "--disable-background-networking",
    "--no-first-run",
]


def load_saved_token() -> dict:
    """Laadt de Vinted sessie-sleutel uit Render Environment Variables of lokaal bestand."""
    env_token = os.environ.get("VINTED_ACCESS_TOKEN", "").strip()
    env_domain = os.environ.get("VINTED_DOMAIN", "vinted.be").strip()
    if env_token:
        return {"domain": env_domain, "token": env_token}

    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_session_token(domain: str, token: str):
    """Bewaart de Vinted access_token_web cookie."""
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({"domain": domain, "token": token.strip()}, f)


def inject_saved_cookie(context, domain: str):
    """Voegt de opgeslagen sessie-cookie toe aan de browsercontext."""
    saved = load_saved_token()
    token = saved.get("token", "").strip()
    if token:
        context.add_cookies([
            {
                "name": "access_token_web",
                "value": token,
                "domain": f".{domain}",
                "path": "/",
                "secure": True,
                "httpOnly": True,
                "sameSite": "Lax",
            }
        ])


def start_https_tunnel():
    """Maakt alleen op een lokale PC een gratis HTTPS-tunnel aan."""
    global TUNNEL_URL
    try:
        proc = subprocess.Popen(
            [
                "ssh",
                "-o", "StrictHostKeyChecking=no",
                "-o", "ServerAliveInterval=30",
                "-R", f"80:localhost:{PORT}",
                "nokey@localhost.run",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        for line in proc.stdout:
            match = re.search(r"https://[a-zA-Z0-9.-]+\.lhr\.life", line)
            if match:
                TUNNEL_URL = match.group(0)
                print(f"\n[GSM HTTPS-LINK]: {TUNNEL_URL}\n")
    except Exception:
        pass


def accept_cookies_if_present(page):
    """Klikt de Vinted cookie-banner automatisch weg."""
    selectors = [
        "#onetrust-accept-btn-handler",
        "button:has-text('Alles accepteren')",
        "button:has-text('Alle cookies accepteren')",
        "button:has-text('Accepteren')",
        "button:has-text('Tout accepter')",
    ]
    for sel in selectors:
        try:
            btn = page.locator(sel).first
            if btn.is_visible(timeout=1200):
                btn.click()
                page.wait_for_timeout(400)
                return
        except Exception:
            continue


def is_user_logged_in(domain: str = "vinted.be") -> bool:
    """Controleert of er een geldige Vinted sessie-sleutel of profiel aanwezig is."""
    saved = load_saved_token()
    if saved.get("token"):
        return True

    if not os.path.exists(SESSION_DIR):
        return False

    with BROWSER_LOCK:
        try:
            with sync_playwright() as p:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=SESSION_DIR,
                    headless=True,
                    args=BROWSER_ARGS,
                    locale="nl-BE",
                )
                cookies = context.cookies(f"https://www.{domain}")
                context.close()
                return any(
                    c.get("name") in ("access_token_web", "_vinted_fr_session")
                    and bool(c.get("value"))
                    for c in cookies
                )
        except Exception:
            return False


def open_one_time_login(domain: str = "vinted.be") -> dict:
    """Opent een inlogvenster (alleen voor lokaal PC-gebruik)."""
    if os.environ.get("RENDER"):
        return {
            "success": False,
            "error": "Op de cloudserver gebruik je Manier 1 (Vinted Sessie-Sleutel)."
        }

    with BROWSER_LOCK:
        try:
            with sync_playwright() as p:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=SESSION_DIR,
                    headless=False,
                    args=BROWSER_ARGS,
                    locale="nl-BE",
                    viewport={"width": 1200, "height": 850},
                )
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(f"https://www.{domain}/member/login", wait_until="domcontentloaded")
                accept_cookies_if_present(page)

                logged_in = False
                for _ in range(180):
                    try:
                        cookies = context.cookies(f"https://www.{domain}")
                        if any(c.get("name") == "access_token_web" and c.get("value") for c in cookies):
                            logged_in = True
                            time.sleep(2)
                            break
                    except Exception:
                        break
                    time.sleep(1)

                context.close()
                if logged_in:
                    return {"success": True}
                return {"success": False, "error": "Inloggen niet voltooid."}
        except Exception as e:
            return {"success": False, "error": str(e)}


def publish_card_to_vinted(payload: dict) -> dict:
    """Plaatst de Pokémon-kaart automatisch op het gekoppelde Vinted-account."""
    domain = payload.get("domain", "vinted.be")
    title = payload.get("title", "").strip()
    description = payload.get("description", "").strip()
    price = str(payload.get("price", "10.00")).replace(".", ",")
    condition = payload.get("condition", "Zeer goed")
    front_b64 = payload.get("frontImageBase64")
    back_b64 = payload.get("backImageBase64")

    if not front_b64:
        return {"success": False, "error": "Geen foto ontvangen voor upload."}

    temp_files = []
    with BROWSER_LOCK:
        try:
            front_path = os.path.join(tempfile.gettempdir(), f"poke_front_{int(time.time())}.jpg")
            with open(front_path, "wb") as f:
                f.write(base64.b64decode(front_b64))
            temp_files.append(front_path)

            if back_b64:
                back_path = os.path.join(tempfile.gettempdir(), f"poke_back_{int(time.time())}.jpg")
                with open(back_path, "wb") as f:
                    f.write(base64.b64decode(back_b64))
                temp_files.append(back_path)

            print(f"[Vinted Bridge] Upload starten op www.{domain}: '{title}' (€ {price})")

            with sync_playwright() as p:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=SESSION_DIR,
                    headless=HEADLESS,
                    args=BROWSER_ARGS,
                    locale="nl-BE",
                    viewport={"width": 1280, "height": 900},
                )
                inject_saved_cookie(context, domain)
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(f"https://www.{domain}/items/new", wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(1500)
                accept_cookies_if_present(page)

                if "/member/login" in page.url or "/signup" in page.url:
                    context.close()
                    return {
                        "success": False,
                        "error": "Je Vinted sessie-sleutel is verlopen. Koppel even een verse access_token_web."
                    }

                # 1. Foto's uploaden
                file_input = page.locator("input[type='file']").first
                file_input.set_input_files(temp_files)
                page.wait_for_timeout(3000)

                # 2. Titel & Beschrijving
                page.locator("input[name='title'], #title").first.fill(title)
                page.locator("textarea[name='description'], #description").first.fill(description)

                # 3. Categorie (Ruilkaarten)
                category_field = page.locator("input[name='category'], #category").first
                if category_field.is_visible():
                    category_field.click()
                    page.wait_for_timeout(700)
                    page.keyboard.type("Ruilkaarten", delay=45)
                    page.wait_for_timeout(1100)
                    cat_option = page.locator("[role='option'], [data-testid*='category']").first
                    if cat_option.is_visible():
                        cat_option.click()
                        page.wait_for_timeout(500)

                # 4. Merk (Pokémon)
                brand_field = page.locator("input[name='brand'], #brand").first
                if brand_field.is_visible():
                    brand_field.click()
                    page.wait_for_timeout(500)
                    page.keyboard.type("Pokémon", delay=45)
                    page.wait_for_timeout(1100)
                    brand_opt = page.locator("[role='option']").first
                    if brand_opt.is_visible():
                        brand_opt.click()
                        page.wait_for_timeout(500)

                # 5. Staat
                status_field = page.locator("input[name='status'], #status").first
                if status_field.is_visible():
                    status_field.click()
                    page.wait_for_timeout(600)
                    cond_opt = page.get_by_text(condition, exact=False).first
                    if cond_opt.is_visible():
                        cond_opt.click()
                        page.wait_for_timeout(500)

                # 6. Prijs
                page.locator("input[name='price'], #price").first.fill(price)
                page.wait_for_timeout(400)

                # 7. Klein pakketformaat
                small_pkg = page.get_by_text("Klein", exact=True).first
                if small_pkg.is_visible():
                    small_pkg.click()
                    page.wait_for_timeout(300)

                # 8. Publiceren
                submit_btn = page.locator("button[type='submit'], button:has-text('Uploaden')").last
                submit_btn.click()

                page.wait_for_url(f"**/{domain}/items/**", timeout=30000)
                live_url = page.url
                context.close()

                print(f"[Vinted Bridge] GELUKT! Live op: {live_url}")
                return {"success": True, "itemUrl": live_url}

        except Exception as e:
            print(f"[Vinted Bridge] Fout: {e}")
            return {"success": False, "error": f"Automatische upload fout: {str(e)}"}
        finally:
            for path in temp_files:
                if os.path.exists(path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass


class VintedBridgeHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send_json(self, status_code: int, data: dict):
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode("utf-8"))

    def do_OPTIONS(self):
        self._send_json(200, {"ok": True})

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/status":
            params = parse_qs(parsed.query)
            domain = params.get("domain", ["vinted.be"])[0]
            logged_in = is_user_logged_in(domain)
            self._send_json(200, {
                "online": True,
                "loggedIn": logged_in,
                "domain": domain,
                "tunnelUrl": TUNNEL_URL,
            })
        else:
            self._send_json(200, {"status": "PokéScan Vinted Bridge actief"})

    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        raw_body = self.rfile.read(content_length).decode("utf-8") if content_length > 0 else "{}"
        payload = json.loads(raw_body)

        if self.path == "/login":
            result = open_one_time_login(payload.get("domain", "vinted.be"))
            self._send_json(200, result)
        elif self.path == "/set-token":
            token = payload.get("token", "").strip()
            domain = payload.get("domain", "vinted.be")
            if not token:
                self._send_json(400, {"success": False, "error": "Geen geldige sleutel ontvangen."})
            else:
                save_session_token(domain, token)
                self._send_json(200, {"success": True})
        elif self.path == "/publish":
            result = publish_card_to_vinted(payload)
            self._send_json(200 if result.get("success") else 400, result)
        else:
            self._send_json(404, {"error": "Onbekend eindpunt"})


if __name__ == "__main__":
    is_cloud = bool(os.environ.get("RENDER") or os.environ.get("SPACE_ID") or PORT != 5050)
    print(f"PokéScan & Vinted Bridge gestart op poort {PORT}")
    if not is_cloud:
        threading.Thread(target=start_https_tunnel, daemon=True).start()
    server = HTTPServer(("0.0.0.0", PORT), VintedBridgeHandler)
    server.serve_forever()
