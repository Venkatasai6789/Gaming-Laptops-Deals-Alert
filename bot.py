"""
Gaming Laptop Deal Monitor Bot (Overhauled)
===========================================
Monitors gaminglaptop.deals for multiple countries dynamically,
filters by your preferences (price in INR, brands, and models),
and sends alerts to WhatsApp (CallMeBot) and Telegram.

Premium features:
- Interactive Settings Dashboard via inline keyboards.
- Multithreaded parallel scraping for near-instant response.
- Dynamic brand/model detection parsed from live deals.
- Notification toggling (Active/Muted) and silent controls.
- Active/Muted channel controls (toggle WA and Telegram independently).
- Minimum discount threshold percentage filter.
- Inline "🛒 Buy Now" button for Telegram deal alerts.
- Live currency rates info (/rates) and discount digests (/bestdeals).
- Real-time performance metrics (uptime, check times, duration).
"""

import os
import json
import time
import logging
import requests
from curl_cffi import requests as curl_requests
import schedule
import hmac
import sys
import re
import html
import concurrent.futures
import threading
import hashlib
from datetime import datetime
from flask import Flask, request, jsonify, redirect

# ─────────────────────────────────────────────
# Character Encoding & Logging Configuration
# ─────────────────────────────────────────────
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except AttributeError:
        pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()]
)
log = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# Configuration and Ephemeral Safety
# ─────────────────────────────────────────────
CONFIG_FILE = "config.json"
CONFIG = {}
CONFIG_LOCK = threading.Lock()
SCRAPER_RUNNING_LOCK = threading.Lock()
CONFIG_MESSAGE_ID = None
CONFIG_SYNCED_WITH_TELEGRAM = False


DEFAULT_CONFIG = {
    "whatsapp_number": "+91XXXXXXXXXX",
    "callmebot_apikey": "YOUR_APIKEY_HERE",
    "telegram_token": "YOUR_TELEGRAM_BOT_TOKEN_HERE",
    "telegram_chat_id": "YOUR_TELEGRAM_CHAT_ID_HERE",
    "telegram_user_id": "",
    "cron_token": "fallback_cron_token_123",
    "app_url": "",
    
    "inr_min": 100000,          # Min price in INR
    "inr_max": 150000,          # Max price in INR
    "brands": ["ASUS", "Lenovo", "Acer"],
    "models": ["Predator", "Legion", "Zephyrus"],
    "countries": ["USA", "India"],
    "check_interval_minutes": 60,
    "notified_deals": [],
    
    # Premium Toggles
    "notifications_enabled": True,
    "min_discount_pct": 0,      # E.g. 10 for 10%
    "channel_whatsapp": True,
    "channel_telegram": True
}

# Real-time metrics
SCRAPER_STATS = {
    "last_check_time": None,
    "last_check_duration": 0.0,
    "uptime_start": time.time(),
    "last_check_count": 0
}

# Static Fallbacks for Dynamic Menus
FALLBACK_BRANDS = ["Acer", "ASUS", "Dell", "Gigabyte", "HP", "Lenovo", "MSI", "Razer", "Samsung"]
FALLBACK_MODELS = [
    "Alienware", "Blade", "Cyborg", "Flow", "G15", "G16", "Helios", "IdeaPad", "Inspiron",
    "Katana", "Legion", "LOQ", "Nitro", "Omen", "Predator", "Pulse", "Raider", "ROG",
    "Stealth", "Strix", "Sword", "TUF", "Vector", "Victus", "Zephyrus"
]

DYNAMIC_BRANDS = FALLBACK_BRANDS.copy()
DYNAMIC_MODELS = FALLBACK_MODELS.copy()


