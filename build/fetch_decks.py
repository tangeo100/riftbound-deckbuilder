#!/usr/bin/env python3
"""
Polite collector and parser for public RiftAtlas community decks.

Outputs:
  riftatlas_data/raw/<sha1>.txt          Original rendered page text
  riftatlas_data/decks.jsonl             Structured deck records
  riftatlas_data/training_sequences.jsonl
  riftatlas_data/state.jsonl             Append-only crawl state

The crawler queries the configured Legend list and deduplicates deck URLs.
It does not bypass access controls. It checks robots.txt, waits between
requests, and stops on 401/403/429 or bot-check pages.

Install:
    pip install playwright datasets
    playwright install chromium

Examples:
    python fetch_decks.py --probe --cards ./data/normalized/cards.jsonl
    python fetch_decks.py --max-decks 50 --from-hf
    python fetch_decks.py --status
    python fetch_decks.py --retry-empty --max-decks 50

Card catalog:
  --cards accepts either:
    - JSON array: [{"id": "...", "name": "...", ...}, ...]
    - JSONL: one card object per line (normalized or raw Wysme/riftbound-cards)
  Or pass --from-hf to load directly from Wysme/riftbound-cards on HuggingFace.

Edit UA to provide a real contact address before crawling.
"""

import argparse
import hashlib
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib import robotparser
from urllib.parse import quote, urljoin, urlparse

BASE = "https://riftatlas.com"
LIST_URL = BASE + "/decks"
HF_DATASET_ID = "Wysme/riftbound-cards"

# RiftAtlas community deck detail URL pattern used by this crawler.
DECK_LINK_RE = re.compile(r"^/decks/community/[^/?#]+/?$")

# Replace with a contact address you control.
UA = "riftdeck-personal-research/0.2 (contact: you@example.com)"
DELAY = 3.0

OUT_DIR = Path("riftatlas_data")
RAW_DIR = OUT_DIR / "raw"
STATE_PATH = OUT_DIR / "state.jsonl"
DECKS_PATH = OUT_DIR / "decks.jsonl"
SEQUENCES_PATH = OUT_DIR / "training_sequences.jsonl"

BLOCK_HINTS = (
    "captcha",
    "verify you are human",
    "just a moment",
    "access denied",
)

QUANTITY_RE = re.compile(r"^(\d+)\s*[xX×]$")
DATE_RE = re.compile(r"Updated\s+([A-Za-z]{3}\s+\d{1,2},\s+\d{4})")
CLONES_RE = re.compile(r"\b([\d,]+)\s+clones?\b", re.IGNORECASE)

SECTION_NAMES = {
    "LEGEND": "legend",
    "CHAMPION": "champion",
    "MAIN DECK": "main_deck",
    "SIDEBOARD": "side_deck",
    "SIDE DECK": "side_deck",
    "BATTLEFIELDS": "battlefields",
    "RUNES": "runes",
}

# One entry per printed Legend card. Master Yi has two distinct Legends.
# The query slugs are based on the RiftAtlas Legend filter naming convention.
LEGENDS = [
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
    "annie-dark-child",
    "master-yi-wuju-bladesman",
    "lux-lady-of-luminosity",
    "garen-might-of-demacia",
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
    "kha-zix-voidreaver",
    "poppy-keeper-of-the-hammer",
    "akali-rogue-assassin",
    "renekton-butcher-of-the-sands",
    "zed-master-of-shadows",
    "nasus-curator-of-the-sands",
    "shen-eye-of-twilight",
    "jayce-defender-of-tomorrow",
    "mel-souls-reflection",
    "ambessa-matriarch-of-war",
    "kennen-heart-of-the-tempest",
    "ekko-boy-who-shattered-time",
    "ziggs-hexplosives-expert",
    "mordekaiser-iron-revenant",
    "orianna-lady-of-clockwork",
    "k-sante-pride-of-nazumah",
    "riven-the-exile",
    "seraphine-starry-eyed-songstress",
    "evelynn-agonys-embrace",
    "jarvan-iv-exemplar-of-demacia",
]


