
#!/usr/bin/env python3

"""
RiftAtlas community deck crawler.

Crawls community decks for all known Riftbound Legends.

Setup:
    pip install playwright
    playwright install chromium

Usage:
    # Preview all Legends and discovered decks
    python build/fetch_decks.py --probe

    # Crawl 50 new decks across all Legends
    python build/fetch_decks.py --max-decks 50

    # Crawl every discovered deck
    python build/fetch_decks.py --max-decks 0

    # Crawl a single Legend
    python build/fetch_decks.py --legend riven-the-exile

    # Show crawl status
    python build/fetch_decks.py --status

    # Retry empty/error results
    python build/fetch_decks.py --retry-empty --retry-errors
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
from urllib.parse import urlencode, urljoin, urlparse


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BASE = "https://riftatlas.com"
LIST_URL = BASE + "/decks"

# Community deck detail URL pattern.
DECK_LINK_RE = re.compile(
    r"^/decks/community/[^/?#]+/?$"
)

UA = (
    "riftdeck-personal-research/0.3 "
    "(contact: YOUR_EMAIL@example.com)"
)

DELAY = 3.0

OUT_DIR = Path("riftatlas_data")
STATE_PATH = OUT_DIR / "state.jsonl"
DECKS_PATH = OUT_DIR / "decks.jsonl"

COUNT_LINE = re.compile(
    r"^\s*(\d+)\s*[x×]?\s+(.+?)\s*$"
)

BLOCK_HINTS = (
    "captcha",
    "verify you are human",
    "just a moment",
    "access denied",
)


# ---------------------------------------------------------------------------
# All 58 released Riftbound Legends
#
# Query values use champion + Legend title slugs.
# Master Yi appears twice because he has two Legends.
# ---------------------------------------------------------------------------

LEGENDS = [
    # Origins
    "kai-sa-daughter-of-the-void",
    "volibear-relentless-storm",
    "jinx-loose-cannon",
    "darius-hand-of-noxus",
    "ahri-nine-tailed-fox",
    "lee-sin-blind-monk",
    "yasuo-unforgiven",
    "leona-radiant-dawn",
    "teemo-swift-scout",
    "viktor-herald-of-the-arcane",
    "miss-fortune-bounty-hunter",
    "sett-the-boss",

    # Proving Grounds
    "annie-dark-child",
    "master-yi-wuju-bladesman",
    "lux-lady-of-luminosity",
    "garen-might-of-demacia",

    # Spiritforged
    "rumble-mechanized-menace",
    "lucian-purifier",
    "draven-glorious-executioner",
    "rek-sai-void-burrower",
    "ornn-fire-below-the-mountain",
    "jax-grandmaster-at-arms",
    "irelia-blade-dancer",
    "azir-emperor-of-the-sands",
    "ezreal-prodigal-explorer",
    "renata-glasc-chem-baroness",
    "sivir-battle-mistress",
    "fiora-grand-duelist",

    # Unleashed
    "jhin-virtuoso",
    "rengar-pridestalker",
    "pyke-bloodharbor-ripper",
    "vi-piltover-enforcer",
    "lillia-bashful-bloom",
    "master-yi-wuju-master",
    "vex-gloomist",
    "ivern-green-father",
    "diana-scorn-of-the-moon",
    "leblanc-deceiver",
    "khazix-voidreaver",
    "poppy-keeper-of-the-hammer",

    # Vendetta
    "akali-rogue-assassin",
    "renekton-butcher-of-the-sands",
    "zed-master-of-shadows",
    "nasus-curator-of-the-sands",
    "shen-eye-of-twilight",
    "jayce-defender-of-tomorrow",
    "mel-souls-reflection",
    "ambessa-matriarch-of-war",
    "kennen-heart-of-the-tempest",

    # Radiance
    "ekko-boy-who-shattered-time",
    "ziggs-hexplosives-expert",
    "mordekaiser-iron-revenant",
    "orianna-lady-of-clockwork",
    "ksante-pride-of-nazumah",
    "riven-the-exile",
    "seraphine-starry-eyed-songstress",
    "evelynn-agonys-embrace",
    "jarvan-iv-exemplar-of-demacia",
]


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

class Blocked(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def norm(s):
    return re.sub(
        r"[^a-z0-9]+",
        " ",
        s.casefold()
    ).strip()


# ---------------------------------------------------------------------------
# State management
# ---------------------------------------------------------------------------

def load_state():

    state = {}

    # Migrate previously saved decks.
    if DECKS_PATH.exists():

        with DECKS_PATH.open(encoding="utf-8") as f:

            for line in f:

                try:
                    rec = json.loads(line)

                    state[rec["url"]] = {
                        "url": rec["url"],
                        "status": "ok",
                        "at": rec.get("fetched_at", ""),
                        "note": "migrated",
                    }

                except (json.JSONDecodeError, KeyError):
                    continue

    # Load latest state records.
    if STATE_PATH.exists():

        with STATE_PATH.open(encoding="utf-8") as f:

            for line in f:

                try:
                    rec = json.loads(line)
                    state[rec["url"]] = rec

                except (json.JSONDecodeError, KeyError):
                    continue

    return state


def record(url, status, note=""):

    lead = ""

    if STATE_PATH.exists() and STATE_PATH.stat().st_size:

        with STATE_PATH.open("rb") as f:

            f.seek(-1, 2)

            if f.read(1) != b"\n":
                lead = "\n"

    with STATE_PATH.open("a", encoding="utf-8") as f:

        f.write(
            lead
            + json.dumps({
                "url": url,
                "status": status,
                "at": now(),
                "note": note,
            }, ensure_ascii=False)
            + "\n"
        )


def skip_statuses(args):

    skip = {
        "ok",
        "empty",
        "robots",
        "error",
    }

    if args.retry_empty:
        skip.discard("empty")

    if args.retry_errors:
        skip.discard("error")

    return skip


# ---------------------------------------------------------------------------
# Card database
# ---------------------------------------------------------------------------

def load_known(path):

    known = set()

    if not path:
        return known

    with open(path, newline="", encoding="utf-8") as f:

        for row in csv.DictReader(f):

            for col in ("name", "full_name"):

                if row.get(col):
                    known.add(norm(row[col]))

    print(f"Loaded {len(known)} known cards.")

    return known


# ---------------------------------------------------------------------------
# Robots.txt
# ---------------------------------------------------------------------------

def robots_allows(url):

    rp = robotparser.RobotFileParser()

    rp.set_url(BASE + "/robots.txt")

    try:
        rp.read()

    except Exception:

        sys.exit(
            "Could not read robots.txt. Refusing to continue."
        )

    return rp.can_fetch(UA, url), rp


# ---------------------------------------------------------------------------
# Page rendering
# ---------------------------------------------------------------------------

def render(page, url):

    resp = page.goto(
        url,
        wait_until="domcontentloaded",
        timeout=60000,
    )

    status = resp.status if resp else 0

    page.wait_for_timeout(3000)

    text = page.locator("body").inner_text()

    if (
        status in (401, 403, 429)
        or any(h in text.lower() for h in BLOCK_HINTS)
    ):
        raise Blocked(
            f"{url} -> HTTP {status}; stopping."
        )

    if status >= 400:
        raise RuntimeError(
            f"HTTP {status}: {url}"
        )

    return text


# ---------------------------------------------------------------------------
# Discover decks for a Legend
# ---------------------------------------------------------------------------

def discover_legend(page, legend, max_scrolls):

    """
    Query the community deck browser for one Legend.

    Example:
        /decks?legend=riven-the-exile

    Collects all community deck detail links from the rendered page.
    """

    query = urlencode({
        "legend": legend
    })

    url = f"{LIST_URL}?{query}"

    print(f"\nLegend: {legend}")
    print(f"Query: {url}")

    resp = page.goto(
        url,
        wait_until="domcontentloaded",
        timeout=60000,
    )

    status = resp.status if resp else 0

    if status in (401, 403, 429):

        raise Blocked(
            f"{url} -> HTTP {status}"
        )

    if status >= 400:

        raise RuntimeError(
            f"HTTP {status}: {url}"
        )

    page.wait_for_timeout(4000)

    links = set()

    def collect():

        hrefs = page.eval_on_selector_all(
            "a[href]",
            "els => els.map(a => a.href)"
        )

        before = len(links)

        for href in hrefs:

            parsed = urlparse(href)

            if parsed.netloc != urlparse(BASE).netloc:
                continue

            path = parsed.path

            if DECK_LINK_RE.match(path):

                deck_url = BASE + path.rstrip("/")

                links.add(deck_url)

        return len(links) - before

    collect()

    # Scroll to load additional decks.
    for i in range(max_scrolls):

        page.mouse.wheel(0, 3000)

        page.wait_for_timeout(2000)

        added = collect()

        print(
            f"  Scroll {i + 1}/{max_scrolls}: "
            f"+{added}, total {len(links)}"
        )

    print(
        f"  Found {len(links)} decks."
    )

    return links


# ---------------------------------------------------------------------------
# Discover all community decks
# ---------------------------------------------------------------------------

def discover_all(page, legends, max_scrolls):

    all_decks = set()

    for i, legend in enumerate(legends, 1):

        print()
        print("=" * 60)

        print(
            f"[LEGEND {i}/{len(legends)}]"
        )

        print("=" * 60)

        try:

            links = discover_legend(
                page,
                legend,
                max_scrolls,
            )

            before = len(all_decks)

            all_decks.update(links)

            new_unique = len(all_decks) - before

            print(
                f"  New unique decks: {new_unique}"
            )

        except Blocked:
            raise

        except Exception as e:

            print(
                f"  ERROR: {type(e).__name__}: {e}"
            )

    print()
    print("=" * 60)
    print("DISCOVERY SUMMARY")
    print("=" * 60)

    print(f"Legends queried: {len(legends)}")
    print(f"Unique decks found: {len(all_decks)}")

    return sorted(all_decks)


# ---------------------------------------------------------------------------
# Card parsing
# ---------------------------------------------------------------------------

def parse(text, known):

    cards = []
    uncounted = []

    for line in text.splitlines():

        line = line.strip()

        if not line:
            continue

        match = COUNT_LINE.match(line)

        if match:

            name = match.group(2).strip()

            if not known or norm(name) in known:

                cards.append({
                    "count": int(match.group(1)),
                    "name": name,
                })

        elif known and norm(line) in known:

            uncounted.append(line)

    return cards, uncounted


# ---------------------------------------------------------------------------
# Crawl decks
# ---------------------------------------------------------------------------

def crawl_decks(page, links, state, args, rp, known):

    skip = skip_statuses(args)

    fresh = [
        url for url in links
        if state.get(url, {}).get("status") not in skip
    ]

    remembered = len(links) - len(fresh)

    print()
    print("=" * 60)
    print("CRAWL QUEUE")
    print("=" * 60)

    print(f"Total unique decks: {len(links)}")
    print(f"Already remembered: {remembered}")
    print(f"New/retryable: {len(fresh)}")

    if args.max_decks > 0:
        todo = fresh[:args.max_decks]
    else:
        todo = fresh

    print(f"Scheduled to fetch: {len(todo)}")

    if not todo:
        print("Nothing to fetch.")
        return

    with DECKS_PATH.open(
        "a",
        encoding="utf-8",
    ) as out:

        for i, url in enumerate(todo, 1):

            print()
            print(f"[{i}/{len(todo)}] {url}")

            if not rp.can_fetch(UA, url):

                record(
                    url,
                    "robots",
                    "Disallowed by robots.txt",
                )

                print("  Skipped by robots.txt.")
                continue

            time.sleep(args.delay)

            try:

                text = render(page, url)

            except Blocked:
                raise

            except Exception as e:

                record(
                    url,
                    "error",
                    f"{type(e).__name__}: {e}"[:200],
                )

                print(
                    f"  ERROR: {type(e).__name__}: {e}"
                )

                continue

            # Save raw page text.
            key = hashlib.sha1(
                url.encode()
            ).hexdigest()[:12]

            raw_path = (
                OUT_DIR / "raw" / f"{key}.txt"
            )

            raw_path.write_text(
                text,
                encoding="utf-8",
            )

            # Parse cards.
            cards, uncounted = parse(
                text,
                known,
            )

            total = sum(
                card["count"] for card in cards
            )

            # Save deck record.
            result = {
                "url": url,
                "fetched_at": now(),
                "cards": cards,
                "uncounted_known": uncounted,
                "raw_file": f"raw/{key}.txt",
            }

            out.write(
                json.dumps(
                    result,
                    ensure_ascii=False,
                ) + "\n"
            )

            out.flush()

            status = "ok" if cards else "empty"

            record(
                url,
                status,
                f"raw/{key}.txt",
            )

            state[url] = {
                "url": url,
                "status": status,
                "at": now(),
            }

            print(
                f"  Parsed {len(cards)} unique card entries "
                f"({total} total copies)."
            )

            if not cards:

                print(
                    "  WARNING: No cards parsed. "
                    "Inspect the raw file."
                )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():

    ap = argparse.ArgumentParser(
        description="Crawl all Riftbound community Legends."
    )

    ap.add_argument(
        "--probe",
        action="store_true",
        help="Discover decks without fetching details.",
    )

    ap.add_argument(
        "--status",
        action="store_true",
        help="Show remembered deck status.",
    )

    ap.add_argument(
        "--max-decks",
        type=int,
        default=50,
        help="Maximum new decks per run. 0 = unlimited.",
    )

    ap.add_argument(
        "--max-scrolls",
        type=int,
        default=10,
        help="Scroll operations per Legend.",
    )

    ap.add_argument(
        "--legend",
        action="append",
        help="Only query a specific Legend slug. Repeatable.",
    )

    ap.add_argument(
        "--cards",
        help="Optional cards.csv database.",
    )

    ap.add_argument(
        "--retry-empty",
        action="store_true",
        help="Retry previously empty decks.",
    )

    ap.add_argument(
        "--retry-errors",
        action="store_true",
        help="Retry previously errored decks.",
    )

    ap.add_argument(
        "--delay",
        type=float,
        default=DELAY,
        help="Minimum seconds between deck requests.",
    )

    args = ap.parse_args()

    if args.max_decks < 0:
        ap.error("--max-decks must be >= 0")

    if args.max_scrolls < 0:
        ap.error("--max-scrolls must be >= 0")

    if args.delay < 0:
        ap.error("--delay must be >= 0")

    # Create directories.
    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / "raw").mkdir(exist_ok=True)

    # Load previous state.
    state = load_state()

    # Status mode.
    if args.status:

        counts = Counter(
            rec["status"] for rec in state.values()
        )

        print(
            f"{len(state)} decks remembered:",
            dict(counts) or "none",
        )

        return

    # Select Legends.
    if args.legend:

        legends = sorted(set(args.legend))

        invalid = [
            legend for legend in legends
            if legend not in LEGENDS
        ]

        if invalid:

            ap.error(
                f"Unknown Legend slug(s): {invalid}"
            )

    else:

        legends = LEGENDS

    # Check robots.txt.
    ok, rp = robots_allows(LIST_URL)

    if not ok:

        sys.exit(
            "robots.txt disallows /decks. Stopping."
        )

    args.delay = max(
        args.delay,
        rp.crawl_delay(UA) or 0,
    )

    known = load_known(args.cards)

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:

        browser = p.chromium.launch(
            headless=True
        )

        context = browser.new_context(
            user_agent=UA
        )

        page = context.new_page()

        try:

            print(
                f"\nQuerying {len(legends)} Legends..."
            )

            # Discover all decks across Legends.
            links = discover_all(
                page,
                legends,
                args.max_scrolls,
            )

            if args.probe:

                print()
                print("DISCOVERED DECK URLS:")

                for url in links:

                    status = state.get(
                        url, {}
                    ).get("status", "new")

                    print(f"[{status}] {url}")

                return

            # Fetch unique decks.
            crawl_decks(
                page,
                links,
                state,
                args,
                rp,
                known,
            )

        except Blocked as e:

            print(
                "\nBLOCKED:",
                e,
                file=sys.stderr,
            )

            sys.exit(2)

        finally:

            browser.close()


if __name__ == "__main__":
    main()