def load_env_file():
    """Load key-value pairs from .env file directly into os.environ."""
    if os.path.exists(".env"):
        try:
            with open(".env", "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "=" in line:
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip('"').strip("'")
                        os.environ[k] = v
            log.info(".env file loaded successfully.")
        except Exception as e:
            log.error(f"Error loading .env file: {e}")


def load_config():
    """Load config from config.json, merge with defaults, prioritize env vars. Thread-safe."""
    global CONFIG, CONFIG_MESSAGE_ID, CONFIG_SYNCED_WITH_TELEGRAM
    load_env_file()
    
    loaded_config = {}
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                loaded_config = json.load(f)
        except Exception as e:
            log.error(f"Error loading {CONFIG_FILE}: {e}")
            loaded_config = DEFAULT_CONFIG.copy()
    else:
        loaded_config = DEFAULT_CONFIG.copy()
        
    with CONFIG_LOCK:
        CONFIG = loaded_config
        # Merge default keys if they don't exist
        for k, v in DEFAULT_CONFIG.items():
            if k not in CONFIG:
                CONFIG[k] = v

        # Env overrides (highly recommended for deployment secrets)
        env_keys = {
            "WHATSAPP_NUMBER": "whatsapp_number",
            "CALLMEBOT_APIKEY": "callmebot_apikey",
            "TELEGRAM_TOKEN": "telegram_token",
            "TELEGRAM_CHAT_ID": "telegram_chat_id",
            "TELEGRAM_USER_ID": "telegram_user_id",
            "CRON_TOKEN": "cron_token",
            "APP_URL": "app_url",
        }
        for env, conf in env_keys.items():
            val = os.environ.get(env)
            if val:
                CONFIG[conf] = val
                log.info(f"Loaded config override from environment: {env}")
                
        # Generate secure cron token if default or empty
        cron_token = CONFIG.get("cron_token")
        if not cron_token or cron_token in ["fallback_cron_token_123", "YOUR_CRON_TOKEN_HERE"]:
            import secrets
            new_token = secrets.token_hex(16)
            CONFIG["cron_token"] = new_token
            log.info(f"Generated secure ephemeral CRON_TOKEN for this session: {new_token}")

    # Fetch from Telegram pinned message and merge
    token = CONFIG.get("telegram_token")
    chat_id = CONFIG.get("telegram_chat_id")
    if token and chat_id and "YOUR_TELEGRAM" not in str(token) and "YOUR_TELEGRAM" not in str(chat_id):
        try:
            url = f"https://api.telegram.org/bot{token}/getChat?chat_id={chat_id}"
            r = requests.get(url, timeout=10)
            if r.status_code == 200:
                res = r.json()
                if res.get("ok"):
                    pinned = res.get("result", {}).get("pinned_message")
                    if pinned:
                        text = pinned.get("text") or ""
                        if text.startswith("⚙️ [BOTCONFIG_STATE]"):
                            json_str = text.replace("⚙️ [BOTCONFIG_STATE]", "").strip()
                            try:
                                pinned_config = json.loads(json_str)
                                with CONFIG_LOCK:
                                    for k, v in pinned_config.items():
                                        CONFIG[k] = v
                                CONFIG_MESSAGE_ID = pinned.get("message_id")
                                log.info(f"Loaded config from Telegram pinned message (ID: {CONFIG_MESSAGE_ID}).")
                            except Exception as ex:
                                log.error(f"Error parsing JSON from Telegram pinned message: {ex}")
                    else:
                        log.info("No pinned configuration message found in Telegram chat. A new one will be created on next save.")
                    CONFIG_SYNCED_WITH_TELEGRAM = True
                else:
                    log.error(f"Telegram getChat API returned failure: {res}")
            else:
                log.error(f"Telegram getChat API returned non-200 code: {r.status_code} ({r.text})")
        except Exception as e:
            log.error(f"Error fetching Telegram pinned message: {e}")
    else:
        # If Telegram is not configured, we are synced by default
        CONFIG_SYNCED_WITH_TELEGRAM = True



def save_config():
    """Save config.json back to disk without exposing sensitive keys. Thread-safe."""
    global CONFIG_MESSAGE_ID, CONFIG_SYNCED_WITH_TELEGRAM
    try:
        clean_config = {}
        with CONFIG_LOCK:
            clean_config = CONFIG.copy()
            
        # Keys to exclude from config.json (keep in memory and load from env/defaults)
        sensitive_keys = [
            "telegram_token",
            "telegram_chat_id",
            "telegram_user_id",
            "whatsapp_number",
            "callmebot_apikey",
            "cron_token",
            "app_url"
        ]
        for key in sensitive_keys:
            if key in clean_config:
                del clean_config[key]
                
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(clean_config, f, indent=2)
        log.info("Configuration saved successfully (sensitive keys excluded).")
        
        # Check if we are synced with Telegram config state
        if not CONFIG_SYNCED_WITH_TELEGRAM:
            log.warning("Not synced with Telegram config yet. Attempting to fetch pinned config before saving...")
            token = CONFIG.get("telegram_token")
            chat_id = CONFIG.get("telegram_chat_id")
            if token and chat_id and "YOUR_TELEGRAM" not in str(token) and "YOUR_TELEGRAM" not in str(chat_id):
                try:
                    url = f"https://api.telegram.org/bot{token}/getChat?chat_id={chat_id}"
                    r = requests.get(url, timeout=10)
                    if r.status_code == 200:
                        res = r.json()
                        if res.get("ok"):
                            pinned = res.get("result", {}).get("pinned_message")
                            if pinned:
                                text = pinned.get("text") or ""
                                if text.startswith("⚙️ [BOTCONFIG_STATE]"):
                                    json_str = text.replace("⚙️ [BOTCONFIG_STATE]", "").strip()
                                    try:
                                        pinned_config = json.loads(json_str)
                                        with CONFIG_LOCK:
                                            # Merge pinned config keys if they are not already in CONFIG
                                            for k, v in pinned_config.items():
                                                if k not in CONFIG:
                                                    CONFIG[k] = v
                                                    clean_config[k] = v
                                        CONFIG_MESSAGE_ID = pinned.get("message_id")
                                        log.info(f"Dynamically recovered config from Telegram pinned message (ID: {CONFIG_MESSAGE_ID}).")
                                    except Exception as ex:
                                        log.error(f"Error parsing JSON from Telegram pinned message: {ex}")
                            CONFIG_SYNCED_WITH_TELEGRAM = True
                        else:
                            log.warning("getChat API failed. Postponing save to Telegram to prevent config loss.")
                            return
                    else:
                        log.warning(f"getChat API returned {r.status_code}. Postponing save to Telegram.")
                        return
                except Exception as ex:
                    log.error(f"Failed to fetch pinned config in save_config: {ex}. Postponing save to Telegram.")
                    return
            else:
                CONFIG_SYNCED_WITH_TELEGRAM = True

        # Now save to Telegram pinned message
        token = CONFIG.get("telegram_token")
        chat_id = CONFIG.get("telegram_chat_id")
        
        if token and chat_id and "YOUR_TELEGRAM" not in str(token) and "YOUR_TELEGRAM" not in str(chat_id):
            message_text = f"⚙️ [BOTCONFIG_STATE]\n{json.dumps(clean_config, indent=2)}"
            
            if CONFIG_MESSAGE_ID:
                # Edit existing message
                url = f"https://api.telegram.org/bot{token}/editMessageText"
                payload = {
                    "chat_id": chat_id,
                    "message_id": CONFIG_MESSAGE_ID,
                    "text": message_text
                }
                try:
                    r = requests.post(url, json=payload, timeout=10)
                    if r.status_code == 200 and r.json().get("ok"):
                        log.info(f"Telegram pinned message (ID: {CONFIG_MESSAGE_ID}) edited successfully.")
                    else:
                        log.warning(f"Failed to edit Telegram pinned message (status: {r.status_code}): {r.text}. Retrying by sending a new message.")
                        CONFIG_MESSAGE_ID = None  # Reset to send a new message
                except Exception as ex:
                    log.error(f"Error editing Telegram config message: {ex}")
                    CONFIG_MESSAGE_ID = None
            
            if not CONFIG_MESSAGE_ID:
                # Send new message
                url = f"https://api.telegram.org/bot{token}/sendMessage"
                payload = {
                    "chat_id": chat_id,
                    "text": message_text
                }
                try:
                    r = requests.post(url, json=payload, timeout=10)
                    if r.status_code == 200 and r.json().get("ok"):
                        new_msg_id = r.json().get("result", {}).get("message_id")
                        CONFIG_MESSAGE_ID = new_msg_id
                        log.info(f"Sent new config message to Telegram (ID: {new_msg_id}).")
                        
                        # Pin the message
                        pin_url = f"https://api.telegram.org/bot{token}/pinChatMessage"
                        pin_payload = {
                            "chat_id": chat_id,
                            "message_id": new_msg_id,
                            "disable_notification": True
                        }
                        pin_r = requests.post(pin_url, json=pin_payload, timeout=10)
                        if pin_r.status_code == 200 and pin_r.json().get("ok"):
                            log.info(f"Pinned config message (ID: {new_msg_id}) successfully.")
                        else:
                            log.error(f"Failed to pin config message: {pin_r.text}")
                    else:
                        log.error(f"Failed to send config message to Telegram: {r.text}")
                except Exception as ex:
                    log.error(f"Error sending new config message: {ex}")

    except Exception as e:
        log.warning(f"Could not save config to file (normal in ephemeral environments): {e}")


def clear_notified_deals():
    """Clears the notified deals cache. Thread-safe."""
    with CONFIG_LOCK:
        CONFIG["notified_deals"] = []
    save_config()
    log.info("Midnight notified deals cache cleared successfully.")


# Initialize Config
load_config()

# ─────────────────────────────────────────────
# Live Exchange Rates (ExchangeRate-API)
# ─────────────────────────────────────────────
EXCHANGE_CACHE = {"rates": None, "fetched_at": 0}


def get_exchange_rates() -> dict:
    """Fetch live exchange rates relative to USD. Cache for 1 hour."""
    now = time.time()
    if EXCHANGE_CACHE["rates"] and (now - EXCHANGE_CACHE["fetched_at"]) < 3600:
        return EXCHANGE_CACHE["rates"]
    try:
        r = requests.get("https://api.exchangerate-api.com/v4/latest/USD", timeout=10)
        rates = r.json().get("rates", {})
        if "INR" in rates:
            EXCHANGE_CACHE["rates"] = rates
            EXCHANGE_CACHE["fetched_at"] = now
            log.info("Live currency exchange rates updated.")
            return rates
    except Exception as e:
        log.error(f"Currency rates fetch failed: {e}")
    
    # Static fallbacks if API fails
    return {"USD": 1.0, "INR": 95.18, "CAD": 1.40, "GBP": 0.745, "EUR": 0.863, "AUD": 1.42}


def convert_to_inr(val: float, from_currency: str, rates: dict) -> float:
    """Convert any currency amount to INR dynamically using the rates dictionary."""
    if from_currency == "INR":
        return val
    usd_val = val / rates.get(from_currency, 1.0) if from_currency != "USD" else val
    return usd_val * rates.get("INR", 95.18)


# ─────────────────────────────────────────────
# Country Mapping & Details
# ─────────────────────────────────────────────
COUNTRY_URLS = {
    "USA":       "https://gaminglaptop.deals/united-states/",
    "India":     "https://gaminglaptop.deals/india/",
    "UK":        "https://gaminglaptop.deals/united-kingdom/",
    "Canada":    "https://gaminglaptop.deals/canada/",
    "Australia": "https://gaminglaptop.deals/australia/",
    "Germany":   "https://gaminglaptop.deals/germany/",
}

COUNTRY_CURRENCIES = {
    "USA": "USD",
    "India": "INR",
    "UK": "GBP",
    "Canada": "CAD",
    "Australia": "AUD",
    "Germany": "EUR"
}

CURRENCY_SYMBOLS = {
    "USD": "$",
    "INR": "\u20b9",
    "GBP": "\u00a3",
    "CAD": "CA$",
    "AUD": "A$",
    "EUR": "\u20ac"
}

FALLBACK_TABLE_IDS = {
    "USA": 5,
    "India": 595,
    "UK": 544,
    "Canada": 472,
    "Australia": 530,
    "Germany": 594
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}

# ─────────────────────────────────────────────
# Dynamic Scraper Engine
# ─────────────────────────────────────────────
def scrape_table_meta(country: str) -> tuple[int, str]:
    """Fetch the page HTML dynamically to parse the Ninja Table ID and public nonce."""
    url = COUNTRY_URLS.get(country)
    if not url:
        return None, None
    try:
        r = curl_requests.get(url, headers=HEADERS, impersonate="chrome", timeout=15)
        if r.status_code == 200:
            html_text = r.text
            table_match = re.search(r'\"table_id\":\"(\d+)\"', html_text)
            nonce_match = re.search(r'\"ninja_table_public_nonce\":\"([a-f0-9]+)\"', html_text)
            
            table_id = int(table_match.group(1)) if table_match else None
            nonce = nonce_match.group(1) if nonce_match else None
            return table_id, nonce
    except Exception as e:
        log.error(f"Error parsing page metadata for {country}: {e}")
    return None, None


def scrape_deals(country: str, table_id: int) -> list[dict]:
    """Fetch structured JSON deals data directly from the Ninja Tables public AJAX API."""
    ajax_url = "https://gaminglaptop.deals/wp-admin/admin-ajax.php"
    params = {
        "action": "wp_ajax_ninja_tables_public_action",
        "table_id": table_id,
        "target_action": "get-all-data"
    }
    try:
        r = curl_requests.get(ajax_url, params=params, headers=HEADERS, impersonate="chrome", timeout=20)
        if r.status_code == 200:
            raw_data = r.json()
            deals = []
            for item in raw_data:
                val = item.get("value", {})
                if not val:
                    continue
                
                # Pricing
                sale_str = val.get("sale_price", "0")
                normal_str = val.get("normal_price", "0")
                sale_price = float(sale_str.replace(",", "")) if sale_str else 0.0
                normal_price = float(normal_str.replace(",", "")) if normal_str else 0.0
                
                # Specs combination
                specs = []
                for field in ["cpu", "gpu", "memory", "screen", "storage"]:
                    spec_val = val.get(field)
                    if spec_val:
                        specs.append(spec_val)
                specs_str = " | ".join(specs)
                
                # Image extraction
                img_data = val.get("laptop_image")
                image_url = ""
                if isinstance(img_data, dict):
                    image_url = img_data.get("image_full") or img_data.get("image_thumb") or ""
                elif isinstance(img_data, str):
                    image_url = img_data
                
                deals.append({
                    "name": val.get("laptop_name", ""),
                    "specs": specs_str,
                    "price_value": sale_price,
                    "normal_price": normal_price,
                    "link": val.get("deal_url", ""),
                    "image_url": image_url,
                    "retailer": val.get("store_retailer", ""),
                    "country": country
                })
            log.info(f"Scraped {len(deals)} deals for {country}")
            return deals
        else:
            log.error(f"Failed to fetch AJAX data for {country} (ID: {table_id}): {r.status_code}")
    except Exception as e:
        log.error(f"Error scraping deals for {country} (ID: {table_id}): {e}")
    return []


def scrape_country_deals_worker(country: str) -> list[dict]:
    """Scrape deals for a single country (used for thread execution)."""
    table_id, _ = scrape_table_meta(country)
    if not table_id:
        table_id = FALLBACK_TABLE_IDS.get(country)
    if not table_id:
        return []
    return scrape_deals(country, table_id)


def update_dynamic_brands_and_models():
    """Scrape all countries concurrently to extract unique brands and models from live deals."""
    global DYNAMIC_BRANDS, DYNAMIC_MODELS
    log.info("Refreshing dynamic brands and models lists...")
    all_countries = list(COUNTRY_URLS.keys())
    
    scraped_names = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(all_countries)) as executor:
        futures = {executor.submit(scrape_country_deals_worker, c): c for c in all_countries}
        for future in concurrent.futures.as_completed(futures):
            c = futures[future]
            try:
                deals = future.result()
                for d in deals:
                    if d.get("name"):
                        scraped_names.append(d["name"])
            except Exception as e:
                log.error(f"Error scraping {c} for dynamic metadata: {e}")
                
    if not scraped_names:
        log.warning("No deals scraped for metadata. Keeping fallback/current lists.")
        return

    known_brands = {"asus", "lenovo", "acer", "hp", "msi", "gigabyte", "razer", "samsung", "dell", "medion"}
    known_models = {
        "zephyrus", "strix", "rog", "tuf", "flow",
        "legion", "loq", "ideapad",
        "predator", "helios", "nitro", "triton",
        "omen", "victus", "pavilion",
        "stealth", "raider", "katana", "cyborg", "pulse", "sword", "vector", "leopard", "thin", "titan",
        "blade",
        "alienware", "g15", "g16", "inspiron"
    }
    known_model_mappings = {
        "loq": "LOQ",
        "tuf": "TUF",
        "rog": "ROG",
        "g15": "G15",
        "g16": "G16",
        "msi": "MSI"
    }

    brands = set()
    models = set()
    
    for name in scraped_names:
        words = [w.strip("(),.[]").lower() for w in name.split()]
        if not words:
            continue
            
        # Detect brand
        first_word = words[0]
        detected_brand = None
        for kb in known_brands:
            if kb in words:
                detected_brand = kb
                break
        if detected_brand:
            brands.add(detected_brand.upper())
        else:
            brands.add(first_word.upper())
            
        # Detect model
        for word in words:
            if word in known_models:
                mapped = known_model_mappings.get(word, word.capitalize())
                models.add(mapped)

    brand_mappings = {
        "ASUS": "ASUS", "LENOVO": "Lenovo", "ACER": "Acer", "HP": "HP", "MSI": "MSI",
        "GIGABYTE": "Gigabyte", "RAZER": "Razer", "SAMSUNG": "Samsung", "DELL": "Dell", "MEDION": "Medion"
    }
    
    DYNAMIC_BRANDS = sorted(list({brand_mappings.get(b, b.capitalize()) for b in brands}))
    DYNAMIC_MODELS = sorted(list(models))
    log.info(f"Dynamic Metadata Refreshed. Brands: {len(DYNAMIC_BRANDS)}, Models: {len(DYNAMIC_MODELS)}")


