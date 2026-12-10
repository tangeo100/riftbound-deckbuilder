#!/usr/bin/env python3
"""Polite collector for PUBLIC community decks on riftatlas.com.

Personal, non-commercial research use. The site is a JavaScript app, so this
uses a real browser (Playwright) to render pages.

Safeguards built in:
  * checks robots.txt and skips disallowed URLs
  * identifies itself with a contact address (set UA below)
  * waits DELAY seconds between requests
  * caches every page, resumes where it left off, never refetches
  * STOPS on 401/403/429 or a bot-check page. It does not retry or evade.
  * small default cap (--max-decks 50)

Setup:
    pip install playwright && playwright install chromium

Usage (run the probe first):
    python crawl_riftatlas.py --probe
    python crawl_riftatlas.py --max-decks 50 --cards cards.csv

Selectors and URL patterns below are GUESSES made without being able to load
the live app. Adjust DECK_LINK_RE after looking at the --probe output.
"""
import argparse
import csv
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib import robotparser
from urllib.parse import urljoin, urlparse

BASE = "https://riftatlas.com"
LIST_URL = BASE + "/decks"
# Deck detail pages; excludes the builder and "your decks" pages. ADJUST ME.
DECK_LINK_RE = re.compile(r"^/decks/(?!new$|mine$)[^/?#]+/?$")
UA = "riftdeck-personal-research/0.1 (contact: you@example.com)"  # EDIT ME
DELAY = 3.0
OUT_DIR = Path("riftatlas_data")
COUNT_LINE = re.compile(r"^\s*(\d+)\s*[x\u00d7]?\s+(.+?)\s*$")
BLOCK_HINTS = ("captcha", "verify you are human", "just a moment", "access denied")


class Blocked(Exception):
    pass


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.casefold()).strip()


def load_known(path):
    """Known card names from the Hugging Face CSV (name and full_name)."""
    known = set()
    if not path:
        return known
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            for col in ("name", "full_name"):
                if row.get(col):
                    known.add(norm(row[col]))
    return known


def robots_allows(url):
    rp = robotparser.RobotFileParser()
    rp.set_url(BASE + "/robots.txt")
    try:
        rp.read()
    except Exception:
        print("Could not read robots.txt; refusing to continue.", file=sys.stderr)
        sys.exit(1)
    return rp.can_fetch(UA, url), rp


def render(page, url):
    resp = page.goto(url, wait_until="networkidle", timeout=45000)
    status = resp.status if resp else 0
    text = page.inner_text("body")
    if status in (401, 403, 429) or any(h in text.lower() for h in BLOCK_HINTS):
        raise Blocked(f"{url} -> status {status}; stopping, not retrying.")
    return text


def discover(page, max_scrolls):
    render(page, LIST_URL)
    links = set()
    for _ in range(max_scrolls):
        for href in page.eval_on_selector_all("a[href]", "els => els.map(e => e.getAttribute('href'))"):
            path = urlparse(urljoin(BASE, href)).path
            if DECK_LINK_RE.match(path):
                links.add(BASE + path.rstrip("/"))
        page.mouse.wheel(0, 4000)
        time.sleep(DELAY)
    return sorted(links)


def parse(text, known):
    cards, uncounted = [], []
    for line in text.splitlines():
        m = COUNT_LINE.match(line)
        if m:
            name = m.group(2)
            if not known or norm(name) in known:
                cards.append({"count": int(m.group(1)), "name": name})
        elif known and norm(line) in known:
            uncounted.append(line.strip())  # likely legend / battlefields
    return cards, uncounted


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help="list discovered links and exit")
    ap.add_argument("--max-decks", type=int, default=50)
    ap.add_argument("--max-scrolls", type=int, default=5)
    ap.add_argument("--cards", help="cards.csv from the Hugging Face dataset (filters noise)")
    args = ap.parse_args()

    ok, rp = robots_allows(LIST_URL)
    if not ok:
        sys.exit("robots.txt disallows the deck list. Stopping.")
    delay = max(DELAY, rp.crawl_delay(UA) or 0)

    from playwright.sync_api import sync_playwright

    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / "raw").mkdir(exist_ok=True)
    known = load_known(args.cards)
    out_path = OUT_DIR / "decks.jsonl"
    done = set()
    if out_path.exists():
        done = {json.loads(l)["url"] for l in out_path.open(encoding="utf-8")}

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(user_agent=UA).new_page()
        try:
            links = discover(page, args.max_scrolls)
            print(f"Found {len(links)} deck links.")
            if args.probe:
                for u in links[:10]:
                    print(" ", u)
                return
            todo = [u for u in links if u not in done][: args.max_decks]
            with out_path.open("a", encoding="utf-8") as out:
                for i, url in enumerate(todo, 1):
                    if not rp.can_fetch(UA, url):
                        print("robots.txt disallows", url)
                        continue
                    time.sleep(delay)
                    text = render(page, url)
                    key = hashlib.sha1(url.encode()).hexdigest()[:12]
                    (OUT_DIR / "raw" / f"{key}.txt").write_text(text, encoding="utf-8")
                    cards, uncounted = parse(text, known)
                    out.write(json.dumps({
                        "url": url,
                        "fetched_at": datetime.now(timezone.utc).isoformat(),
                        "cards": cards,
                        "uncounted_known": uncounted,
                        "raw_file": f"raw/{key}.txt",
                    }, ensure_ascii=False) + "\n")
                    out.flush()
                    print(f"[{i}/{len(todo)}] {url}: {sum(c['count'] for c in cards)} cards")
        except Blocked as e:
            print("BLOCKED:", e, file=sys.stderr)
            sys.exit(2)
        finally:
            browser.close()


if __name__ == "__main__":
    main()