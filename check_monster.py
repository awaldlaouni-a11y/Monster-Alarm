import hashlib
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

SOURCES = [
    "https://energy-angebote.de/monster-energy-0-5l",
]

MAX_PRICE = 0.99
MAX_DAYS_AHEAD = 14
SEEN_FILE = Path("seen.json")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
}

ALLOWED_STORES = (
    "Aldi Nord",
    "Aldi Süd",
    "Aldi",
    "Lidl",
    "Rewe",
    "Edeka",
    "Kaufland",
    "Netto Marken Discount",
    "Penny",
    "Trinkgut",
    "Rossmann",
)

PRICE_RE = re.compile(r"(\d+)[,.](\d{2})\s*€")
DATE_RANGE_RE = re.compile(
    r"(\d{1,2})\.(\d{1,2})\.(?:(\d{2,4}))?\s*(?:-|–|bis)\s*(\d{1,2})\.(\d{1,2})\.(?:(\d{2,4}))?"
)
UNTIL_DATE_RE = re.compile(
    r"\b(?:gültig\s+)?bis\s+(\d{1,2})\.(\d{1,2})\.?(?:(\d{2,4}))?",
    re.IGNORECASE,
)
SKIP_TEXT_RE = re.compile(
    r"\b(häufige fragen|faq|im durchschnitt|pro dose|weitere supermärkte|am günstigsten ist)\b",
    re.IGNORECASE,
)
STORE_SUBPAGE_RE = re.compile(
    r"/monster-energy-0-5l/(?:aldi|lidl|rewe|edeka|kaufland|netto|penny|trinkgut|rossmann|norma|diska|combi|konsum|markant)",
    re.IGNORECASE,
)


class CardCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[dict] = []
        self.cards: list[tuple[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "svg", "noscript"):
            self.stack.append({"tag": tag, "skip": True, "text": [], "href": None})
            return
        attr_map = dict(attrs)
        href = attr_map.get("href")
        self.stack.append({"tag": tag, "skip": False, "text": [], "href": href})

    def handle_data(self, data: str) -> None:
        if not self.stack or self.stack[-1]["skip"]:
            return
        cleaned = data.strip()
        if cleaned:
            self.stack[-1]["text"].append(cleaned)

    def handle_endtag(self, tag: str) -> None:
        if not self.stack:
            return
        node = self.stack.pop()
        text = " ".join(node["text"])
        href = node["href"]

        if self.stack and not self.stack[-1]["skip"]:
            if text:
                self.stack[-1]["text"].append(text)
            if href and not self.stack[-1]["href"]:
                self.stack[-1]["href"] = href

        if not node["skip"] and text and len(text) <= 400:
            if PRICE_RE.search(text) and (
                UNTIL_DATE_RE.search(text) or DATE_RANGE_RE.search(text)
            ):
                self.cards.append((text, href))


def load_seen() -> set[str]:
    if not SEEN_FILE.exists():
        return set()
    try:
        raw = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return {str(x) for x in raw}
    except Exception:
        pass
    return set()


def save_seen(seen: set[str]) -> None:
    SEEN_FILE.write_text(
        json.dumps(sorted(seen), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def normalize_store(text: str) -> str | None:
    low = text.lower()

    if re.search(r"\baldi[\s_-]*(süd|sued|sud)\b", low):
        return "Aldi Süd"
    if re.search(r"\baldi[\s_-]*nord\b", low):
        return "Aldi Nord"
    if re.search(r"(?<!\w)aldi(?!\w)", low):
        return "Aldi"

    store_patterns = {
        "Lidl": r"(?<!\w)lidl(?!\w)",
        "Rewe": r"(?<!\w)rewe(?!\w)",
        "Edeka": r"(?<!\w)edeka(?!\w)",
        "Kaufland": r"(?<!\w)kaufland(?!\w)",
        "Netto": r"(?<!\w)netto(?:\s+marken-discount)?(?!\w)",
        "Penny": r"(?<!\w)penny(?!\w)",
        "Trinkgut": r"(?<!\w)trinkgut(?!\w)",
        "Rossmann": r"(?<!\w)rossmann(?!\w)",
    }

    for store, pattern in store_patterns.items():
        if re.search(pattern, low):
            return store

    return None


def parse_year(raw_year: str | None, fallback: int) -> int:
    if not raw_year:
        return fallback
    val = int(raw_year)
    return 2000 + val if val < 100 else val


def parse_period(text: str, today: date) -> tuple[date, date] | None:
    match = DATE_RANGE_RE.search(text)
    if match:
        d1, m1, y1, d2, m2, y2 = match.groups()
        start_year = parse_year(y1, today.year)
        try:
            start_dt = date(start_year, int(m1), int(d1))
        except ValueError:
            return None

        if not y1 and (start_dt - today).days > 180:
            start_year -= 1
            try:
                start_dt = date(start_year, int(m1), int(d1))
            except ValueError:
                return None

        end_year = parse_year(y2, start_year)
        try:
            end_dt = date(end_year, int(m2), int(d2))
        except ValueError:
            return None

        if not y2 and end_dt < start_dt:
            try:
                end_dt = date(start_year + 1, int(m2), int(d2))
            except ValueError:
                return None

        return (start_dt, end_dt) if end_dt >= start_dt else None

    until_match = UNTIL_DATE_RE.search(text)
    if until_match:
        d2, m2, y2 = until_match.groups()
        end_year = parse_year(y2, today.year)
        try:
            end_dt = date(end_year, int(m2), int(d2))
        except ValueError:
            return None

        if not y2 and end_dt < today and (today - end_dt).days > 180:
            try:
                end_dt = date(end_year + 1, int(m2), int(d2))
            except ValueError:
                return None

        start_dt = min(today, end_dt)
        return start_dt, end_dt

    return None


def is_store_subpage_link(link: str) -> bool:
    path = urlparse(link).path.rstrip("/").lower()
    return bool(STORE_SUBPAGE_RE.search(path))


def extract_deals(html: str, source_url: str, today: date) -> list[dict]:
    parser = CardCollector()
    parser.feed(html)

    max_allowed_end = today + timedelta(days=MAX_DAYS_AHEAD)

    stats = {
        "cards": len(parser.cards),
        "faq_skipped": 0,
        "subpage_skipped": 0,
        "too_expensive": 0,
        "store_filtered": 0,
        "no_date": 0,
        "expired_or_far": 0,
        "ok": 0,
    }

    deals: list[dict] = []
    seen_local: set[tuple] = set()

    for text, href in parser.cards:
        norm_text = re.sub(r"\s+", " ", text).strip()
        if SKIP_TEXT_RE.search(norm_text):
            stats["faq_skipped"] += 1
            continue

        link = urljoin(source_url, href) if href else source_url
        if is_store_subpage_link(link):
            stats["subpage_skipped"] += 1
            continue

        price_matches = PRICE_RE.findall(norm_text)
        if not price_matches:
            continue

        prices = [float(f"{int(e)}.{int(c):02d}") for e, c in price_matches]
        best_price = min(prices)
        if best_price > MAX_PRICE:
            stats["too_expensive"] += 1
            continue

        store = normalize_store(norm_text)
        if store not in ALLOWED_STORES:
            stats["store_filtered"] += 1
            continue

        period = parse_period(norm_text, today)
        if not period:
            stats["no_date"] += 1
            continue

        start_dt, end_dt = period
        if end_dt < today or start_dt > max_allowed_end:
            stats["expired_or_far"] += 1
            continue

        price_str = f"{best_price:.2f}".replace(".", ",")
        key = (store, price_str, start_dt.isoformat(), end_dt.isoformat())
        if key in seen_local:
            continue
        seen_local.add(key)

        stats["ok"] += 1
        deals.append(
            {
                "laden": store,
                "preis": price_str,
                "start": start_dt.isoformat(),
                "end": end_dt.isoformat(),
                "info": link,
            }
        )

    print(f"Quelle {source_url} -> Stats: {stats}")
    return deals


def format_short_date(iso_date: str) -> str:
    return date.fromisoformat(iso_date).strftime("%d.%m.%y")


def send_ntfy(ntfy_url: str, deal: dict) -> None:
    if not ntfy_url:
        return
    start_fmt = format_short_date(deal["start"])
    end_fmt = format_short_date(deal["end"])
    msg = f"{deal['laden']}: {deal['preis']}€ ({start_fmt} bis {end_fmt})"
    resp = requests.post(
        ntfy_url,
        data=msg.encode("utf-8"),
        headers={"Title": "Monster Energy Deal", "Tags": "zap,rotating_light"},
        timeout=20,
    )
    resp.raise_for_status()


def send_calendar(gscript_url: str, deal: dict) -> str:
    if not gscript_url:
        return "SKIPPED"
    resp = requests.post(
        gscript_url,
        json=deal,
        timeout=30,
        allow_redirects=True,
    )
    resp.raise_for_status()
    return resp.text.strip()


def deal_fingerprint(deal: dict) -> str:
    raw = f"{deal['laden']}|{deal['preis']}|{deal['start']}|{deal['end']}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def main() -> None:
    today = datetime.now(timezone.utc).date()

    ntfy_url = os.environ.get("NTFY_URL", "").strip()
    gscript_url = os.environ.get("GSCRIPT_URL", "").strip()

    raw_candidates: list[dict] = []
    for url in SOURCES:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=25)
            print(f"HTTP {resp.status_code} ({len(resp.text)} chars) von {url}")
            resp.raise_for_status()
            raw_candidates.extend(extract_deals(resp.text, url, today))
        except Exception as exc:
            print(f"Fehler beim Laden von {url}: {exc}")

    print(
        f"Gefundene gültige Treffer (<= {MAX_PRICE:.2f}€, nicht abgelaufen): "
        f"{len(raw_candidates)}"
    )

    seen = load_seen()
    new_count = 0

    for deal in raw_candidates:
        fp = deal_fingerprint(deal)
        if fp in seen:
            continue

        print(
            f"Neuer Deal: {deal['laden']} | {deal['preis']}€ | "
            f"{deal['start']} -> {deal['end']}"
        )
        cal_status = send_calendar(gscript_url, deal)
        print(f"Calendar POST: {cal_status}")
        send_ntfy(ntfy_url, deal)

        seen.add(fp)
        new_count += 1

    save_seen(seen)
    print(f"Fertig. Neue Deals gemeldet: {new_count}")


if __name__ == "__main__":
    main()