def start_dynamic_metadata_loop():
    """Start daemon to refresh dynamically parsed brand/model lists every 24 hours."""
    import threading
    def loop():
        time.sleep(5)
        while True:
            try:
                update_dynamic_brands_and_models()
            except Exception as e:
                log.error(f"Error in dynamic metadata daemon: {e}")
            time.sleep(24 * 3600)
    t = threading.Thread(target=loop, daemon=True)
    t.start()


def get_deal_hash(deal: dict) -> str:
    """Generate a 12-character MD5 hash of a deal for normalization/de-duplication."""
    name = str(deal.get("name") or "").lower().strip()
    country = str(deal.get("country") or "").lower().strip()
    price_val = deal.get("price_value") or 0.0
    price_str = f"{float(price_val):.2f}"
    
    data_str = f"{name}||{country}||{price_str}"
    return hashlib.md5(data_str.encode('utf-8')).hexdigest()[:12]


# ─────────────────────────────────────────────
# Filter Engine
# ─────────────────────────────────────────────
def matches_filters_local(deal: dict, rates: dict, inr_min: int, inr_max: int, brands: list, models: list) -> bool:
    """Helper to check filters using snapshot copies to avoid concurrent modification issues."""
    name_lower = deal["name"].lower()
    
    # 1. Brand Filter
    allowed_brands = [b.lower() for b in brands if b]
    if allowed_brands:
        if not any(b in name_lower for b in allowed_brands):
            return False
            
    # 2. Model Filter
    allowed_models = [m.lower() for m in models if m]
    if allowed_models:
        if not any(m in name_lower for m in allowed_models):
            return False
            
    # 3. Price Filter
    currency = COUNTRY_CURRENCIES.get(deal["country"], "USD")
    inr_price = convert_to_inr(deal["price_value"], currency, rates)
    
    if inr_price < inr_min or inr_price > inr_max:
        return False
        
    return True


def matches_filters(deal: dict, rates: dict) -> bool:
    """Check filters using CONFIG snapshot. Thread-safe."""
    with CONFIG_LOCK:
        inr_min = int(CONFIG.get("inr_min") or 0)
        inr_max = int(CONFIG.get("inr_max") or 10000000)
        brands = CONFIG.get("brands", []).copy()
        models = CONFIG.get("models", []).copy()
    return matches_filters_local(deal, rates, inr_min, inr_max, brands, models)


def format_inr_price(val: int) -> str:
    """Format integers into user-friendly Lakh strings to avoid zero confusion."""
    if val is None:
        return "₹0"
    val = int(val)
    if val == 0:
        return "₹0"
    if val >= 10000000:
        return "Unlimited"
    if val >= 100000:
        lakhs = val / 100000
        if lakhs == int(lakhs):
            return f"₹{int(lakhs)}.0 Lakh"
        else:
            return f"₹{lakhs:.1f} Lakhs"
    return f"₹{val:,}"


# ─────────────────────────────────────────────
# WhatsApp Alerts (CallMeBot)
# ─────────────────────────────────────────────
def format_whatsapp_message(deal: dict, inr_price: float, rates: dict) -> str:
    """Format deal as plain text. Appends image URL at the end to trigger link previews."""
    currency = COUNTRY_CURRENCIES.get(deal["country"], "USD")
    symbol = CURRENCY_SYMBOLS.get(currency, "$")
    
    rate_str = ""
    if currency != "INR":
        rate_val = rates.get("INR", 95.18) / rates.get(currency, 1.0)
        rate_str = f" (Rate: 1 {currency} = \u20b9{rate_val:.2f})"
        
    price_str = f"{symbol}{deal['price_value']:,.2f}"
    retail_str = f" (Retail: {symbol}{deal['normal_price']:,.2f})" if deal['normal_price'] > 0 else ""
    
    disc_part = f" [-{deal['discount_pct']}% OFF]" if deal.get("discount_pct", 0) > 0 else ""
    
    msg = (
        f"\u23fa *GAMING LAPTOP DEAL ALERT!*{disc_part} \u23fa\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"\U0001f5a5️ *{deal['name']}*\n"
        f"\U0001f30e Country: {deal['country']}\n"
        f"\U0001f4cb Specs: {deal['specs']}\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"\U0001f4b0 Price: {price_str}{retail_str}\n"
        f"\U0001f1ee\U0001f1f3 Converted Price: \u20b9{inr_price:,.0f}{rate_str}\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"\U0001f517 Deal Link: {deal['link']}\n"
    )
    if deal['image_url']:
        msg += f"\U0001f5bc️ Image Link: {deal['image_url']}\n"
    return msg


def send_whatsapp(message: str):
    """Send text notifications using CallMeBot."""
    number = CONFIG.get("whatsapp_number")
    apikey = CONFIG.get("callmebot_apikey")
    if not number or not apikey or "YOUR_APIKEY_HERE" in apikey or "XX" in number:
        return
    
    number_str = str(number).replace("+", "").replace(" ", "")
    url = "https://api.callmebot.com/whatsapp.php"
    params = {
        "phone": number_str,
        "text": message,
        "apikey": apikey
    }
    try:
        r = requests.get(url, params=params, timeout=15)
        if r.status_code == 200:
            log.info("WhatsApp notification sent ✅")
        else:
            log.error(f"WhatsApp send failed: {r.status_code} {r.text}")
    except Exception as e:
        log.error(f"WhatsApp request error: {e}")


# ─────────────────────────────────────────────
# Telegram Alerts & Polling
# ─────────────────────────────────────────────
def format_telegram_caption_html(deal: dict, inr_price: float, rates: dict) -> str:
    """Format rich Telegram alert using safe HTML tags to bypass markdown syntax breaks."""
    currency = COUNTRY_CURRENCIES.get(deal["country"], "USD")
    symbol = CURRENCY_SYMBOLS.get(currency, "$")
    
    rate_str = ""
    if currency != "INR":
        rate_val = rates.get("INR", 95.18) / rates.get(currency, 1.0)
        rate_str = f" (Rate: 1 {currency} = \u20b9{rate_val:.2f})"
        
    price_str = f"{symbol}{deal['price_value']:,.2f}"
    retail_str = f" (Retail: {symbol}{deal['normal_price']:,.2f})" if deal['normal_price'] > 0 else ""
    
    disc_part = f" [<b>-{deal['discount_pct']}% OFF</b>]" if deal.get("discount_pct", 0) > 0 else ""
    
    name_esc = html.escape(deal['name'])
    specs_esc = html.escape(deal['specs'])
    
    caption = (
        f"🎮 <b>GAMING LAPTOP DEAL ALERT!</b>{disc_part} 🎮\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🖥️ <b>{name_esc}</b>\n"
        f"🌍 Country: {deal['country']}\n"
        f"📋 Specs: {specs_esc}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 Price: {price_str}{retail_str}\n"
        f"🇮🇳 Converted Price: \u20b9{inr_price:,.0f}{rate_str}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🛒 <i>Click the button below to buy the laptop!</i>"
    )
    return caption