class Blocked(Exception):
    """Raised when the site indicates access is blocked."""


def now():
    return datetime.now(timezone.utc).isoformat()


def clean_str(val):
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.casefold() in {"null", "none", "nan"}:
        return None
    return s


def norm(value):
    """Normalize names for tolerant matching while retaining canonical names."""
    value = str(value or "").casefold()
    value = value.replace("’", "'").replace("‘", "'")
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def read_json_or_jsonl(path):
    text = Path(path).read_text(encoding="utf-8-sig").strip()
    if not text:
        return []
    try:
        obj = json.loads(text)
        if isinstance(obj, list):
            return obj
        if isinstance(obj, dict):
            if isinstance(obj.get("cards"), list):
                return obj["cards"]
            return [obj]
    except json.JSONDecodeError:
        pass

    records = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON/JSONL at line {line_no}: {exc}") from exc
    return records


def load_hf_cards(dataset_id=HF_DATASET_ID, split="train"):
    """Load card records directly from HuggingFace datasets."""
    from datasets import load_dataset

    ds = load_dataset(dataset_id, split=split)
    return [dict(row) for row in ds]


def build_catalog_from_records(records):
    """
    Build lookup maps from normalized card records or raw HF dataset rows.
    Supports both (id, name) and (card_code, full_name / name).
    """
    by_name = {}
    by_id = {}

    for card in records:
        if not isinstance(card, dict):
            continue
        card_id = clean_str(card.get("id")) or clean_str(card.get("card_code"))
        full_name = clean_str(card.get("full_name"))
        base_name = clean_str(card.get("name"))
        canonical_name = full_name or base_name
        if not card_id or not canonical_name:
            continue

        canonical = {
            "id": card_id,
            "name": canonical_name,
        }
        by_id[canonical["id"]] = canonical

        for candidate in (canonical_name, base_name, full_name):
            if candidate and norm(candidate):
                by_name.setdefault(norm(candidate), canonical)

        for alias in card.get("aliases", []) or []:
            alias_str = clean_str(alias)
            if alias_str and norm(alias_str):
                by_name.setdefault(norm(alias_str), canonical)

    return by_name, by_id


def load_card_catalog(path=None, from_hf=False):
    """
    Return:
      by_normalized_name: normalized name -> canonical card record
      by_id: card id -> canonical card record
    """
    if from_hf:
        records = load_hf_cards()
        return build_catalog_from_records(records)

    if not path:
        return {}, {}

    records = read_json_or_jsonl(path)
    return build_catalog_from_records(records)


# ---------------------------------------------------------------- state ----

