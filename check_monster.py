import json
import os
import re
from datetime import datetime, timedelta
import requests

PLZ = "52477"
MAX_PREIS = 0.99
ERLAUBTE_LAEDEN = ["aldi", "lidl", "rewe", "penny", "kaufland", "edeka"]

NTFY_URL = os.environ.get("NTFY_URL")
GSCRIPT_URL = os.environ.get("GSCRIPT_URL")
SEEN_FILE = "seen.json"


def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(seen)), f, indent=2)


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
            "Tags": "zap,shopping_cart",
        },
        timeout=10,
    )


def add_to_calendar(laden, preis, start_date, end_date, info=""):
    if not GSCRIPT_URL:
        print("GSCRIPT_URL fehlt!")
        return
    payload = {
        "laden": laden,
        "preis": f"{preis:.2f}".replace(".", ","),
        "start": start_date,
        "end": end_date,
        "info": info,
    }
    try:
        r = requests.post(GSCRIPT_URL, json=payload, timeout=15, allow_redirects=True)
        print(f"Calendar POST {laden}: HTTP {r.status_code} -> {r.text[:200]}")
    except Exception as e:
        print(f"Calendar POST Fehler ({laden}): {e}")


def fetch_offers():
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
        "Accept-Language": "de-DE,de;q=0.9",
    }
    candidates = [
        "https://energy-angebote.de/monster-energy-0-5l",
        "https://www.marktguru.de/search/Monster%20Energy",
    ]
    offers = []
    today = datetime.utcnow().strftime("%Y-%m-%d")
    end_dt = (datetime.utcnow() + timedelta(days=7)).strftime("%Y-%m-%d")

    for url in candidates:
        try:
            r = requests.get(url, headers=headers, timeout=15)
            if r.status_code != 200:
                print(f"Quelle {url} -> HTTP {r.status_code}")
                continue

            html = re.sub(r"<[^>]+>", " ", r.text)
            html = re.sub(r"\s+", " ", html)

            for match in re.finditer(
                r"(?i)\b(aldi|lidl|rewe|penny|kaufland|edeka)\b.{0,180}?(\d[,.]\d{2})\s*(?:€|eur)?",
                html,
            ):
                laden = match.group(1).upper()
                preis = float(match.group(2).replace(",", "."))
                if 0.40 <= preis <= MAX_PREIS:
                    offers.append({
                        "laden": laden,
                        "preis": preis,
                        "valid_from": today,
                        "valid_to": end_dt,
                        "info": f"Quelle: {url}",
                    })
        except Exception as e:
            print(f"Fehler bei {url}: {e}")

    return offers


def main():
    seen = load_seen()
    offers = fetch_offers()
    print(f"Gefundene Roh-Treffer: {len(offers)}")
    neu_gefunden = False

    for o in offers:
        laden = o["laden"]
        preis = o["preis"]
        valid_from = o["valid_from"]
        valid_to = o["valid_to"]

        if preis > MAX_PREIS:
            continue
        if not any(l in laden.lower() for l in ERLAUBTE_LAEDEN):
            continue

        end_cal = (
            datetime.strptime(valid_to, "%Y-%m-%d") + timedelta(days=1)
        ).strftime("%Y-%m-%d")
        offer_id = f"{laden.lower()}-{preis:.2f}-{valid_from}-{valid_to}"
        if offer_id in seen:
            continue

        zeitraum_str = f"{valid_from} bis {valid_to}"
        print(f"TREFFER: {laden} - {preis:.2f}€ ({zeitraum_str})")
        send_ntfy(laden, preis, zeitraum_str)
        add_to_calendar(laden, preis, valid_from, end_cal, o["info"])
        seen.add(offer_id)
        neu_gefunden = True

    if neu_gefunden:
        save_seen(seen)


if __name__ == "__main__":
    main()