def send_telegram_text(msg: str, chat_id=None, reply_markup=None):
    """Send basic text alert to Telegram with optional reply markup."""
    token = CONFIG.get("telegram_token")
    target_chat = chat_id or CONFIG.get("telegram_chat_id")
    if not token or not target_chat or "YOUR_TELEGRAM" in token:
        return
    
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": target_chat,
        "text": msg,
        "parse_mode": "HTML"
    }
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup) if isinstance(reply_markup, dict) else reply_markup
        
    try:
        r = requests.post(url, json=payload, timeout=10)
        if r.status_code != 200:
            log.error(f"Telegram text send failed: {r.status_code} {r.text}")
    except Exception as e:
        log.error(f"Telegram text request error: {e}")


def send_telegram_photo(caption: str, photo_url: str, deal_url: str = None):
    """Send rich photo notifications with HTML caption and optional Buy Now button."""
    token = CONFIG.get("telegram_token")
    target_chat = CONFIG.get("telegram_chat_id")
    if not token or not target_chat or "YOUR_TELEGRAM" in token:
        return
        
    reply_markup = None
    if deal_url:
        reply_markup = {
            "inline_keyboard": [
                [
                    {"text": "🛒 Buy Now", "url": deal_url}
                ]
            ]
        }
        
    if not photo_url:
        send_telegram_text(caption, reply_markup=reply_markup)
        return
        
    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    payload = {
        "chat_id": target_chat,
        "photo": photo_url,
        "caption": caption,
        "parse_mode": "HTML"
    }
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
        
    try:
        r = requests.post(url, json=payload, timeout=15)
        if r.status_code == 200:
            log.info("Telegram photo alert sent ✅")
        else:
            log.warning(f"Telegram photo send failed ({r.status_code}), falling back to text-only.")
            send_telegram_text(caption, reply_markup=reply_markup)
    except Exception as e:
        log.error(f"Telegram photo request error: {e}, falling back to text-only.")
        send_telegram_text(caption, reply_markup=reply_markup)


def answer_callback_query(callback_query_id: str, text: str = None, show_alert: bool = False):
    """Acknowledge receipt of a callback query to stop loading states."""
    token = CONFIG.get("telegram_token")
    if not token or "YOUR_TELEGRAM" in token:
        return
    url = f"https://api.telegram.org/bot{token}/answerCallbackQuery"
    payload = {"callback_query_id": callback_query_id}
    if text:
        payload["text"] = text
        payload["show_alert"] = show_alert
    try:
        requests.post(url, json=payload, timeout=5)
    except Exception as e:
        log.error(f"Error answering callback query: {e}")


def edit_telegram_message(chat_id: int, message_id: int, text: str, reply_markup: dict = None):
    """Edit the text and keyboard of an existing Telegram message in-place."""
    token = CONFIG.get("telegram_token")
    if not token or "YOUR_TELEGRAM" in token:
        return
    url = f"https://api.telegram.org/bot{token}/editMessageText"
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML"
    }
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    try:
        r = requests.post(url, json=payload, timeout=10)
        if r.status_code != 200:
            log.error(f"Telegram edit message failed: {r.status_code} {r.text}")
    except Exception as e:
        log.error(f"Telegram edit message request error: {e}")


# ─────────────────────────────────────────────
# Inline Keyboards UI Builders
# ─────────────────────────────────────────────
def get_main_config_markup() -> dict:
    status = "🔔 Alerts: Active" if CONFIG.get("notifications_enabled", True) else "🔕 Alerts: Muted"
    wa = "✅ WhatsApp" if CONFIG.get("channel_whatsapp", True) else "❌ WhatsApp"
    tg = "✅ Telegram" if CONFIG.get("channel_telegram", True) else "❌ Telegram"
    
    keyboard = [
        [
            {"text": "🌍 Countries", "callback_data": "menu_countries"},
            {"text": "💰 Price Range", "callback_data": "menu_price"}
        ],
        [
            {"text": "🏷️ Brands", "callback_data": "menu_brands"},
            {"text": "🖥️ Models", "callback_data": "menu_models"}
        ],
        [
            {"text": "📉 Discount Filter", "callback_data": "menu_discount"},
            {"text": "⏱️ Check Interval", "callback_data": "menu_interval"}
        ],
        [
            {"text": status, "callback_data": "toggle_alerts"}
        ],
        [
            {"text": wa, "callback_data": "toggle_chan_wa"},
            {"text": tg, "callback_data": "toggle_chan_tg"}
        ],
        [
            {"text": "🧹 Clear Cache Only", "callback_data": "action_clear_cache"},
            {"text": "🔄 Reset All Filters", "callback_data": "action_reset"}
        ],
        [
            {"text": "🔍 Check For Deals Now", "callback_data": "action_check"}
        ]
    ]
    return {"inline_keyboard": keyboard}


def get_countries_markup() -> dict:
    monitored = CONFIG.get("countries", [])
    is_all = "all" in [c.lower() for c in monitored]
    
    keyboard = []
    available = list(COUNTRY_URLS.keys())
    
    row = []
    for country in available:
        selected = is_all or country in monitored
        status_icon = "✅" if selected else "❌"
        row.append({"text": f"{status_icon} {country}", "callback_data": f"toggle_country:{country}"})
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
        
    keyboard.append([
        {"text": "✅ Select All", "callback_data": "countries_all"},
        {"text": "❌ Clear All", "callback_data": "countries_clear"}
    ])
    keyboard.append([
        {"text": "🔙 Back to Menu", "callback_data": "menu_main"}
    ])
    return {"inline_keyboard": keyboard}


def get_brands_markup() -> dict:
    selected_brands = CONFIG.get("brands", [])
    keyboard = []
    
    row = []
    for brand in DYNAMIC_BRANDS:
        selected = brand in selected_brands
        status_icon = "✅" if selected else "❌"
        row.append({"text": f"{status_icon} {brand}", "callback_data": f"toggle_brand:{brand}"})
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
        
    keyboard.append([
        {"text": "❌ Clear Brand Filters (All Brands)", "callback_data": "brands_clear"}
    ])
    keyboard.append([
        {"text": "🔙 Back to Menu", "callback_data": "menu_main"}
    ])
    return {"inline_keyboard": keyboard}


def get_models_markup() -> dict:
    selected_models = CONFIG.get("models", [])
    keyboard = []
    
    row = []
    for model in DYNAMIC_MODELS:
        selected = model in selected_models
        status_icon = "✅" if selected else "❌"
        row.append({"text": f"{status_icon} {model}", "callback_data": f"toggle_model:{model}"})
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
        
    keyboard.append([
        {"text": "❌ Clear Model Filters (All Models)", "callback_data": "models_clear"}
    ])
    keyboard.append([
        {"text": "🔙 Back to Menu", "callback_data": "menu_main"}
    ])
    return {"inline_keyboard": keyboard}


def get_price_main_markup() -> dict:
    inr_min = CONFIG.get("inr_min", 0)
    inr_max = CONFIG.get("inr_max", 10000000)
    
    min_str = format_inr_price(inr_min)
    max_str = format_inr_price(inr_max)
    
    keyboard = [
        [
            {"text": f"Min: {min_str}", "callback_data": "price_min_menu"},
            {"text": f"Max: {max_str}", "callback_data": "price_max_menu"}
        ],
        [
            {"text": "🔙 Back to Menu", "callback_data": "menu_main"}
        ]
    ]
    return {"inline_keyboard": keyboard}


def get_price_selection_markup(type_min_or_max: str) -> dict:
    keyboard = []
    if type_min_or_max == "min":
        options = [
            (0, "₹0 (No Min)"),
            (50000, "₹50,000"),
            (75000, "₹75,000"),
            (100000, "₹1.0 Lakh"),
            (125000, "₹1.25 Lakhs"),
            (150000, "₹1.5 Lakhs"),
            (175000, "₹1.75 Lakhs"),
            (200000, "₹2.0 Lakhs"),
            (250000, "₹2.5 Lakhs"),
        ]
        row = []
        for val, label in options:
            row.append({"text": label, "callback_data": f"set_min:{val}"})
            if len(row) == 3:
                keyboard.append(row)
                row = []
        if row:
            keyboard.append(row)
    else:
        options = [
            (75000, "₹75,000"),
            (100000, "₹1.0 Lakh"),
            (125000, "₹1.25 Lakhs"),
            (150000, "₹1.5 Lakhs"),
            (175000, "₹1.75 Lakhs"),
            (200000, "₹2.0 Lakhs"),
            (250000, "₹2.5 Lakhs"),
            (300000, "₹3.0 Lakhs"),
            (10000000, "Unlimited"),
        ]
        row = []
        for val, label in options:
            row.append({"text": label, "callback_data": f"set_max:{val}"})
            if len(row) == 3:
                keyboard.append(row)
                row = []
        if row:
            keyboard.append(row)
            
    keyboard.append([
        {"text": "🔙 Back to Price Menu", "callback_data": "menu_price"}
    ])
    return {"inline_keyboard": keyboard}


def get_discount_markup() -> dict:
    curr = CONFIG.get("min_discount_pct", 0)
    options = [
        (0, "Any Discount"),
        (10, "10% Off"),
        (15, "15% Off"),
        (20, "20% Off"),
        (25, "25% Off"),
        (30, "30% Off"),
    ]
    keyboard = []
    row = []
    for val, label in options:
        icon = "✅" if curr == val else "❌"
        row.append({"text": f"{icon} {label}", "callback_data": f"set_discount:{val}"})
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
        
    keyboard.append([
        {"text": "🔙 Back to Menu", "callback_data": "menu_main"}
    ])
    return {"inline_keyboard": keyboard}


