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
import difflib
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
DISCOVERY_PATH = OUT_DIR / "discovery.jsonl"
DISCOVERY_TTL_HOURS = 24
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

# Legend slug -> expected card name. The slug is the value used with the site's
# Legend filter. The names are checked against the card catalog at startup
# (resolve_legend_table), so a typo is reported instead of silently losing a
# Legend. Master Yi has two distinct Legends.
LEGENDS = {
    "kai-sa-daughter-of-the-void": "Kai'Sa, Daughter of the Void",
    "volibear-relentless-storm": "Volibear, Relentless Storm",
    "jinx-loose-cannon": "Jinx, Loose Cannon",
    "darius-hand-of-noxus": "Darius, Hand of Noxus",
    "ahri-nine-tailed-fox": "Ahri, Nine-Tailed Fox",
    "lee-sin-blind-monk": "Lee Sin, Blind Monk",
    "yasuo-unforgiven": "Yasuo, Unforgiven",
    "leona-radiant-dawn": "Leona, Radiant Dawn",
    "teemo-swift-scout": "Teemo, Swift Scout",
    "viktor-herald-of-the-arcane": "Viktor, Herald of the Arcane",
    "miss-fortune-bounty-hunter": "Miss Fortune, Bounty Hunter",
    "sett-the-boss": "Sett, The Boss",
    "annie-dark-child": "Annie, Dark Child",
    "master-yi-wuju-bladesman": "Master Yi, Wuju Bladesman",
    "lux-lady-of-luminosity": "Lux, Lady of Luminosity",
    "garen-might-of-demacia": "Garen, Might of Demacia",
    "rumble-mechanized-menace": "Rumble, Mechanized Menace",
    "lucian-purifier": "Lucian, Purifier",
    "draven-glorious-executioner": "Draven, Glorious Executioner",
    "rek-sai-void-burrower": "Rek'Sai, Void Burrower",
    "ornn-fire-below-the-mountain": "Ornn, Fire Below the Mountain",
    "jax-grandmaster-at-arms": "Jax, Grandmaster at Arms",
    "irelia-blade-dancer": "Irelia, Blade Dancer",
    "azir-emperor-of-the-sands": "Azir, Emperor of the Sands",
    "ezreal-prodigal-explorer": "Ezreal, Prodigal Explorer",
    "renata-glasc-chem-baroness": "Renata Glasc, Chem-Baroness",
    "sivir-battle-mistress": "Sivir, Battle Mistress",
    "fiora-grand-duelist": "Fiora, Grand Duelist",
    "jhin-virtuoso": "Jhin, Virtuoso",
    "rengar-pridestalker": "Rengar, Pridestalker",
    "pyke-bloodharbor-ripper": "Pyke, Bloodharbor Ripper",
    "vi-piltover-enforcer": "Vi, Piltover Enforcer",
    "lillia-bashful-bloom": "Lillia, Bashful Bloom",
    "master-yi-wuju-master": "Master Yi, Wuju Master",
    "vex-gloomist": "Vex, Gloomist",
    "ivern-green-father": "Ivern, Green Father",
    "diana-scorn-of-the-moon": "Diana, Scorn of the Moon",
    "leblanc-deceiver": "LeBlanc, Deceiver",
    "kha-zix-voidreaver": "Kha'Zix, Voidreaver",
    "poppy-keeper-of-the-hammer": "Poppy, Keeper of the Hammer",
    "akali-rogue-assassin": "Akali, Rogue Assassin",
    "renekton-butcher-of-the-sands": "Renekton, Butcher of the Sands",
    "zed-master-of-shadows": "Zed, Master of Shadows",
    "nasus-curator-of-the-sands": "Nasus, Curator of the Sands",
    "shen-eye-of-twilight": "Shen, Eye of Twilight",
    "jayce-defender-of-tomorrow": "Jayce, Defender of Tomorrow",
    "mel-souls-reflection": "Mel, Soul's Reflection",
    "ambessa-matriarch-of-war": "Ambessa, Matriarch of War",
    "kennen-heart-of-the-tempest": "Kennen, Heart of the Tempest",
    "ekko-boy-who-shattered-time": "Ekko, Boy Who Shattered Time",
    "ziggs-hexplosives-expert": "Ziggs, Hexplosives Expert",
    "mordekaiser-iron-revenant": "Mordekaiser, Iron Revenant",
    "orianna-lady-of-clockwork": "Orianna, Lady of Clockwork",
    "k-sante-pride-of-nazumah": "K'Sante, Pride of Nazumah",
    "riven-the-exile": "Riven, The Exile",
    "seraphine-starry-eyed-songstress": "Seraphine, Starry-Eyed Songstress",
    "evelynn-agonys-embrace": "Evelynn, Agony's Embrace",
    "jarvan-iv-exemplar-of-demacia": "Jarvan IV, Exemplar of Demacia",
}


