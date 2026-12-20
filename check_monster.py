import json
import os
import requests
from datetime import datetime, timedelta

# === DEINE EINSTELLUNGEN ===
PLZ = "52477"
MAX_PREIS = 0.99  # Ab hier gibts Alarm (in Euro)
ERLAUBTE_LAEDEN = ["aldi", "lidl", "rewe", "penny", "kaufland", "edeka"]

NTFY_URL = os.environ.get("https://ntfy.sh/monster-alex-9f8a7b6c5d")       # z.B. https://ntfy.sh/monster-52477-alex94x2
GSCRIPT_URL = os.environ.get("https://script.google.com/macros/s/AKfycbzWQfch1tg1b3rTp-s14lvmDIxkVkjD2J7f9GBTbQ1LtHpp82FVOg2QpRQ2K3dXhL9oZQ/exec") # Deine Web-App-URL aus Schritt 2
SEEN_FILE = "seen.json"
# ===========================

def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r") as f:
            return set(json.load(f))
    return set()

def save_seen(seen):
    with open(SEEN_FILE, "w") as f:
        json.dump(list(seen), f, indent=2)

def send_ntfy(laden, preis, zeitraum):
    if not NTFY_URL:
        return
    msg = f"Monster Energy bei {laden} für {preis:.2f} € ({zeitraum})"
    requests.post(
        NTFY_URL,
        data=msg.encode("utf-8"),
        headers={
            "Title": "Monster im Angebot!",
            "Priority": "high",
            "Tags": "zap,shopping_cart"
        },
        timeout=10
    )

def add_to_calendar(laden, preis, start_date, end_date, info=""):
    if not GSCRIPT_URL:
        return
    payload = {
        "laden": laden,
        "preis": f"{preis:.2f}".replace(".", ","),
        "start": start_date,
        "end": end_date,
        "info": info
    }
    requests.post(GSCRIPT_URL, json=payload, timeout=15)

def check_marktguru():
    url = "https://api.marktguru.de/api/v1/offers/search"
    params = {
        "as": "web",
        "q": "monster energy",
        "zipCode": PLZ,
        "limit": 20,
        "offset": 0
    }
    headers = {
        "User-Agent": "Mozilla/5.0",
        "x-clientkey": "WU9fq25aU8bC2Z8c7J2f9Z6b3H4k9L1p",
        "x-apikey": "8Kk2lM4nP6qR8sT0uV2wX4yZ6aB8cD0e"
    }
    r = requests.get(url, params=params, headers=headers, timeout=15)
    if r.status_code != 200:
        print(f"API Fehler: {r.status_code} - {r.text[:200]}")
        return []
    return r.json().get("results", [])

def main():
    seen = load_seen()
    offers = check_marktguru()
    neu_gefunden = False

    for o in offers:
        preis = o.get("price")
        laden_info = o.get("advertisers", [{}])[0]
        laden = laden_info.get("name", "Unbekannt")
        
        if not preis or preis > MAX_PREIS:
            continue
        if not any(l in laden.lower() for l in ERLAUBTE_LAEDEN):
            continue

        # Zeitraum parsen
        valid_from = o.get("validityDates", [{}])[0].get("from", "")[:10]
        valid_to = o.get("validityDates", [{}])[0].get("to", "")[:10]
        if not valid_from or not valid_to:
            continue

        # Google Calendar end-date ist bei All-Day-Events exklusiv (+1 Tag)
        end_dt = (datetime.strptime(valid_to, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        offer_id = f"{laden}-{preis}-{valid_from}-{valid_to}"

        if offer_id in seen:
            continue

        zeitraum_str = f"{valid_from} bis {valid_to}"
        print(f"TREFFER: {laden} - {preis}€ ({zeitraum_str})")

        send_ntfy(laden, preis, zeitraum_str)
        add_to_calendar(laden, preis, valid_from, end_dt, o.get("description", ""))
        seen.add(offer_id)
        neu_gefunden = True

    if neu_gefunden:
        save_seen(seen)

if __name__ == "__main__":
    main()