def get_interval_markup() -> dict:
    curr = CONFIG.get("check_interval_minutes", 60)
    options = [
        (1, "1 Min"),
        (5, "5 Mins"),
        (10, "10 Mins"),
        (15, "15 Mins"),
        (30, "30 Mins"),
        (60, "1 Hour"),
        (120, "2 Hours"),
        (360, "6 Hours"),
        (720, "12 Hours"),
        (1440, "24 Hours"),
    ]
    keyboard = []
    row = []
    for val, label in options:
        icon = "✅" if curr == val else "❌"
        row.append({"text": f"{icon} {label}", "callback_data": f"set_interval:{val}"})
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
        
    keyboard.append([
        {"text": "🔙 Back to Menu", "callback_data": "menu_main"}
    ])
    return {"inline_keyboard": keyboard}


def build_status_text() -> str:
    rates = get_exchange_rates()
    usd_rate = rates.get("INR", 95.18)
    
    with CONFIG_LOCK:
        monitored = CONFIG.get("countries", []).copy()
        brands = CONFIG.get("brands", []).copy()
        models = CONFIG.get("models", []).copy()
        inr_min = CONFIG.get("inr_min", 0)
        inr_max = CONFIG.get("inr_max", 10000000)
        notifications_enabled = CONFIG.get("notifications_enabled", True)
        channel_whatsapp = CONFIG.get("channel_whatsapp", True)
        channel_telegram = CONFIG.get("channel_telegram", True)
        disc = CONFIG.get("min_discount_pct", 0)
        interval = CONFIG.get("check_interval_minutes", 60)
        cache_len = len(CONFIG.get("notified_deals", []))

    if "all" in [c.lower() for c in monitored]:
        countries_str = "All Countries"
    else:
        countries_str = ", ".join(monitored) or "None"
        
    brands_str = ", ".join(brands) or "All (Unfiltered)"
    models_str = ", ".join(models) or "All (Unfiltered)"
    
    min_str = format_inr_price(inr_min)
    max_str = format_inr_price(inr_max)
    
    alerts_status = "🟢 <b>ACTIVE</b>" if notifications_enabled else "🔴 <b>MUTED</b>"
    
    wa_chan = "✅ Enabled" if channel_whatsapp else "❌ Disabled"
    tg_chan = "✅ Enabled" if channel_telegram else "❌ Disabled"
    
    disc_str = "Any discount" if disc == 0 else f"At least {disc}% Off"
    
    # Format stats
    uptime_sec = time.time() - SCRAPER_STATS["uptime_start"]
    days = int(uptime_sec // 86400)
    hours = int((uptime_sec % 86400) // 3600)
    mins = int((uptime_sec % 3600) // 60)
    uptime_str = f"{days}d {hours}h {mins}m"
    
    last_time = SCRAPER_STATS["last_check_time"]
    if last_time:
        ago_sec = int(time.time() - last_time)
        if ago_sec < 60:
            last_check_str = "just now"
        elif ago_sec < 3600:
            last_check_str = f"{ago_sec // 60}m ago"
        else:
            last_check_str = f"{ago_sec // 3600}h ago"
    else:
        last_check_str = "Never"
        
    last_duration = SCRAPER_STATS["last_check_duration"]
    duration_str = f"{last_duration:.2f}s" if last_duration > 0 else "N/A"
    
    text = (
        f"⚙️ <b>Gaming Laptop Deal Bot Dashboard</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔔 <b>Notification Status:</b> {alerts_status}\n"
        f"💬 <b>Channels:</b> WhatsApp: {wa_chan} | Telegram: {tg_chan}\n"
        f"🌍 <b>Countries:</b> {countries_str}\n"
        f"💰 <b>INR Range:</b> {min_str} – {max_str}\n"
        f"🏷️ <b>Brands Filter:</b> {brands_str}\n"
        f"🖥️ <b>Models Filter:</b> {models_str}\n"
        f"📉 <b>Min Discount:</b> {disc_str}\n"
        f"⏱️ <b>Check Interval:</b> Every {interval} mins\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📈 <b>Exchange Rate:</b> 1 USD = \u20b9{usd_rate:.2f}\n"
        f"⏱️ <b>Scraper Uptime:</b> {uptime_str}\n"
        f"🔍 <b>Last Scraped:</b> {last_check_str} (took {duration_str})\n"
        f"📋 <b>Alert Cache:</b> {cache_len} items\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"<i>Use the inline buttons below to dynamically change settings in real-time.</i>"
    )
    return text


def get_rates_text() -> str:
    rates = get_exchange_rates()
    usd_to_inr = rates.get("INR", 95.18)
    
    text = (
        f"📈 <b>Live Currency Conversion Rates</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 1 USD = \u20b9{usd_to_inr:.2f}\n"
        f"🍁 1 CAD = \u20b9{usd_to_inr / rates.get('CAD', 1.40):.2f}\n"
        f"💷 1 GBP = \u20b9{usd_to_inr / rates.get('GBP', 0.745):.2f}\n"
        f"💶 1 EUR = \u20b9{usd_to_inr / rates.get('EUR', 0.863):.2f}\n"
        f"🐨 1 AUD = \u20b9{usd_to_inr / rates.get('AUD', 1.42):.2f}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"<i>Rates are updated live relative to USD from ExchangeRate API.</i>"
    )
    return text


def get_best_deals_text() -> str:
    log.info("Generating best deals digest...")
    rates = get_exchange_rates()
    
    with CONFIG_LOCK:
        monitored_countries = CONFIG.get("countries", ["USA", "India"]).copy()
    
    if "all" in [c.lower() for c in monitored_countries]:
        countries_to_check = list(COUNTRY_URLS.keys())
    else:
        countries_to_check = []
        for c in monitored_countries:
            match = [k for k in COUNTRY_URLS.keys() if k.lower() == c.lower()]
            if match and match[0] not in countries_to_check:
                countries_to_check.append(match[0])
                
    if not countries_to_check:
        return "❌ No valid monitored countries configured."
        
    all_deals = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(countries_to_check)) as executor:
        futures = {executor.submit(scrape_country_deals_worker, c): c for c in countries_to_check}
        for future in concurrent.futures.as_completed(futures):
            c = futures[future]
            try:
                deals = future.result()
                all_deals.extend(deals)
            except Exception as e:
                log.error(f"Error scraping {c} for digest: {e}")
                
    if not all_deals:
        return "❌ No deals found or unable to scrape at this time."
        
    valid_deals = []
    for deal in all_deals:
        normal = deal.get("normal_price", 0.0)
        sale = deal.get("price_value", 0.0)
        if normal > 0 and normal > sale:
            discount_pct = int(round(((normal - sale) / normal) * 100))
            currency = COUNTRY_CURRENCIES.get(deal["country"], "USD")
            symbol = CURRENCY_SYMBOLS.get(currency, "$")
            inr_price = convert_to_inr(sale, currency, rates)
            
            valid_deals.append({
                "name": deal["name"],
                "country": deal["country"],
                "sale_price": sale,
                "normal_price": normal,
                "symbol": symbol,
                "discount_pct": discount_pct,
                "inr_price": inr_price,
                "link": deal["link"]
            })
            
    if not valid_deals:
        return "❌ No discount deals found on the website currently."
        
    valid_deals.sort(key=lambda x: x["discount_pct"], reverse=True)
    top_deals = valid_deals[:5]
    
    text = (
        f"🔥 <b>Top 5 Gaming Laptop Deals Digest</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    )
    for i, deal in enumerate(top_deals, 1):
        discount_str = f"<b>-{deal['discount_pct']}%</b>"
        price_str = f"{deal['symbol']}{deal['sale_price']:,.2f} (Retail: {deal['symbol']}{deal['normal_price']:,.2f})"
        inr_str = f"\u20b9{deal['inr_price']:,.0f}"
        
        text += (
            f"{i}. 🖥️ <b>{html.escape(deal['name'])}</b>\n"
            f"   🌍 Country: {deal['country']} | Discount: {discount_str}\n"
            f"   💰 Price: {price_str} ({inr_str})\n"
            f"   🔗 <a href=\"{html.escape(deal['link'])}\">View Deal</a>\n\n"
        )
    text += f"━━━━━━━━━━━━━━━━━━━━━━━━━\n<i>Digest generated in real-time across your monitored countries.</i>"
    return text


def handle_callback_query(callback_query: dict):
    """Process incoming button clicks from inline keyboards."""
    cb_id = callback_query["id"]
    chat_id = callback_query["message"]["chat"]["id"]
    message_id = callback_query["message"]["message_id"]
    data = callback_query.get("data", "")
    
    log.info(f"Callback query received: {data}")
    
    # 1. Main Navigation Callback Router
    if data == "menu_main":
        edit_telegram_message(chat_id, message_id, build_status_text(), get_main_config_markup())
        answer_callback_query(cb_id)
        return
        
    elif data == "menu_countries":
        edit_telegram_message(chat_id, message_id, "🌍 <b>Configure Monitored Countries</b>\nSelect which countries to track laptop deals from:", get_countries_markup())
        answer_callback_query(cb_id)
        return
        
    elif data == "menu_brands":
        edit_telegram_message(chat_id, message_id, "🏷️ <b>Configure Monitored Brands</b>\nSelect specific brands to filter for (if none checked, all are allowed):", get_brands_markup())
        answer_callback_query(cb_id)
        return
        
    elif data == "menu_models":
        edit_telegram_message(chat_id, message_id, "🖥️ <b>Configure Monitored Models</b>\nSelect specific model keywords to track (if none checked, all are allowed):", get_models_markup())
        answer_callback_query(cb_id)
        return
        
    elif data == "menu_price":
        edit_telegram_message(chat_id, message_id, "💰 <b>Configure Target INR Price Range</b>\nSelect the minimum and maximum laptop price limits:", get_price_main_markup())
        answer_callback_query(cb_id)
        return
        
    elif data == "menu_discount":
        edit_telegram_message(chat_id, message_id, "📉 <b>Configure Minimum Discount Filter</b>\nSelect a minimum discount threshold relative to original retail pricing:", get_discount_markup())
        answer_callback_query(cb_id)
        return
        
    elif data == "menu_interval":
        edit_telegram_message(chat_id, message_id, "⏱️ <b>Configure Deals Check Interval</b>\nSelect how frequently the bot should run scraping checks:", get_interval_markup())
        answer_callback_query(cb_id)
        return
        
    # 2. Alerts Status and Channels Toggles
    elif data == "toggle_alerts":
        with CONFIG_LOCK:
            CONFIG["notifications_enabled"] = not CONFIG.get("notifications_enabled", True)
            status_word = "Activated" if CONFIG["notifications_enabled"] else "Muted"
        save_config()
        edit_telegram_message(chat_id, message_id, build_status_text(), get_main_config_markup())
        answer_callback_query(cb_id, f"Deal Alerts {status_word}!")
        return
        
    elif data == "toggle_chan_wa":
        with CONFIG_LOCK:
            CONFIG["channel_whatsapp"] = not CONFIG.get("channel_whatsapp", True)
            status_word = "Enabled" if CONFIG["channel_whatsapp"] else "Disabled"
        save_config()
        edit_telegram_message(chat_id, message_id, build_status_text(), get_main_config_markup())
        answer_callback_query(cb_id, f"WhatsApp alerts {status_word}!")
        return
        
    elif data == "toggle_chan_tg":
        with CONFIG_LOCK:
            CONFIG["channel_telegram"] = not CONFIG.get("channel_telegram", True)
            status_word = "Enabled" if CONFIG["channel_telegram"] else "Disabled"
        save_config()
        edit_telegram_message(chat_id, message_id, build_status_text(), get_main_config_markup())
        answer_callback_query(cb_id, f"Telegram alerts {status_word}!")
        return
        
    # 3. Quick Action Operations
    elif data == "action_check":
        import threading
        threading.Thread(target=run_monitoring, daemon=True).start()
        answer_callback_query(cb_id, "Scrape check triggered in the background!")
        return
        
    elif data == "action_clear_cache":
        with CONFIG_LOCK:
            CONFIG["notified_deals"] = []
        save_config()
        edit_telegram_message(chat_id, message_id, build_status_text(), get_main_config_markup())
        answer_callback_query(cb_id, "Deal cache cleared successfully!")
        return
        
    elif data == "action_reset":
        with CONFIG_LOCK:
            CONFIG["inr_min"] = 0
            CONFIG["inr_max"] = 10000000
            CONFIG["brands"] = []
            CONFIG["models"] = []
            CONFIG["countries"] = ["all"]
            CONFIG["min_discount_pct"] = 0
            CONFIG["notified_deals"] = []
        save_config()
        edit_telegram_message(chat_id, message_id, build_status_text(), get_main_config_markup())
        answer_callback_query(cb_id, "All filters and cache reset to defaults!")
        return
        
    # 4. Multi-Select Toggle Handlers
    elif data.startswith("toggle_country:"):
        country = data.split(":", 1)[1]
        
        # Normalize to Title Case
        match = [k for k in COUNTRY_URLS.keys() if k.lower() == country.lower()]
        country_norm = match[0] if match else country
        
        with CONFIG_LOCK:
            monitored = CONFIG.get("countries", []).copy()
            
            # De-duplicate case mismatch
            cleaned_monitored = []
            for m in monitored:
                m_match = [k for k in COUNTRY_URLS.keys() if k.lower() == m.lower()]
                if m_match:
                    cleaned_monitored.append(m_match[0])
                elif m.lower() == "all":
                    cleaned_monitored.append("all")
                else:
                    cleaned_monitored.append(m)
                    
            if "all" in [c.lower() for c in cleaned_monitored]:
                cleaned_monitored = [country_norm]
            else:
                if country_norm in cleaned_monitored:
                    cleaned_monitored.remove(country_norm)
                else:
                    cleaned_monitored.append(country_norm)
                    
            if not cleaned_monitored:
                cleaned_monitored = ["India"]
                
            CONFIG["countries"] = cleaned_monitored
        save_config()
        edit_telegram_message(chat_id, message_id, "🌍 <b>Configure Monitored Countries</b>\nSelect which countries to track laptop deals from:", get_countries_markup())
        answer_callback_query(cb_id, f"Toggled {country_norm}")
        return
        
    elif data == "countries_all":
        with CONFIG_LOCK:
            CONFIG["countries"] = ["all"]
        save_config()
        edit_telegram_message(chat_id, message_id, "🌍 <b>Configure Monitored Countries</b>\nSelect which countries to track laptop deals from:", get_countries_markup())
        answer_callback_query(cb_id, "Enabled all countries")
        return
        
    elif data == "countries_clear":
        with CONFIG_LOCK:
            CONFIG["countries"] = ["India"]
        save_config()
        edit_telegram_message(chat_id, message_id, "🌍 <b>Configure Monitored Countries</b>\nSelect which countries to track laptop deals from:", get_countries_markup())
        answer_callback_query(cb_id, "Reset to India default")
        return
        
    elif data.startswith("toggle_brand:"):
        brand = data.split(":", 1)[1]
        with CONFIG_LOCK:
            brands = CONFIG.get("brands", []).copy()
            if brand in brands:
                brands.remove(brand)
            else:
                brands.append(brand)
            CONFIG["brands"] = brands
        save_config()
        edit_telegram_message(chat_id, message_id, "🏷️ <b>Configure Monitored Brands</b>\nSelect specific brands to filter for (if none checked, all are allowed):", get_brands_markup())
        answer_callback_query(cb_id, f"Toggled brand: {brand}")
        return
        
    elif data == "brands_clear":
        with CONFIG_LOCK:
            CONFIG["brands"] = []
        save_config()
        edit_telegram_message(chat_id, message_id, "🏷️ <b>Configure Monitored Brands</b>\nSelect specific brands to filter for (if none checked, all are allowed):", get_brands_markup())
        answer_callback_query(cb_id, "Brand filters cleared!")
        return
        
    elif data.startswith("toggle_model:"):
        model = data.split(":", 1)[1]
        with CONFIG_LOCK:
            models = CONFIG.get("models", []).copy()
            if model in models:
                models.remove(model)
            else:
                models.append(model)
            CONFIG["models"] = models
        save_config()
        edit_telegram_message(chat_id, message_id, "🖥️ <b>Configure Monitored Models</b>\nSelect specific model keywords to track (if none checked, all are allowed):", get_models_markup())
        answer_callback_query(cb_id, f"Toggled model: {model}")
        return
        
    elif data == "models_clear":
        with CONFIG_LOCK:
            CONFIG["models"] = []
        save_config()
        edit_telegram_message(chat_id, message_id, "🖥️ <b>Configure Monitored Models</b>\nSelect specific model keywords to track (if none checked, all are allowed):", get_models_markup())
        answer_callback_query(cb_id, "Model filters cleared!")
        return
        
    # 5. Price Configuration Selectors
    elif data == "price_min_menu":
        edit_telegram_message(chat_id, message_id, "💰 <b>Select Minimum Price Limit</b>\nChoose a minimum limit:", get_price_selection_markup("min"))
        answer_callback_query(cb_id)
        return
        
    elif data == "price_max_menu":
        edit_telegram_message(chat_id, message_id, "💰 <b>Select Maximum Price Limit</b>\nChoose a maximum limit:", get_price_selection_markup("max"))
        answer_callback_query(cb_id)
        return
        
    elif data.startswith("set_min:"):
        val = int(data.split(":")[1])
        with CONFIG_LOCK:
            max_val = CONFIG.get("inr_max", 10000000)
            if val > max_val:
                answer_callback_query(cb_id, "❌ Min price cannot exceed Max price!", show_alert=True)
                return
            CONFIG["inr_min"] = val
        save_config()
        edit_telegram_message(chat_id, message_id, "💰 <b>Configure Target INR Price Range</b>\nSelect the minimum and maximum laptop price limits:", get_price_main_markup())
        answer_callback_query(cb_id, f"Minimum set to {format_inr_price(val)}")
        return
        
    elif data.startswith("set_max:"):
        val = int(data.split(":")[1])
        with CONFIG_LOCK:
            min_val = CONFIG.get("inr_min", 0)
            if val < min_val:
                answer_callback_query(cb_id, "❌ Max price cannot be less than Min price!", show_alert=True)
                return
            CONFIG["inr_max"] = val
        save_config()
        edit_telegram_message(chat_id, message_id, "💰 <b>Configure Target INR Price Range</b>\nSelect the minimum and maximum laptop price limits:", get_price_main_markup())
        answer_callback_query(cb_id, f"Maximum set to {format_inr_price(val)}")
        return
        
    # 6. Discount & Interval Setters
    elif data.startswith("set_discount:"):
        val = int(data.split(":")[1])
        with CONFIG_LOCK:
            CONFIG["min_discount_pct"] = val
        save_config()
        edit_telegram_message(chat_id, message_id, "📉 <b>Configure Minimum Discount Filter</b>\nSelect a minimum discount threshold relative to original retail pricing:", get_discount_markup())
        answer_callback_query(cb_id, f"Discount filter updated to {val}%")
        return
        
    elif data.startswith("set_interval:"):
        val = int(data.split(":")[1])
        with CONFIG_LOCK:
            CONFIG["check_interval_minutes"] = val
        save_config()
        
        # Reset scheduler dynamically
        schedule.clear("deals_check")
        schedule.every(val).minutes.do(run_monitoring).tag("deals_check")
        log.info(f"⏰ Rescheduled deals checking interval dynamically to {val} minutes.")
        
        edit_telegram_message(chat_id, message_id, "⏱️ <b>Configure Deals Check Interval</b>\nSelect how frequently the bot should run scraping checks:", get_interval_markup())
        answer_callback_query(cb_id, f"Checking interval set to {val} minutes")
        return


def handle_telegram_command(text: str) -> tuple[str, dict]:
    """Parse interactive commands received via Telegram. Returns (reply_text, reply_markup)."""
    parts = text.strip().split()
    if not parts:
        return "❓ Please send a command. Send /help for a list of commands.", None
    
    cmd = parts[0].lower()
    
    if cmd == "/help" or cmd == "/start":
        help_text = (
            "🤖 <b>Gaming Deal Bot Commands</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "🟢 <code>/status</code> – Open interactive settings dashboard\n"
            "🔥 <code>/bestdeals</code> – Get top 5 discount deals across target countries\n"
            "📈 <code>/rates</code> – View live exchange conversion rates used by bot\n"
            "🔍 <code>/checknow</code> – Trigger a manual deals scan\n"
            "🔄 <code>/reset</code> – Reset all filters to default settings\n\n"
            "💡 <i>Tip: Send <code>/status</code> to configure countries, prices, brands, and models using buttons!</i>"
        )
        return help_text, None
        
    if cmd == "/status":
        return build_status_text(), get_main_config_markup()
        
    if cmd == "/rates":
        return get_rates_text(), None
        
    if cmd == "/bestdeals":
        return get_best_deals_text(), None
        
    if cmd == "/checknow":
        import threading
        threading.Thread(target=run_monitoring, daemon=True).start()
        return "🔍 <b>Manual check triggered!</b> Checking deals for your configured specifications...", None
        
    if cmd == "/reset":
        with CONFIG_LOCK:
            CONFIG["inr_min"] = 0
            CONFIG["inr_max"] = 10000000
            CONFIG["brands"] = []
            CONFIG["models"] = []
            CONFIG["countries"] = ["all"]
            CONFIG["min_discount_pct"] = 0
            CONFIG["notified_deals"] = []
        save_config()
        return (
            "🔄 <b>All settings and filters have been reset!</b>\n"
            "━━━━━━━━━━━━━━━━━\n"
            "🌍 <b>Countries:</b> All countries enabled\n"
            "💰 <b>INR Range:</b> No limit (₹0 - ₹10,000,000)\n"
            "🏷️ <b>Brands:</b> All brands enabled\n"
            "🖥️ <b>Models:</b> All models enabled\n"
            "📋 <b>Alert Cache:</b> Cleared (re-alerts all matches)\n\n"
            "Use /checknow to pull all current laptop deals!"
        ), None
        
    return f"❓ Unknown command: <b>{cmd}</b>. Send /help for a list of commands.", None


def telegram_polling_loop():
    """Background thread to poll Telegram commands and callback queries. Enforces owner ID authorization check."""
    token = CONFIG.get("telegram_token")
    if not token or "YOUR_TELEGRAM" in token:
        log.warning("Telegram token not configured. Interactive polling disabled.")
        return
        
    offset = 0
    url = f"https://api.telegram.org/bot{token}/getUpdates"
    log.info("Telegram command polling thread active.")
    
    while True:
        try:
            params = {"offset": offset, "timeout": 20}
            r = requests.get(url, params=params, timeout=25)
            if r.status_code == 200:
                data = r.json()
                if data.get("ok"):
                    for update in data.get("result", []):
                        offset = update["update_id"] + 1
                        
                        message = update.get("message")
                        callback_query = update.get("callback_query")
                        
                        # Handle button callback clicks
                        if callback_query:
                            sender_id = callback_query["from"]["id"]
                            chat_id = callback_query["message"]["chat"]["id"]
                            
                            # SECURITY: Verify Sender is the Authorized Bot Owner
                            with CONFIG_LOCK:
                                allowed_user_id = CONFIG.get("telegram_user_id")
                            allowed_ids = [uid.strip() for uid in str(allowed_user_id or "").split(",") if uid.strip()]
                            if allowed_ids and str(sender_id) not in allowed_ids:
                                log.warning(f"Rejected Telegram callback query from unauthorized user ID: {sender_id}")
                                answer_callback_query(callback_query["id"], "❌ Access Denied: Unauthorized User ID.", show_alert=True)
                                continue
                                
                            try:
                                handle_callback_query(callback_query)
                            except Exception as ex:
                                log.error(f"Error handling callback query: {ex}")
                                answer_callback_query(callback_query["id"], "❌ Error processing action.")
                            continue
                        
                        if not message:
                            continue
                            
                        # Ignore messages from bots (including ourselves) to prevent loops and fake authorization failures
                        if message.get("from", {}).get("is_bot"):
                            continue
                            
                        text = message.get("text", "").strip()
                        # Ignore service notifications, media, or other empty messages
                        if not text:
                            continue
                            
                        chat_id = message["chat"]["id"]
                        sender_id = message.get("from", {}).get("id")
                        
                        # SECURITY: Verify Sender is the Authorized Bot Owner
                        with CONFIG_LOCK:
                            allowed_user_id = CONFIG.get("telegram_user_id")
                        allowed_ids = [uid.strip() for uid in str(allowed_user_id or "").split(",") if uid.strip()]
                        if allowed_ids and str(sender_id) not in allowed_ids:
                            log.warning(f"Rejected Telegram command from unauthorized user ID: {sender_id}")
                            send_telegram_text(
                                f"❌ <b>Access Denied</b>\nYour Telegram User ID (<code>{sender_id}</code>) is not authorized.",
                                chat_id=chat_id
                            )
                            continue
                                
                        reply, markup = handle_telegram_command(text)
                        send_telegram_text(reply, chat_id=chat_id, reply_markup=markup)
            else:
                log.error(f"Telegram polling failed: {r.status_code} {r.text}")
        except requests.exceptions.ReadTimeout:
            continue
        except Exception as e:
            log.error(f"Telegram polling thread error: {e}")
        time.sleep(2)


def start_telegram_polling():
    import threading
    t = threading.Thread(target=telegram_polling_loop, daemon=True)
    t.start()


def is_whatsapp_enabled() -> bool:
    """Check if WhatsApp credentials and channel are active."""
    if not CONFIG.get("channel_whatsapp", True):
        return False
    number = CONFIG.get("whatsapp_number")
    apikey = CONFIG.get("callmebot_apikey")
    if not number or not apikey:
        return False
    if "YOUR_APIKEY_HERE" in apikey or "YOUR_WHATSAPP" in apikey or "XX" in number:
        return False
    return True


def is_telegram_enabled() -> bool:
    """Check if Telegram credentials and channel are active."""
    if not CONFIG.get("channel_telegram", True):
        return False
    token = CONFIG.get("telegram_token")
    chat_id = CONFIG.get("telegram_chat_id")
    if not token or not chat_id:
        return False
    if "YOUR_TELEGRAM" in token or "YOUR_TELEGRAM" in chat_id:
        return False
    return True


# ─────────────────────────────────────────────
# Main Monitoring Job Execution
# ─────────────────────────────────────────────
def run_monitoring():
    """Execute the scraping, currency translation, matching, and alerting engine in parallel."""
    if not SCRAPER_RUNNING_LOCK.acquire(blocking=False):
        log.info("Another scraping cycle is already running. Skipping this trigger.")
        return
        
    try:
        # Load safe copies of config values inside thread
        with CONFIG_LOCK:
            if not CONFIG.get("notifications_enabled", True):
                log.info("Notifications are temporarily muted. Scraping run skipped.")
                return
            inr_min = int(CONFIG.get("inr_min") or 0)
            inr_max = int(CONFIG.get("inr_max") or 10000000)
            brands = CONFIG.get("brands", []).copy()
            models = CONFIG.get("models", []).copy()
            countries = CONFIG.get("countries", ["USA", "India"]).copy()
            min_disc = int(CONFIG.get("min_discount_pct") or 0)
            notified_list = CONFIG.get("notified_deals", []).copy()
            
        log.info(f"🔍 Monitoring cycle triggered at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        start_time = time.time()
        
        rates = get_exchange_rates()
        
        # Normalize countries
        normalized_countries = []
        if "all" in [c.lower() for c in countries]:
            normalized_countries = list(COUNTRY_URLS.keys())
        else:
            for c in countries:
                match = [k for k in COUNTRY_URLS.keys() if k.lower() == c.lower()]
                if match and match[0] not in normalized_countries:
                    normalized_countries.append(match[0])
                    
        if not normalized_countries:
            log.warning("No valid countries configured/matched. Scraping skipped.")
            return
            
        log.info(f"   Targets: {normalized_countries}")
        log.info(f"   Config range: {format_inr_price(inr_min)} – {format_inr_price(inr_max)}")
        log.info(f"   Filters: Brands={brands}, Models={models}, Min Discount={min_disc}%")
        
        # Concurrent Scraping
        all_scraped_deals = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(normalized_countries)) as executor:
            futures = {executor.submit(scrape_country_deals_worker, c): c for c in normalized_countries}
            for future in concurrent.futures.as_completed(futures):
                c = futures[future]
                try:
                    deals = future.result()
                    all_scraped_deals.extend(deals)
                except Exception as e:
                    log.error(f"Error scraping deals for {c} in thread: {e}")
                    
        # Maintain order-preserved set using dictionary keys
        notified = dict.fromkeys(notified_list)
        new_alerts = 0
        matched_this_cycle = 0
        
        for deal in all_scraped_deals:
            normal = deal.get("normal_price", 0.0)
            sale = deal.get("price_value", 0.0)
            discount_pct = 0
            if normal > 0 and normal > sale:
                discount_pct = int(round(((normal - sale) / normal) * 100))
                
            deal["discount_pct"] = discount_pct
            
            deal_id = get_deal_hash(deal)
            if deal_id in notified:
                continue
                
            if matches_filters_local(deal, rates, inr_min, inr_max, brands, models):
                if discount_pct < min_disc:
                    continue
                    
                currency = COUNTRY_CURRENCIES.get(deal["country"], "USD")
                inr_price = convert_to_inr(deal["price_value"], currency, rates)
                log.info(f"✅ Alert: {deal['name']} @ \u20b9{inr_price:,.0f} in {deal['country']} ({discount_pct}% off)")
                
                has_active_channels = False
                
                # Send WhatsApp Alert
                if is_whatsapp_enabled():
                    wa_msg = format_whatsapp_message(deal, inr_price, rates)
                    send_whatsapp(wa_msg)
                    has_active_channels = True
                
                # Send Telegram Alert
                if is_telegram_enabled():
                    tg_caption = format_telegram_caption_html(deal, inr_price, rates)
                    send_telegram_photo(tg_caption, deal["image_url"], deal["link"])
                    has_active_channels = True
                    
                if not has_active_channels:
                    log.warning("Deal matched filters, but no notification channels are active/configured.")
                    
                notified[deal_id] = None
                new_alerts += 1
                matched_this_cycle += 1
                time.sleep(1.5)
                
        SCRAPER_STATS["last_check_time"] = time.time()
        SCRAPER_STATS["last_check_duration"] = time.time() - start_time
        SCRAPER_STATS["last_check_count"] = matched_this_cycle
        
        log.info(f"Finished check. Scraped {len(all_scraped_deals)} total deals. Sent {new_alerts} alerts. Cycle took {SCRAPER_STATS['last_check_duration']:.2f}s.")
        
        # Save notified deals cache ordered list (last 500)
        with CONFIG_LOCK:
            CONFIG["notified_deals"] = list(notified.keys())[-500:]
        save_config()
            
    finally:
        SCRAPER_RUNNING_LOCK.release()


# ─────────────────────────────────────────────
# Flask Web Server
# ─────────────────────────────────────────────
from flask import Flask, request, jsonify
app = Flask(__name__)


def verify_token(req_token: str) -> bool:
    """Compare request token against CONFIG['cron_token'] securely with HMAC."""
    secure_token = CONFIG.get("cron_token", "")
    if not secure_token or secure_token == "YOUR_CRON_TOKEN_HERE":
        log.warning("CRON_TOKEN is empty or default. Private endpoints are locked for security.")
        return False
    if not req_token:
        return False
    return hmac.compare_digest(req_token.encode('utf-8'), secure_token.encode('utf-8'))


@app.before_request
def enforce_https():
    """Verify that requests are made over secure HTTPS when deployed in production."""
    proto = request.headers.get("X-Forwarded-Proto")
    if proto and proto.lower() != "https":
        if not (request.host.startswith("localhost") or request.host.startswith("127.0.0.1")):
            url = request.url.replace("http://", "https://", 1)
            return redirect(url, code=301)


@app.route("/status", methods=["GET"])
def status():
    """Public health/status route. Excludes all tokens and credentials."""
    rates = get_exchange_rates()
    
    uptime_sec = time.time() - SCRAPER_STATS["uptime_start"]
    days = int(uptime_sec // 86400)
    hours = int((uptime_sec % 86400) // 3600)
    mins = int((uptime_sec % 3600) // 60)
    uptime_str = f"{days}d {hours}h {mins}m"
    
    last_time = SCRAPER_STATS["last_check_time"]
    last_check_str = datetime.fromtimestamp(last_time).strftime('%Y-%m-%d %H:%M:%S') if last_time else "Never"
    
    with CONFIG_LOCK:
        inr_min = CONFIG.get("inr_min", 0)
        inr_max = CONFIG.get("inr_max", 10000000)
        brands = CONFIG.get("brands", []).copy()
        models = CONFIG.get("models", []).copy()
        countries = CONFIG.get("countries", []).copy()
        min_discount_pct = CONFIG.get("min_discount_pct", 0)
        interval = CONFIG.get("check_interval_minutes", 60)
        cache_len = len(CONFIG.get("notified_deals", []))
        notifications_enabled = CONFIG.get("notifications_enabled", True)
        channel_whatsapp = CONFIG.get("channel_whatsapp", True)
        channel_telegram = CONFIG.get("channel_telegram", True)
        
    usd_to_inr = rates.get("INR", 95.18)
    return jsonify({
        "status": "running",
        "notifications_enabled": notifications_enabled,
        "channels": {
            "whatsapp": channel_whatsapp,
            "telegram": channel_telegram
        },
        "filters": {
            "inr_min": inr_min,
            "inr_max": inr_max,
            "brands": brands,
            "models": models,
            "countries": countries,
            "min_discount_pct": min_discount_pct
        },
        "check_interval_minutes": interval,
        "tracked_deals_cache": cache_len,
        "usd_to_inr_rate": usd_to_inr,
        "conversion_rates_to_inr": {
            "CAD": round(usd_to_inr / rates.get("CAD", 1.40), 4) if rates.get("CAD") else 0.0,
            "GBP": round(usd_to_inr / rates.get("GBP", 0.745), 4) if rates.get("GBP") else 0.0,
            "EUR": round(usd_to_inr / rates.get("EUR", 0.863), 4) if rates.get("EUR") else 0.0,
            "AUD": round(usd_to_inr / rates.get("AUD", 1.42), 4) if rates.get("AUD") else 0.0
        },
        "uptime": uptime_str,
        "last_check_time": last_check_str,
        "last_check_duration_seconds": round(SCRAPER_STATS["last_check_duration"], 2),
        "last_check_matched_deals": SCRAPER_STATS["last_check_count"]
    }), 200


@app.route("/status-private", methods=["GET"])
def status_private():
    """Secure private route. Returns full configuration."""
    token = request.args.get("token") or request.headers.get("X-Cron-Token")
    if not verify_token(token):
        return jsonify({"error": "Unauthorized"}), 401
    with CONFIG_LOCK:
        config_copy = CONFIG.copy()
    return jsonify(config_copy), 200


@app.route("/check-now", methods=["POST", "GET"])
def check_now():
    """Secure endpoint to trigger monitoring check dynamically."""
    token = request.args.get("token") or request.headers.get("X-Cron-Token")
    if not verify_token(token):
        return jsonify({"error": "Unauthorized"}), 401
        
    import threading
    threading.Thread(target=run_monitoring, daemon=True).start()
    return jsonify({"message": "Monitor scan triggered in background thread."}), 200


@app.route("/webhook", methods=["POST"])
def webhook():
    """Secure webhook endpoint for manual config changes/alerts."""
    token = request.args.get("token") or request.headers.get("X-Cron-Token")
    if not verify_token(token):
        return jsonify({"error": "Unauthorized"}), 401
        
    data = request.json or {}
    message_text = data.get("message", "")
    if not message_text:
        return jsonify({"error": "No message parameter provided"}), 400
        
    reply, _ = handle_telegram_command(message_text)
    return jsonify({"reply": reply}), 200


# ─────────────────────────────────────────────
# Self-Ping Keep-Alive
# ─────────────────────────────────────────────
def self_ping_loop():
    """Background daemon thread to ping our own web service to prevent Render from sleeping."""
    time.sleep(30)
    with CONFIG_LOCK:
        app_url = CONFIG.get("app_url")
    if not app_url:
        log.info("APP_URL environment variable is not configured. Self-ping keep-alive is inactive.")
        return
        
    app_url = app_url.rstrip("/")
    log.info(f"Self-ping keep-alive thread active. Target: {app_url} (every 14 minutes)")
    
    while True:
        try:
            with CONFIG_LOCK:
                token = CONFIG.get("cron_token", "")
            url = f"{app_url}/status"
            if token:
                url += f"?token={token}"
            r = requests.get(url, timeout=15)
            log.info(f"Self-ping keep-alive status response: {r.status_code}")
        except Exception as e:
            log.error(f"Self-ping keep-alive check failed: {e}")
        time.sleep(14 * 60)


def start_self_ping():
    import threading
    t = threading.Thread(target=self_ping_loop, daemon=True)
    t.start()


# ─────────────────────────────────────────────
# Scheduler and Daemon Entrypoint
# ─────────────────────────────────────────────
def start_scheduler():
    import threading
    
    def run_schedule():
        with CONFIG_LOCK:
            interval = CONFIG.get("check_interval_minutes", 60)
        schedule.every(interval).minutes.do(run_monitoring).tag("deals_check")
        schedule.every().day.at("00:00").do(clear_notified_deals).tag("midnight_cleanup")
        log.info(f"⏰ Scheduler active. Checking deals every {interval} minutes.")
        while True:
            schedule.run_pending()
            time.sleep(30)
            
    t = threading.Thread(target=run_schedule, daemon=True)
    t.start()


if __name__ == "__main__":
    log.info("🎮 Starting Gaming Laptop Deal Bot...")
    
    # 1. Fetch Dynamic Brands and Models metadata first
    try:
        update_dynamic_brands_and_models()
    except Exception as e:
        log.error(f"Failed to fetch dynamic metadata on startup: {e}")
        
    # Start dynamic metadata refresh daemon
    start_dynamic_metadata_loop()
    
    # 2. Run first check on startup in a background thread
    import threading
    threading.Thread(target=run_monitoring, daemon=True).start()
    
    # Start scheduler daemon
    start_scheduler()
    # Start Telegram command polling daemon
    start_telegram_polling()
    # Start Keep-Alive daemon
    start_self_ping()
    
    # Run Flask application
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