class Blocked(Exception):
    """Raised when the site indicates access is blocked."""


class Stalled(Blocked):
    """Raised after repeated page-load failures; the run stops instead of pushing harder."""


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
            "type": (clean_str(card.get("type")) or clean_str(card.get("card_type")) or "").casefold(),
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
    response = page.goto(url, wait_until="domcontentloaded", timeout=45000)
    try:
        # JS-rendered pages: give requests a moment to settle, but don't hang
        # on a page that never goes network-idle.
        page.wait_for_load_state("networkidle", timeout=10000)
    except Exception as exc:
        if type(exc).__name__ != "TimeoutError":
            raise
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
    try:
        page.wait_for_selector('a[href*="/decks/community/"]', timeout=15000)
    except Exception as exc:
        if type(exc).__name__ != "TimeoutError":
            raise
        # no deck links appeared: an empty Legend, or a page that didn't finish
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


def load_discovery(max_age_hours):
    """slug -> set of deck URLs for Legends discovered recently enough to reuse."""
    cached = {}
    if not DISCOVERY_PATH.exists():
        return cached
    cutoff = datetime.now(timezone.utc).timestamp() - max_age_hours * 3600
    with DISCOVERY_PATH.open(encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
                when = datetime.fromisoformat(rec["at"]).timestamp()
                if when >= cutoff and rec.get("urls"):
                    cached[rec["slug"]] = set(rec["urls"])
            except (json.JSONDecodeError, KeyError, ValueError, TypeError, AttributeError):
                continue
    return cached


def record_discovery(slug, urls):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    lead = ""
    if DISCOVERY_PATH.exists() and DISCOVERY_PATH.stat().st_size:
        with DISCOVERY_PATH.open("rb") as f:
            f.seek(-1, 2)
            if f.read(1) != b"\n":
                lead = "\n"
    item = {"slug": slug, "urls": sorted(urls), "at": now()}
    with DISCOVERY_PATH.open("a", encoding="utf-8") as f:
        f.write(lead + json.dumps(item, ensure_ascii=False) + "\n")


def discover_all(page, legends, max_scrolls, delay, cache=None):
    """Return {deck url: set of Legend slugs whose filter surfaced it}.

    A Legend page that fails to load is retried once after a longer wait. If
    three Legends in a row fail, the run stops (Stalled) rather than pushing
    harder. Each finished Legend is cached in discovery.jsonl, so a re-run
    resumes instead of re-requesting everything. Empty results are not cached.
    """
    cache = cache or {}
    found, failed, streak = {}, [], 0
    for index, slug in enumerate(legends, 1):
        if slug in cache:
            print(f"[Legend {index}/{len(legends)}] {slug}: {len(cache[slug])} decks (cached)")
            urls = cache[slug]
        else:
            print(f"[Legend {index}/{len(legends)}] {slug}")
            urls = None
            for attempt in (1, 2):
                try:
                    urls = discover_for_legend(page, slug, max_scrolls, delay)
                    break
                except Blocked:
                    raise
                except Exception as exc:
                    first = (str(exc).splitlines() or [""])[0]
                    print(f"  attempt {attempt} failed: {type(exc).__name__}: {first}"[:220])
                    if attempt == 1:
                        time.sleep(delay * 3)
            if urls is None:
                failed.append(slug)
                streak += 1
                if streak >= 3:
                    raise Stalled(
                        "3 Legend pages in a row failed to load; stopping instead of "
                        "pushing harder. Finished Legends are cached. Try again later, "
                        "perhaps with a larger --delay."
                    )
                time.sleep(delay)
                continue
            streak = 0
            if urls:
                record_discovery(slug, urls)
            else:
                print("  0 decks found (none for this Legend, or the page did not finish loading)")
            time.sleep(delay)
        for url in urls:
            found.setdefault(url, set()).add(slug)
    if failed:
        print(f"{len(failed)} Legend page(s) failed to load: {failed}. "
              "Re-run to retry them; finished Legends are cached.")
    return found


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


SINGLE_CARD_SECTIONS = {"legend", "champion"}
PROGRESS_RE = re.compile(r"^\d+\s*/\s*\d+$")


def resolve_card(scraped_name, section, catalog_by_name, legend_alias=None):
    """Resolve a scraped name to a catalog card.

    Returns (card, how, candidates). Exact (normalized) match first. In the
    Legend section the page may show the title alone, the champion alone, or
    "Champion, Title": the Legend table's aliases cover those, and a hit on a
    non-Legend card is never accepted there. As a last resort a short name is
    accepted when exactly one Legend starts with it. Never guesses between several.
    """
    key = norm(scraped_name)
    hit = catalog_by_name.get(key)
    if hit and not (section == "legend" and hit.get("type") not in ("legend", "")):
        return hit, "exact", []
    if section == "legend" and key:
        entry = (legend_alias or {}).get(loose(scraped_name))
        if entry:
            return entry, "legend_alias", []
        legends = {
            c["id"]: c for c in catalog_by_name.values()
            if c.get("type") == "legend"
        }
        cands = [c for c in legends.values()
                 if norm(c["name"]).startswith(key + " ")]
        if len(cands) == 1:
            return cands[0], "legend_prefix", []
        return (None, "ambiguous" if cands else "no_match",
                sorted(c["name"] for c in cands))
    return None, "no_match", []


def parse_sections(text, catalog_by_name, legend_table=None):
    """
    Parse the visible deck sections.

    Counted entries look like:
        SECTION
        current/total
        3X
        Card Name
        cost / stats lines ...

    Legend and Champion are single-card sections, and the page may show them
    WITHOUT a "1X" line. For those, if no quantity line follows the header, the
    first of the next few lines that resolves to a catalog card is taken as the
    card (count 1). Unmatched entries are kept in unknown_cards, with the
    scraped text, instead of being dropped.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    legend_alias = build_legend_alias_map(legend_table)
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

    def add(section, scraped_name, count):
        card, how, candidates = resolve_card(
            scraped_name, section, catalog_by_name, legend_alias)
        if card:
            entry = {"id": card["id"], "name": card["name"], "count": count}
            if how != "exact":
                entry["match"] = how
            sections[section].append(entry)
            return
        unknown = {"section": section, "scraped_name": scraped_name, "count": count}
        if candidates:
            unknown["candidates"] = candidates
        unknown_cards.append(unknown)

    i = 0
    while i < len(lines):
        line = lines[i]
        section = SECTION_NAMES.get(line.upper())
        if section:
            current_section = section
            i += 1

            if section in SINGLE_CARD_SECTIONS:
                window = []
                j = i
                while (j < len(lines) and len(window) < 4
                       and not SECTION_NAMES.get(lines[j].upper())):
                    if not PROGRESS_RE.match(lines[j]):
                        window.append((j, lines[j]))
                    j += 1
                if window and not any(QUANTITY_RE.match(text_) for _, text_ in window):
                    for pos, candidate in window:
                        card, _, _ = resolve_card(
                            candidate, section, catalog_by_name, legend_alias)
                        if card:
                            add(section, candidate, 1)
                            i = pos + 1
                            break
                    else:
                        unknown_cards.append({
                            "section": section,
                            "scraped_name": window[0][1],
                            "count": 1,
                            "reason": "no quantity line and no catalog match",
                        })
            continue

        quantity_match = QUANTITY_RE.match(line)
        if quantity_match and current_section and i + 1 < len(lines):
            add(current_section, lines[i + 1].strip(), int(quantity_match.group(1)))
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


def loose(value):
    """Lowercase alphanumerics only, so apostrophes and hyphens don't matter."""
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def legend_aliases(expected):
    """[full name, title, champion] for "Champion, Title"; just [full] otherwise.

    The catalog names Legend cards by title alone ("Daughter of the Void"), so
    the title is what usually matches.
    """
    champion, sep, title = expected.partition(", ")
    return [expected, title, champion] if sep else [expected]


def resolve_legend_table(catalog_by_name, slugs=None):
    """Resolve each slug's expected card against the catalog.

    Tries the full name, then the title, then the champion name (only when no
    other Legend shares it, e.g. the two Master Yi Legends). Returns
    (table, unresolved):
      table:      slug -> {"id", "name", "aliases", "scan_aliases"} using the
                  catalog's own id and name
      unresolved: slug -> {"expected", "closest": [catalog names]}
    """
    cards = {c["id"]: c for c in catalog_by_name.values()}
    legends = [c for c in cards.values() if c.get("type") == "legend"]
    pool = legends or list(cards.values())  # catalogs without a type column
    by_loose = {}
    for card in pool:
        by_loose.setdefault(loose(card["name"]), card)
    # Starter-deck printings are named "<Title>, Starter"; also reach them as
    # "<Title>" unless a card with that exact name exists.
    for card in pool:
        base = re.sub(r",\s*starter$", "", card["name"], flags=re.IGNORECASE)
        if base != card["name"]:
            by_loose.setdefault(loose(base), card)

    owners = {}
    for slug, expected in LEGENDS.items():
        for alias in legend_aliases(expected):
            owners.setdefault(loose(alias), set()).add(slug)

    table, unresolved = {}, {}
    for slug in (slugs or LEGENDS):
        expected = LEGENDS[slug]
        names = legend_aliases(expected)
        own = [a for a in names if owners[loose(a)] == {slug}]
        hit = next((by_loose[loose(a)] for a in own if loose(a) in by_loose), None)
        if hit:
            champion = names[2] if len(names) == 3 else None
            table[slug] = {
                "id": hit["id"],
                "name": hit["name"],
                "aliases": own,
                "scan_aliases": [a for a in own if a != champion],
            }
        else:
            near = []
            for alias in names[:2]:
                for n in difflib.get_close_matches(loose(alias), list(by_loose), n=3, cutoff=0.6):
                    if n not in near:
                        near.append(n)
            unresolved[slug] = {
                "expected": expected,
                "closest": [by_loose[n]["name"] for n in near[:3]],
            }
    return table, unresolved


def build_legend_alias_map(legend_table):
    """loose(alias) -> {"id", "name"}, for the Legend section of a page."""
    alias_map = {}
    for entry in (legend_table or {}).values():
        for alias in entry.get("aliases", []):
            alias_map.setdefault(loose(alias), {"id": entry["id"], "name": entry["name"]})
    return alias_map


def scan_page_for_legend(raw_text, legend_table):
    """Find a Legend shown as a whole line in the page header area.

    Only lines before the first non-Legend section header are scanned, so a
    deck card that happens to share a Legend's title can't match. Returns the
    table entry only when exactly one distinct Legend matches.
    """
    by_loose = {}
    for entry in (legend_table or {}).values():
        for alias in entry.get("scan_aliases", []):
            by_loose.setdefault(loose(alias), entry)
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    stop = min(len(lines), 40)
    for i, line in enumerate(lines):
        section = SECTION_NAMES.get(line.upper())
        if section and section != "legend":
            stop = i
            break
    found = {}
    for line in lines[:stop]:
        entry = by_loose.get(loose(line))
        if entry:
            found[entry["id"]] = entry
    return next(iter(found.values())) if len(found) == 1 else None


def legend_debug(raw_text):
    """What the page showed where the Legend should be, for diagnosis."""
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    idx = next((i for i, line in enumerate(lines) if line.upper() == "LEGEND"), None)
    if idx is None:
        return {"header_found": False, "first_lines": lines[:25]}
    return {"header_found": True, "lines_after_header": lines[idx + 1:idx + 7]}


def reconcile_legend(deck, raw_text, filters, legend_table):
    """Cross-check / fill the Legend using the expected-Legend table.

    Order of trust: (1) what the page's LEGEND section parsed to, (2) a single
    Legend name shown on the page, (3) the Legend filter that surfaced the deck,
    used only when exactly one filter did (a deck can have only one Legend, so
    appearing under several filters means the filter isn't narrowing results).
    The page always wins over the filter; disagreement is flagged.
    """
    filters = sorted(filters or [])
    deck["legend_filters"] = filters
    deck["legend_filter"] = filters[0] if len(filters) == 1 else None
    table = legend_table or {}
    expected = table.get(deck["legend_filter"]) if deck["legend_filter"] else None

    if not deck["legend"] and table:
        scanned = scan_page_for_legend(raw_text, table)
        if scanned:
            deck["legend"] = [{"id": scanned["id"], "name": scanned["name"],
                               "count": 1, "match": "page_scan"}]
    if not deck["legend"] and expected:
        deck["legend"] = [{"id": expected["id"], "name": expected["name"],
                           "count": 1, "match": "legend_filter"}]

    got = [card["id"] for card in deck["legend"]]
    how = deck["legend"][0].get("match") if deck["legend"] else None
    if not got:
        check = "none"
    elif how == "legend_filter":
        check = "filter_fallback"
    elif expected:
        check = "agree" if got == [expected["id"]] else "mismatch"
    else:
        check = "page_only"
    deck["legend_check"] = check

    if how in ("page_scan", "legend_filter"):
        stray = [u for u in deck["unknown_cards"] if u["section"] == "legend"]
        if stray:
            deck["unknown_cards"] = [u for u in deck["unknown_cards"] if u["section"] != "legend"]
            deck["legend_page_text"] = [u["scraped_name"] for u in stray]
    if not deck["legend"]:
        deck["legend_debug"] = legend_debug(raw_text)

    sections = ("legend", "champion", "main_deck", "battlefields", "side_deck", "runes")
    deck["card_count_total"] = sum(c["count"] for field in sections for c in deck[field])
    deck["parse_status"] = validate_deck(deck)
    if check == "mismatch":
        deck["parse_status"] = (
            "legend_mismatch" if deck["parse_status"] == "ok"
            else deck["parse_status"] + ";legend_mismatch"
        )


def build_deck(url, raw_file, raw_text, catalog_by_name, legend_filters=None, legend_table=None):
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    metadata = parse_metadata(lines, url, raw_file)
    sections, unknown_cards = parse_sections(raw_text, catalog_by_name, legend_table)
    deck = {**metadata, **sections, "unknown_cards": unknown_cards}
    reconcile_legend(deck, raw_text, legend_filters, legend_table)
    return deck


def reparse(catalog_by_name, legend_table):
    """Re-parse saved pages in riftatlas_data/raw with no network access.

    Reads decks.jsonl, writes decks.reparsed.jsonl and
    training_sequences.reparsed.jsonl next to it, and leaves the originals alone.
    Decks saved before legend filters were recorded have none, so they rely on
    the page text alone.
    """
    if not DECKS_PATH.exists():
        sys.exit("No decks.jsonl to reparse.")
    out_decks = OUT_DIR / "decks.reparsed.jsonl"
    out_seqs = OUT_DIR / "training_sequences.reparsed.jsonl"
    total = missing_raw = with_legend = 0
    statuses, checks = Counter(), Counter()

    with DECKS_PATH.open(encoding="utf-8") as src, \
         out_decks.open("w", encoding="utf-8") as deck_f, \
         out_seqs.open("w", encoding="utf-8") as seq_f:
        for line in src:
            try:
                old = json.loads(line)
            except json.JSONDecodeError:
                continue
            raw_file = old.get("raw_file")
            raw_path = OUT_DIR / raw_file if raw_file else None
            if not raw_path or not raw_path.exists():
                missing_raw += 1
                continue
            filters = old.get("legend_filters") or (
                [old["legend_filter"]] if old.get("legend_filter") else []
            )
            deck = build_deck(
                old["url"], raw_file, raw_path.read_text(encoding="utf-8"),
                catalog_by_name, filters, legend_table,
            )
            deck_f.write(json.dumps(deck, ensure_ascii=False) + "\n")
            seq_f.write(json.dumps({
                "url": deck["url"],
                "sequence": make_training_sequence(deck),
                "parse_status": deck["parse_status"],
            }, ensure_ascii=False) + "\n")
            total += 1
            with_legend += bool(deck["legend"])
            statuses[deck["parse_status"]] += 1
            checks[deck["legend_check"]] += 1

    print(f"Reparsed {total} decks ({missing_raw} skipped: raw page missing); "
          f"{with_legend} have a Legend.")
    print("  legend_check:", dict(checks))
    for status, n in statuses.most_common(8):
        print(f"  {n:5}  {status}")
    print(f"Wrote {out_decks} and {out_seqs}; originals untouched.")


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
    parser.add_argument("--rediscover", action="store_true",
                        help="ignore cached Legend listings (discovery.jsonl)")
    parser.add_argument("--reparse", action="store_true",
                        help="re-parse saved pages in riftatlas_data/raw "
                             "(no network) into *.reparsed.jsonl files")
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

    legend_table, unresolved = resolve_legend_table(catalog_by_name)
    if unresolved:
        print(f"{len(unresolved)} of {len(LEGENDS)} Legend names do not resolve "
              "against the card catalog:", file=sys.stderr)
        catalog_legends = sorted({
            c["name"] for c in {c["id"]: c for c in catalog_by_name.values()}.values()
            if c.get("type") == "legend"
        })
        print(f"Catalog has {len(catalog_legends)} Legend cards"
              + (f", e.g. {catalog_legends[:5]}" if catalog_legends else
                 " (no cards with type 'legend'; check the card catalog)"),
              file=sys.stderr)
        for slug, info in unresolved.items():
            print(f"  {slug}: expected {info['expected']!r}; "
                  f"closest: {info['closest'] or 'none'}", file=sys.stderr)

    claimed = {entry["id"] for entry in legend_table.values()}
    unclaimed = sorted({
        c["name"] for c in {c["id"]: c for c in catalog_by_name.values()}.values()
        if c.get("type") == "legend" and c["id"] not in claimed
    })
    if unclaimed:
        print(f"{len(unclaimed)} Legend cards in the catalog have no entry in LEGENDS "
              f"(new printings?): {unclaimed}", file=sys.stderr)

    if args.reparse:
        reparse(catalog_by_name, legend_table)
        return

    legends = args.legends or list(LEGENDS)
    invalid = sorted(set(legends) - set(LEGENDS))
    if invalid:
        sys.exit("Unknown Legend slug(s): " + ", ".join(invalid))

    blocking = [slug for slug in legends if slug in unresolved]
    if blocking:
        sys.exit("Fix these Legend names in LEGENDS (or the card catalog) before "
                 "crawling: " + ", ".join(blocking))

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
            cache = {} if args.rediscover else load_discovery(DISCOVERY_TTL_HOURS)
            filters = discover_all(page, legends, args.max_scrolls, delay, cache)
            links = sorted(filters)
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
                multi = sum(1 for url in links if len(filters[url]) > 1)
                print(f"Filter check: {multi} of {len(links)} decks surfaced under "
                      "more than one Legend filter (0 expected if the filter narrows results).")
                for url in links[:25]:
                    status = state.get(url, {}).get("status", "new")
                    print(f"  [{status}] {url}  filters={sorted(filters[url])}")
                return

            todo = fresh[:args.max_decks]
            if not todo:
                print("No new decks to fetch.")
                return

            with DECKS_PATH.open("a", encoding="utf-8") as deck_out, \
                 SEQUENCES_PATH.open("a", encoding="utf-8") as seq_out:

                error_streak = 0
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
                        error_streak += 1
                        if error_streak >= 3:
                            raise Stalled(
                                "3 deck pages in a row failed to load; stopping instead "
                                "of pushing harder. Retry later with --retry-errors."
                            )
                        continue

                    error_streak = 0
                    key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
                    raw_name = f"{key}.txt"
                    raw_path = RAW_DIR / raw_name
                    raw_path.write_text(raw_text, encoding="utf-8")

                    deck = build_deck(
                        url, f"raw/{raw_name}", raw_text, catalog_by_name,
                        sorted(filters.get(url, ())), legend_table,
                    )
                    unknown_cards = deck["unknown_cards"]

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
                        f"status={deck['parse_status']}; "
                        f"legend={deck['legend_check']}"
                    )
                    for unk in unknown_cards[:5]:
                        print(f"    unknown [{unk['section']}]: {unk['scraped_name']!r}")

        except Blocked as exc:
            print("STOPPED:" if isinstance(exc, Stalled) else "BLOCKED:", exc, file=sys.stderr)
            sys.exit(2)
        finally:
            browser.close()


if __name__ == "__main__":
    main()