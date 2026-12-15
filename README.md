# riftdeck

A fine-tuned language model that builds legal Riftbound decks for a given Legend, plus an interpretable scorer that assigns each card a value and explains why it belongs in the deck.

Status (December 2026): early implementation. The data pipeline is in place: card normalization, a legality engine, a synthetic deck generator, and a RiftAtlas deck crawler. The scorer, fine-tuning, constrained decoding, and reranking are not implemented yet.

## Goals

1. **Generate legal decks.** Given a Legend, produce a complete, rule-valid deck: Legend, Chosen Champion, 40-card Main Deck, 12 Runes, 3 Battlefields.
2. **Make the choices explainable.** Each card in a generated deck has a value and a reason, computed by a scorer that is interpretable by construction, not by inspecting the language model.
3. **Measure card power.** Report inclusion, lift (win-rate contribution), and play rate, with sample sizes, rather than a single opaque score.

## Scope (v1)

- Multiple Riftbound sets supported simultaneously (Origins, Spiritforged, future releases).
- Cards organized by set: `data/normalized/<set>/cards.jsonl`.
- Combined index at `data/normalized/cards.jsonl` for cross-set deck building.
- Sets rotate over ~2 years; old cards remain accessible until manually removed or overwritten.

## Deck structure

| Component | Count | Constraint |
|---|---|---|
| Legend | 1 | Defines the domain identity of the deck |
| Chosen Champion | 1 | A champion unit matching the Legend; counts as one of the 40 main deck cards |
| Main Deck | 40 | 39 cards + Chosen Champion. Every card's domains must be within the Legend's domains. Max 3 copies of any card. |
| Runes (rune deck) | 12 | Domains must be within the Chosen Champion's domain identity |
| Battlefields | 3 | Each with a unique name |

Source: Riftbound core rules (deck construction) and tournament deck-building rules. A sideboard appeared in one third-party source but is not in the core rules; it is excluded from v1.

## Generation pipeline

The model generates the deck in a fixed order. Each step narrows the next:

1. **Legend** (given as input)
2. **Chosen Champion**
3. **Battlefields**
4. **Runes**
5. **Main Deck** (39 cards + Chosen Champion)

Output is a deterministic serialization so the structure is learned consistently:

```
LEGEND: <name>
CHAMPION: <name>
BATTLEFIELDS: <name> | <name> | <name>
RUNES: <count>x <rune> ...
MAIN:
<count>x <card>
...
```

The deck crawler's `training_sequences.jsonl` uses a different section order and card IDs instead of names (see [Deck crawler](#2-deck-crawler)). It has to be converted to this format before fine-tuning.

### Constrained decoding

Legality is enforced during generation, not hoped for:

- Only domains allowed by the Legend or Champion can be emitted.
- Cards already at 3 copies are masked.
- Section sizes are enforced (exactly 40 main, 12 runes, 3 battlefields).

Implementation plan: start with rejection sampling (generate, check, retry) as a baseline, then move to a token-level logits processor over a trie of card names.

## Components

### 1. Card data

