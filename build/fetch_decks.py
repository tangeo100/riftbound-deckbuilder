#!/usr/bin/env python3
"""Polite collector for PUBLIC community decks on riftatlas.com.

Personal, non-commercial research use. The site is a JavaScript app, so this
uses a real browser (Playwright) to render pages.

Safeguards built in:
  * checks robots.txt and skips disallowed URLs
  * identifies itself with a contact address (set UA below)
  * waits DELAY seconds between requests
  * remembers every deck it has visited (state.jsonl) and never refetches it
  * STOPS on 401/403/429 or a bot-check page. It does not retry or evade.
  * small default cap (--max-decks 50 NEW decks per run)

Memory of visited decks (riftatlas_data/state.jsonl, append-only, latest line
per URL wins). Statuses:
    ok        deck fetched and cards parsed        -> skipped on later runs
    empty     page fetched but no cards parsed     -> skipped (--retry-empty)
    robots    robots.txt disallows the URL         -> skipped
    error     timeout / unexpected failure         -> skipped (--retry-errors)
A block (403/429/bot check) is NOT recorded: the run stops and the deck is
tried again next time. Delete state.jsonl to start over.

Setup:
    pip install playwright && playwright install chromium

Usage (run the probe first):
    python crawl_riftatlas.py --probe
    python crawl_riftatlas.py --max-decks 50 --cards cards.csv
    python crawl_riftatlas.py --status            # summary of what is remembered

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
from collections import Counter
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
STATE_PATH = OUT_DIR / "state.jsonl"
DECKS_PATH = OUT_DIR / "decks.jsonl"
COUNT_LINE = re.compile(r"^\s*(\d+)\s*[x×]?\s+(.+?)\s*$")
BLOCK_HINTS = ("captcha", "verify you are human", "just a moment", "access denied")


class Blocked(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.casefold()).strip()


# ---------------------------------------------------------------- state ----
def load_state():
    """url -> latest record. Seeds from decks.jsonl so older runs are kept."""
    state = {}
    if DECKS_PATH.exists():  # migrate decks saved before state.jsonl existed
        for line in DECKS_PATH.open(encoding="utf-8"):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            state[rec["url"]] = {"url": rec["url"], "status": "ok",
                                 "at": rec.get("fetched_at", ""), "note": "migrated"}
    if STATE_PATH.exists():
        for line in STATE_PATH.open(encoding="utf-8"):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue  # tolerate a half-written last line
            state[rec["url"]] = rec
    return state


def record(url, status, note=""):
    # If a previous run died mid-write, the file may end without a newline;
    # start on a fresh line so the torn fragment can't swallow this record.
    lead = ""
    if STATE_PATH.exists() and STATE_PATH.stat().st_size:
        with STATE_PATH.open("rb") as f:
            f.seek(-1, 2)
            if f.read(1) != b"\n":
                lead = "\n"
    with STATE_PATH.open("a", encoding="utf-8") as f:
        f.write(lead + json.dumps({"url": url, "status": status, "at": now(), "note": note},
                                  ensure_ascii=False) + "\n")


def skip_statuses(args):
    skip = {"ok", "empty", "robots", "error"}
    if args.retry_empty:
        skip.discard("empty")
    if args.retry_errors:
        skip.discard("error")
    return skip


# ----------------------------------------------------------------- data ----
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
    ap.add_argument("--status", action="store_true", help="summarize remembered decks and exit")
    ap.add_argument("--max-decks", type=int, default=50, help="max NEW decks to fetch this run")
    ap.add_argument("--max-scrolls", type=int, default=5)
    ap.add_argument("--cards", help="cards.csv from the Hugging Face dataset (filters noise)")
    ap.add_argument("--retry-empty", action="store_true", help="revisit decks that parsed to zero cards")
    ap.add_argument("--retry-errors", action="store_true", help="revisit decks that errored before")
    args = ap.parse_args()

    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / "raw").mkdir(exist_ok=True)
    state = load_state()

    if args.status:
        counts = Counter(r["status"] for r in state.values())
        print(f"{len(state)} decks remembered:", dict(counts) or "none")
        return

    ok, rp = robots_allows(LIST_URL)
    if not ok:
        sys.exit("robots.txt disallows the deck list. Stopping.")
    delay = max(DELAY, rp.crawl_delay(UA) or 0)

    from playwright.sync_api import sync_playwright

    known = load_known(args.cards)
    skip = skip_statuses(args)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(user_agent=UA).new_page()
        try:
            links = discover(page, args.max_scrolls)
            fresh = [u for u in links if state.get(u, {}).get("status") not in skip]
            print(f"Found {len(links)} deck links; {len(links) - len(fresh)} already "
                  f"remembered, {len(fresh)} to visit.")
            if args.probe:
                for u in links[:10]:
                    tag = state.get(u, {}).get("status", "new")
                    print(f"  [{tag}] {u}")
                return
            todo = fresh[: args.max_decks]
            with DECKS_PATH.open("a", encoding="utf-8") as out:
                for i, url in enumerate(todo, 1):
                    if not rp.can_fetch(UA, url):
                        record(url, "robots", "disallowed by robots.txt")
                        print("robots.txt disallows", url)
                        continue
                    time.sleep(delay)
                    try:
                        text = render(page, url)
                    except Blocked:
                        raise  # not recorded: retried next run
                    except Exception as e:  # timeout, navigation error, etc.
                        record(url, "error", f"{type(e).__name__}: {e}"[:200])
                        print(f"[{i}/{len(todo)}] {url}: error ({type(e).__name__})")
                        continue
                    key = hashlib.sha1(url.encode()).hexdigest()[:12]
                    (OUT_DIR / "raw" / f"{key}.txt").write_text(text, encoding="utf-8")
                    cards, uncounted = parse(text, known)
                    out.write(json.dumps({
                        "url": url,
                        "fetched_at": now(),
                        "cards": cards,
                        "uncounted_known": uncounted,
                        "raw_file": f"raw/{key}.txt",
                    }, ensure_ascii=False) + "\n")
                    out.flush()
                    record(url, "ok" if cards else "empty", f"raw/{key}.txt")
                    print(f"[{i}/{len(todo)}] {url}: {sum(c['count'] for c in cards)} cards")
        except Blocked as e:
            print("BLOCKED:", e, file=sys.stderr)
            sys.exit(2)
        finally:
            browser.close()


if __name__ == "__main__":
    main()