def load_state():
    """URL -> latest state record; also migrates URLs in an older decks.jsonl."""
    state = {}

    if DECKS_PATH.exists():
        with DECKS_PATH.open(encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    if rec.get("url"):
                        state[rec["url"]] = {
                            "url": rec["url"],
                            "status": "ok",
                            "at": rec.get("fetched_at", ""),
                            "note": "migrated from decks.jsonl",
                        }
                except (json.JSONDecodeError, AttributeError):
                    continue

    if STATE_PATH.exists():
        with STATE_PATH.open(encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    if rec.get("url"):
                        state[rec["url"]] = rec
                except (json.JSONDecodeError, AttributeError):
                    continue

    return state


def record_state(url, status, note=""):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    lead = ""
    if STATE_PATH.exists() and STATE_PATH.stat().st_size:
        with STATE_PATH.open("rb") as f:
            f.seek(-1, 2)
            if f.read(1) != b"\n":
                lead = "\n"

    item = {"url": url, "status": status, "at": now(), "note": note}
    with STATE_PATH.open("a", encoding="utf-8") as f:
        f.write(lead + json.dumps(item, ensure_ascii=False) + "\n")


def skip_statuses(args):
    skip = {"ok", "empty", "robots", "error"}
    if args.retry_empty:
        skip.discard("empty")
    if args.retry_errors:
        skip.discard("error")
    return skip


# --------------------------------------------------------------- crawling --

def robots_allows(url):
    rp = robotparser.RobotFileParser()
    rp.set_url(BASE + "/robots.txt")
    try:
        rp.read()
    except Exception as exc:
        print(f"Could not read robots.txt ({exc}); refusing to continue.",
              file=sys.stderr)
        sys.exit(1)
    return rp.can_fetch(UA, url), rp


def render(page, url):
    response = page.goto(url, wait_until="networkidle", timeout=45000)
    status = response.status if response else 0
    body_text = page.locator("body").inner_text(timeout=15000)

    if status in (401, 403, 429) or any(
        hint in body_text.casefold() for hint in BLOCK_HINTS
    ):
        raise Blocked(f"{url} -> HTTP {status}; stopping without retry/evasion.")

    return body_text


def legend_url(slug):
    return f"{LIST_URL}?legend={quote(slug, safe='-')}"


def discover_for_legend(page, slug, max_scrolls, delay):
    """Collect community deck URLs shown for one Legend filter."""
    url = legend_url(slug)
    render(page, url)
    links = set()

    for _ in range(max_scrolls + 1):
        hrefs = page.locator("a[href]").evaluate_all(
            "els => els.map(el => el.getAttribute('href')).filter(Boolean)"
        )
        for href in hrefs:
            absolute = urljoin(BASE, href)
            parsed = urlparse(absolute)
            if parsed.netloc == urlparse(BASE).netloc and DECK_LINK_RE.match(parsed.path):
                links.add(BASE + parsed.path.rstrip("/"))

        if _ < max_scrolls:
            page.mouse.wheel(0, 4000)
            time.sleep(delay)

    return links


def discover_all(page, legends, max_scrolls, delay):
    all_links = set()
    for index, slug in enumerate(legends, 1):
        print(f"[Legend {index}/{len(legends)}] {slug}")
        all_links.update(discover_for_legend(page, slug, max_scrolls, delay))
        time.sleep(delay)
    return sorted(all_links)


# --------------------------------------------------------------- parsing ---

def parse_metadata(lines, url, raw_file, legend_filter=None):
    metadata = {
        "url": url,
        "raw_file": raw_file,
        "title": None,
        "author": None,
        "updated_at": None,
        "legend_filter": legend_filter,
        "clones": None,
    }

    try:
        idx = lines.index("Back to Decks")
        if idx + 1 < len(lines):
            metadata["title"] = lines[idx + 1]

        header = lines[idx + 2:idx + 18]
        for line in header:
            if line.startswith("by "):
                metadata["author"] = line[3:].strip()
            match = DATE_RE.search(line)
            if match:
                try:
                    metadata["updated_at"] = datetime.strptime(
                        match.group(1), "%b %d, %Y"
                    ).date().isoformat()
                except ValueError:
                    pass
    except ValueError:
        pass

    boundary_candidates = [
        i for i, line in enumerate(lines)
        if line.casefold() in ("comments", "more decks", "more " + "decks")
    ]
    header_end = min(boundary_candidates) if boundary_candidates else min(len(lines), 60)
    header_text = "\n".join(lines[:header_end])
    clone_matches = list(CLONES_RE.finditer(header_text))
    if clone_matches:
        metadata["clones"] = int(clone_matches[-1].group(1).replace(",", ""))

    return metadata


def parse_sections(text, catalog_by_name):
    """
    Parse the visible deck sections.

    RiftAtlas text pattern:
        SECTION
        current/total
        3X
        Card Name
        cost / stats lines ...

    Card names are resolved against the supplied catalog. Unmatched card
    entries are retained in unknown_cards for review instead of being dropped.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    sections = {
        "legend": [],
        "champion": [],
        "main_deck": [],
        "battlefields": [],
        "side_deck": [],
        "runes": [],
    }
    unknown_cards = []
    current_section = None

    i = 0
    while i < len(lines):
        line = lines[i]
        section = SECTION_NAMES.get(line.upper())
        if section:
            current_section = section
            i += 1
            continue

        quantity_match = QUANTITY_RE.match(line)
        if quantity_match and current_section and i + 1 < len(lines):
            count = int(quantity_match.group(1))
            scraped_name = lines[i + 1].strip()
            matched = catalog_by_name.get(norm(scraped_name))

            if matched:
                sections[current_section].append({
                    "id": matched["id"],
                    "name": matched["name"],
                    "count": count,
                })
            else:
                unknown_cards.append({
                    "section": current_section,
                    "scraped_name": scraped_name,
                    "count": count,
                })

            i += 2
            continue

        if line.casefold() in ("comments", "more decks"):
            break

        i += 1

    return sections, unknown_cards


def make_training_sequence(deck):
    """
    Build an ID-based sequence. Each physical copy is repeated count times.
    Metadata such as title, author, date, and clone count is intentionally
    excluded from the card-prediction sequence.
    """
    sequence = ["<DECK>"]
    for field, marker in (
        ("legend", "<LEGEND>"),
        ("champion", "<CHAMPION>"),
        ("main_deck", "<MAIN_DECK>"),
        ("battlefields", "<BATTLEFIELDS>"),
        ("side_deck", "<SIDE_DECK>"),
        ("runes", "<RUNES>"),
    ):
        sequence.append(marker)
        for card in deck.get(field, []):
            sequence.extend([card["id"]] * int(card["count"]))
    sequence.append("<END_DECK>")
    return sequence


def validate_deck(deck):
    required = (
        "legend", "champion", "main_deck",
        "battlefields", "side_deck", "runes",
    )
    missing = [field for field in required if not deck.get(field)]
    issues = []

    if missing:
        issues.append("missing_sections:" + ",".join(missing))
    if deck.get("unknown_cards"):
        issues.append(f"unknown_cards:{len(deck['unknown_cards'])}")

    return "ok" if not issues else ";".join(issues)


# ------------------------------------------------------------------- main --

def main():
    parser = argparse.ArgumentParser(
        description="Fetch and structure public RiftAtlas community decks."
    )
    parser.add_argument("--probe", action="store_true",
                        help="discover deck URLs, print sample, and exit")
    parser.add_argument("--status", action="store_true",
                        help="summarize remembered URLs and exit")
    parser.add_argument("--max-decks", type=int, default=50,
                        help="maximum NEW decks to fetch this run")
    parser.add_argument("--max-scrolls", type=int, default=5,
                        help="scroll passes per Legend filter")
    parser.add_argument("--cards", default="./data/normalized/cards.jsonl",
                        help="card catalog JSON or JSONL with id/card_code and "
                             "name/full_name fields (default: ./data/normalized/cards.jsonl)")
    parser.add_argument("--from-hf", action="store_true",
                        help=f"load card catalog directly from {HF_DATASET_ID} via datasets")
    parser.add_argument("--legend", action="append", dest="legends",
                        help="only query this Legend slug; repeatable")
    parser.add_argument("--retry-empty", action="store_true",
                        help="retry URLs previously marked empty")
    parser.add_argument("--retry-errors", action="store_true",
                        help="retry URLs previously marked error")
    parser.add_argument("--delay", type=float, default=DELAY,
                        help="minimum seconds between page requests")
    args = parser.parse_args()

    if args.max_decks < 0:
        parser.error("--max-decks must be >= 0")
    if args.max_scrolls < 0:
        parser.error("--max-scrolls must be >= 0")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    state = load_state()
    if args.status:
        counts = Counter(item.get("status", "unknown") for item in state.values())
        print(f"{len(state)} URLs remembered:", dict(counts) or "none")
        return

    catalog_by_name, _ = load_card_catalog(args.cards, from_hf=args.from_hf)
    if not catalog_by_name:
        sys.exit(
            "No usable cards found in catalog. Expected objects with id/card_code and name/full_name."
        )

    legends = args.legends or LEGENDS
    invalid = sorted(set(legends) - set(LEGENDS))
    if invalid:
        sys.exit("Unknown Legend slug(s): " + ", ".join(invalid))

    allowed, rp = robots_allows(LIST_URL)
    if not allowed:
        sys.exit("robots.txt disallows the deck listing. Stopping.")

    crawl_delay = rp.crawl_delay(UA) or 0
    delay = max(args.delay, DELAY, float(crawl_delay))
    skip = skip_statuses(args)

    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            user_agent=UA,
            viewport={"width": 1440, "height": 1000},
        )
        page = context.new_page()

        try:
            links = discover_all(page, legends, args.max_scrolls, delay)
            fresh = [
                url for url in links
                if state.get(url, {}).get("status") not in skip
            ]

            print(
                f"Found {len(links)} unique deck links; "
                f"{len(links) - len(fresh)} remembered; "
                f"{len(fresh)} to visit."
            )

            if args.probe:
                for url in links[:25]:
                    status = state.get(url, {}).get("status", "new")
                    print(f"  [{status}] {url}")
                return

            todo = fresh[:args.max_decks]
            if not todo:
                print("No new decks to fetch.")
                return

            with DECKS_PATH.open("a", encoding="utf-8") as deck_out, \
                 SEQUENCES_PATH.open("a", encoding="utf-8") as seq_out:

                for index, url in enumerate(todo, 1):
                    if not rp.can_fetch(UA, url):
                        record_state(url, "robots", "disallowed by robots.txt")
                        print(f"[{index}/{len(todo)}] robots disallows {url}")
                        continue

                    time.sleep(delay)
                    try:
                        raw_text = render(page, url)
                    except Blocked:
                        raise
                    except Exception as exc:
                        note = f"{type(exc).__name__}: {exc}"[:300]
                        record_state(url, "error", note)
                        print(f"[{index}/{len(todo)}] error: {note}")
                        continue

                    key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
                    raw_name = f"{key}.txt"
                    raw_path = RAW_DIR / raw_name
                    raw_path.write_text(raw_text, encoding="utf-8")

                    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
                    metadata = parse_metadata(
                        lines, url, f"raw/{raw_name}"
                    )
                    sections, unknown_cards = parse_sections(
                        raw_text, catalog_by_name
                    )

                    deck = {
                        **metadata,
                        **sections,
                        "unknown_cards": unknown_cards,
                    }
                    deck["parse_status"] = validate_deck(deck)
                    deck["card_count_total"] = sum(
                        card["count"]
                        for field in sections.values()
                        for card in field
                    )

                    deck_out.write(json.dumps(deck, ensure_ascii=False) + "\n")
                    deck_out.flush()

                    sequence_record = {
                        "url": url,
                        "sequence": make_training_sequence(deck),
                        "parse_status": deck["parse_status"],
                    }
                    seq_out.write(
                        json.dumps(sequence_record, ensure_ascii=False) + "\n"
                    )
                    seq_out.flush()

                    recognized = deck["card_count_total"]
                    status = "ok" if recognized else "empty"
                    record_state(url, status, deck["parse_status"])

                    print(
                        f"[{index}/{len(todo)}] {url}: "
                        f"{recognized} recognized copies; "
                        f"{len(unknown_cards)} unknown entries; "
                        f"status={deck['parse_status']}"
                    )

        except Blocked as exc:
            print("BLOCKED:", exc, file=sys.stderr)
            sys.exit(2)
        finally:
            browser.close()


if __name__ == "__main__":
    main()