- **Source**: CSV from the HuggingFace dataset `Wysme/riftbound-cards` (`cards.csv` and `card_errata.csv`), downloaded once and cached under `data/raw/`. The dataset is refreshed upstream regularly and includes errata corrections (`ability_corrected`). Direct API calls to riftcodex.com are not used; the cached CSV is the authoritative source.
- **Storage by set**: each set has its own directory under `data/normalized/<set>/cards.jsonl`.
- **Combined index**: `data/normalized/cards.jsonl` (all sets together, used for deck building and as the crawler's card catalog).
- **Set metadata**: `data/normalized/sets.json`.
- **Configured sets** (CSV `set_code` to set key): `ogn`/`ogs` to `origins`, `sfd` to `spiritforged`, `unl` to `unleashed`, `ven` to `vendetta`, `rad` to `radiance`. Rows with any other set code are skipped.
- **Normalized record**: `id` (the CSV `card_code`), `name` (the card's full name, e.g. `Ahri, Alluring`), `type` (lowercased: unit, spell, gear, rune, legend, battlefield, ...), `set`, `domains`, `cost` (the CSV `energy` column), `might`, `effect` (the errata-corrected ability text when present, otherwise the original).
- New sets get their own directory; old sets remain accessible.

Fetch script (`fetch_cards.py`):

```bash
# Normalize all configured sets (downloads first if data/raw/cards.csv is missing)
python fetch_cards.py

# Download if the cache is missing. An existing cache is NOT re-downloaded;
# delete data/raw/cards.csv (and card_errata.csv) to refresh it.
python fetch_cards.py --download

# Only some sets. Repeat --set for each one (it does not take a list).
python fetch_cards.py --set origins
python fetch_cards.py --set origins --set spiritforged
```

Things to know about the card data:

- **A `--set` run rewrites the combined index.** `data/normalized/cards.jsonl` and `sets.json` are rebuilt from only the sets processed in that run. After a partial run, run `python fetch_cards.py` with no `--set` to restore the full index. The crawler reads this file, so a partial index makes valid deck cards show up as unknown.
- **Legend cards are named by title only** in the catalog, e.g. `Daughter of the Void`, not `Kai'Sa, Daughter of the Void`. Four Legends exist only as starter-deck printings and carry a suffix: `Dark Child, Starter`, `Wuju Bladesman, Starter`, `Lady of Luminosity, Starter`, `Might of Demacia, Starter`. The catalog has 58 Legend cards.
- **Showcase and alternate-art printings are separate rows** (e.g. `rad-r01` and `rad-r01a`). They are not merged, so one card can have several IDs.
- **The champion's name and the Legend-to-champion link are not in the normalized record.** The CSV `tags`, `card_type_labels`, and `subtitle` columns are not carried over, so "a champion unit matching the Legend" cannot be checked from the normalized data alone.

### 2. Deck crawler

`build/fetch_decks.py` collects public community decks from riftatlas.com into `riftatlas_data/`. It is a Playwright (headless Chromium) crawler, and every path below is relative to the directory you run it from, so run it from the repository root.

**Setup**

```bash
pip install playwright datasets
playwright install chromium
```

Edit the `UA` constant in the script to include a contact address you control before crawling.

**How it works**

1. **Discover.** For each Legend in the `LEGENDS` table, load `riftatlas.com/decks?legend=<slug>`, scroll, and collect deck links of the form `/decks/community/<id>`. Each deck remembers every Legend filter that surfaced it.
2. **Fetch.** Render each new deck page and save its text to `riftatlas_data/raw/<sha1-of-url>.txt`.
3. **Parse.** Read the page's sections (`LEGEND`, `CHAMPION`, `MAIN DECK`, `BATTLEFIELDS`, `RUNES`, optionally a side deck) and resolve card names against the card catalog (`--cards`, default `./data/normalized/cards.jsonl`, or `--from-hf`). Unmatched names are kept in `unknown_cards`, not dropped.

**The `LEGENDS` table** maps each Legend slug to its expected card name (58 entries, including the two Master Yi Legends). At startup every name is matched against the catalog, by full name, then title, then champion name when no other Legend shares it, then with a `, Starter` suffix removed. Unresolved names are printed with the closest catalog names, and the crawl will not start if a selected Legend is unresolved. Catalog Legends with no table entry are also reported, which is how a newly printed Legend shows up.

**Legend resolution per deck**, in order of trust:

1. The page's `LEGEND` section (a full name, a title, or a champion name; with or without a `1X` line).
2. A single Legend name shown in the page header area.
3. The Legend filter that surfaced the deck, used only when exactly one filter did. A deck has one Legend, so a deck found under several filters means the filter is not narrowing results, and it is not used.

The page always wins over the filter. `legend_check` records which path applied: `agree`, `mismatch`, `page_only`, `filter_fallback`, or `none`. When no Legend is found, `legend_debug` holds the lines the page showed where the Legend should be.

**Outputs** (in `riftatlas_data/`)

| File | Contents |
|---|---|
| `raw/<sha1>.txt` | Rendered page text for each fetched deck (not raw HTML) |
| `decks.jsonl` | One structured record per deck (below) |
| `training_sequences.jsonl` | One card-ID token sequence per deck |
| `state.jsonl` | Append-only record of every visited URL and its status |
| `discovery.jsonl` | Per-Legend deck lists, reused for 24 hours |
| `decks.reparsed.jsonl`, `training_sequences.reparsed.jsonl` | Written by `--reparse`; the originals are left untouched |

A deck record has: `url`, `raw_file`, `title`, `author`, `updated_at`, `clones`, `legend_filter`, `legend_filters`, `legend_check`, the sections `legend`, `champion`, `main_deck`, `battlefields`, `side_deck`, `runes` (each a list of `{id, name, count}`, plus `match` when the card was not an exact name match), `unknown_cards`, `parse_status`, and `card_count_total`.

`parse_status` is `ok` or a `;`-joined list of `missing_sections:<names>`, `unknown_cards:<n>`, and `legend_mismatch`. A deck counts as saved (`state` status `ok`) when at least one card was recognized, which is a weaker test than `parse_status == ok`.

`training_sequences.jsonl` records look like `<DECK> <LEGEND> id id <CHAMPION> id <MAIN_DECK> id id id ... <BATTLEFIELDS> ... <SIDE_DECK> ... <RUNES> ... <END_DECK>`, with each card ID repeated once per copy and no metadata. The section order is Legend, Champion, Main Deck, Battlefields, Side Deck, Runes, which differs from the generation order above.

**Visit state** (`state.jsonl`)

| Status | Meaning | Visited again? |
|---|---|---|
| `ok` | Fetched and at least one card recognized | No |
| `empty` | Fetched but no cards recognized | Only with `--retry-empty` |
| `robots` | Disallowed by `robots.txt` | No |
| `error` | Timeout or other failure | Only with `--retry-errors` |

A block (HTTP 401/403/429 or a bot-check page) is not recorded, so that deck is tried again on the next run.

**Politeness and failure handling**

- Reads `robots.txt` first and stops if the deck listing is disallowed.
- Waits at least 3 seconds between requests (`--delay` to raise it, or longer if `robots.txt` asks).
- Stops immediately, with no retry or workaround, on HTTP 401/403/429 or a bot-check page (exit code 2).
- A Legend listing that fails to load is retried once after a longer wait. Three failures in a row (Legend listings or deck pages) stop the run (exit code 2, `STOPPED:`) instead of pushing harder.
- Finished Legend listings are cached, so a re-run resumes. `--rediscover` ignores the cache.
- `--max-decks` (default 50) counts only new decks.

**Notes on the source.** RiftAtlas's terms say users keep the rights to decks they post and that others may copy decks they publish, and they prohibit getting around access limits. They do not mention automated collection. The contact address is hello@riftatlas.com; ask before large runs.

### 3. Legality engine

- A pure-Python `check_deck` function that returns a list of human-readable errors.
- Used for training-data filtering, constrained-decoding validation, and evaluation.
- Unit-tested against known legal decks and deliberately illegal ones.

### 4. Generator

- Qwen 3.5 9B, fine-tuned with QLoRA (or LoRA) via SFT on legal decks.
- Input: the Legend (and optionally a short card-pool description).
- Output: the serialized deck above.
- Held-out evaluation splits by Legend, not by deck, to avoid memorization.

### 5. Interpretable scorer

- An additive model over a deck:

  `score(deck | legend) = Σ v(card | legend) + Σ s(i, j | legend) + structural terms`

  - `v`: per-card value for the Legend.
  - `s`: sparse pairwise synergy, reported separately.
  - Structural terms: mana curve deviation and domain balance.
- Linear or factorization-machine model, so per-card attribution is exact.
- Explanations are computed from the scorer:
  - **Per-card value**, with sample size.
  - **Marginal contribution**: score change from swapping the card for the best legal alternative.
  - **Top synergy pairs** in the deck.
  - **Rule-based reasons**: curve, domain balance, copy limits.

### 6. Reranking and guidance

- v1: generate N legal decks, score them, return the best with its explanation.
- Later: guide decoding or fine-tune on high-scoring decks.

## Card power metrics

| Metric | Definition | Role |
|---|---|---|
| Inclusion rate | Share of Legend decks that run the card | Context: how the card is used |
| Lift | Shrunk difference in win rate, games with the card minus games without it, per Legend | Primary power signal |
| Play rate when drawn | How often the card is cast once drawn | Explains outliers: powerful but hard to use vs. weak |

- Lift is computed per Legend and shrunk toward the Legend average (empirical Bayes or a prior) for low-sample cards.
- Sample sizes are reported beside every value.
- The main view is a scatter of lift against inclusion. A raw "win rate : inclusion" ratio is not used because it is unstable for rarely played cards.
- Inclusion-based values are labeled as such and are not presented as strength.

## Data Sources

| Data | Source | Used for | Notes |
|---|---|---|---|
| Card database | HuggingFace `Wysme/riftbound-cards` (CSV) | Card table, legality checks, scoring | Downloaded once and cached; includes errata corrections |
| Decklists | riftatlas.com community decks | Training decks, inclusion rates | Collected by `build/fetch_decks.py`; see the crawler notes above |
| Game results | TBD | Lift, play rate | Not collected yet. Candidates seen but not used: riftdecks.com (blocks automated requests), riftbound.gg (its terms grant no reuse rights), Riot's published event "Top Decks" articles. Terms for each are unchecked. |
| Banned cards | `rules/banned_cards.json` | Legality enforcement | Currently empty; add banned cards as needed |

Licensing: Riot owns the card data. Use is limited to non-commercial, personal use. Do not publish or sell the dataset. The dataset card also asks users not to aggregate metagame data from the card dataset; keep card data and decklists as separate sources. RiftAtlas decks are user-submitted content subject to its Terms of Service.

## Evaluation

- **Legality rate**: 100% under constrained decoding.
- **Held-out Legends**: overlap with human decks (Jaccard), curve and domain-balance statistics.
- **Diversity**: distinct decks produced per Legend.
- **Scorer validity**: top-valued cards for known Legends should match what experienced players would expect; validate by hand on a few Legends.
- **Later**: win rate against reference decks, once a game engine or game data is available.

## Phases

0. **Environment setup**: ROCm-enabled PyTorch on Linux or WSL2; load and generate with Qwen 3.5 9B.
1. **Card data**: fetch, normalize, and cache the HuggingFace dataset (`fetch_cards.py`). Done.
2. **Legality engine**: `check_deck` with ban list support and domain validation (`rules/check_deck.py`).
3. **Training data**: random legal decks (format) and human decklists (signal). The synthetic generator (`build/generate_decks.py`) and the RiftAtlas crawler (`build/fetch_decks.py`) are written. See [Training data](#training-data).
4. **Scorer**: presence matrix, linear model, marginal contribution, rule-based reasons. Not started.
5. **Fine-tune**: SFT with QLoRA, Legend-held-out evaluation. Not started.
6. **Constrained decoding**: rejection sampling first, then the logits processor. Not started.
7. **Reranking**: score candidates and attach explanations. Not started.
8. **Metrics**: lift and play rate once game data exists. Not started.

## Training data

Two sources: synthetic legal decks for format, and real decklists for signal.

### Synthetic legal decks

```bash
python build/generate_decks.py --count 5000
```

Creates structurally valid decks, with the legality engine checking each one.

**Output**: `data/normalized/training_decks.jsonl`

### Real decks from riftatlas.com

Run the crawler (see [Deck crawler](#2-deck-crawler) and [`FETCHER_README.md`](FETCHER_README.md)). Before using `riftatlas_data/decks.jsonl` for training:

- **Filter it.** The file includes decks with a missing Legend, unknown cards, or other parse problems. Keep decks whose `legend` is filled, `unknown_cards` is empty, and `legend_check` is not `none` or `mismatch`, and that pass `check_deck`. Every deck without a side deck gets `missing_sections:side_deck` in `parse_status` (the parser currently expects one), so do not filter on `parse_status == ok` alone.
- **Convert it.** Fine-tuning data uses the name-based serialization in the generation pipeline. Map card IDs to names through the catalog and put the sections in generation order.
- **Check the schema before concatenating.** `decks.jsonl` records have the structure documented above. Confirm that `training_decks.jsonl` uses the same fields before combining the files.

## Open questions and known gaps

- **Chosen Champion link.** The normalized card record does not carry the tags that tie a champion unit to its Legend, so the "matching champion" rule needs that data added.
- **Main deck count on RiftAtlas pages.** The crawler stores the `CHAMPION` section separately from `MAIN DECK`. Whether the page's main deck lists 39 or 40 cards (champion included or not) has not been confirmed.
- **Side deck.** The parser records a side deck and expects one, while v1 excludes it. Verify whether a sideboard exists in the official rules for the target format, then align the parser.
- **Legend filter.** It is assumed that `?legend=<slug>` narrows the deck list. `--probe` prints how many decks appear under more than one filter (expected 0 if it works).
- **Page layout assumptions.** The parser expects sections as `SECTION`, `current/total`, `3X`, then the card name. Page changes on the site would break it, and `legend_debug` and `unknown_cards` are the first places to look.
- **Crawling permission.** RiftAtlas's terms do not address automated collection. No explicit permission has been obtained.
- **Duplicate card IDs.** Alternate-art printings have separate IDs; decide how to merge them before building the scorer's presence matrix.
- **Game-level results**: unknown whether public data exists; may need a simulator or self-collected games for lift and play rate.
- **ROCm support**: verify ROCm compatibility for the RX 7800 XT with QLoRA on the target PyTorch version (AMD).

## Repository layout

```
riftbound-deckbuilder/
  README.md                      # This file
  FETCHER_README.md              # Fetching real decks from riftatlas.com

  config.py                      # Project configuration (sets, deck limits)
  requirements.txt               # All dependencies (core + fetcher combined)

# Note: Playwright browsers must be installed separately after pip install
#     playwright install chromium

  fetch_cards.py                 # Download and normalize cards from HuggingFace
  check_db.py                    # Utility script to inspect the card database

  data/
    models.py                    # Data models (Card, Deck, etc.)
    raw/                         # Cached HuggingFace CSVs (cards.csv, card_errata.csv)
    normalized/
      cards.jsonl                # Combined index of all sets
      sets.json                  # Set metadata and card counts
      origins/cards.jsonl        # Per-set directories
      spiritforged/cards.jsonl
      unleashed/cards.jsonl
      vendetta/cards.jsonl
      radiance/cards.jsonl

  riftatlas_data/                # Created by build/fetch_decks.py in the directory it is run from
    raw/                         # Rendered page text per deck (<sha1>.txt)
    decks.jsonl                  # Structured deck records
    training_sequences.jsonl     # Card-ID token sequences
    state.jsonl                  # Visit state (ok / empty / robots / error)
    discovery.jsonl              # Cached per-Legend deck lists
    *.reparsed.jsonl             # Output of --reparse

  build/
    fetch_decks.py               # RiftAtlas crawler (Playwright)
    generate_decks.py            # Generate synthetic legal decks
    generate_training_data.py    # Simple synthetic deck generator

  scorer/                        # Card scoring and explanations (TBD)
  rules/
    check_deck.py                # Legality engine with ban list validation
    banned_cards.json            # Currently banned cards configuration
    test_check_deck.py           # Unit tests for legality engine
```

## Quick Reference

Run all commands from the repository root.

### Card data

- **Normalize all sets** (downloads first if the cache is missing): `python fetch_cards.py`
- **Download if the cache is missing**: `python fetch_cards.py --download`
- **Refresh the cache**: delete `data/raw/cards.csv` and `data/raw/card_errata.csv`, then run `python fetch_cards.py`
- **Specific sets** (repeat the flag): `python fetch_cards.py --set origins --set spiritforged`. This rewrites the combined index with only those sets; run without `--set` to restore it.
- **Inspect the database**: `python check_db.py`

### Deck fetching

- **Discover only** (prints a sample, plus how many decks appear under more than one Legend filter): `python build/fetch_decks.py --probe`
- **Fetch up to 50 new decks**: `python build/fetch_decks.py --max-decks 50`
- **One Legend** (repeat the flag for several): `python build/fetch_decks.py --legend ahri-nine-tailed-fox --max-decks 20`
- **Status summary**: `python build/fetch_decks.py --status`
- **Retry empty or failed pages**: `python build/fetch_decks.py --max-decks 20 --retry-empty --retry-errors`
- **Re-parse saved pages without any requests**: `python build/fetch_decks.py --reparse`
- **Ignore cached Legend listings**: `python build/fetch_decks.py --rediscover`
- **Slow down**: `python build/fetch_decks.py --delay 5`
- **Load cards straight from HuggingFace instead of the local file**: `python build/fetch_decks.py --from-hf`

### Legality engine

- **Check a deck programmatically**: import from `rules.check_deck` and use `DeckBuilder.validate()`
- **Banned cards config**: edit `rules/banned_cards.json` to add banned card names