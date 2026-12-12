# AGENTS.md — `maxqstudio/maxqstudio.github.io` (Pretio Public Content & Daily Crawler)

This repository serves Pretio's public promo feeds on GitHub Pages (`https://maxqstudio.dev/pretio/...`).

## How Pretio Updates Work (Read First)

Do **NOT** manually browse dozens of retailer websites one-by-one every day to hand-edit JSON files or dump large audit folders.

Pretio uses a **two-track operating model**:

1. **Daily Product Highlights — Automated & Deterministic (NO LLM needed):**
   - Handled by [`tooling/pretio_crawler/`](tooling/pretio_crawler/) via GitHub Actions [`.github/workflows/pretio-daily-highlights.yml`](.github/workflows/pretio-daily-highlights.yml) twice daily (`09:17` and `21:17 WITA`) + manual `workflow_dispatch`.
   - Pure Python 3.12 stdlib, per-adapter fault isolation, builds both:
     - **v1 (`pretio/promos/highlights/<CC>.json` + `index.json`)**: countrywide offers only (legacy compatibility for Pretio `<= 1.5.1`).
     - **v2 (`pretio/promos/highlights/v2/<CC>.json` + `index.json`)**: location-aware offers (`country`, `province`, `city` validated against `pretio/location/v2/<CC>.json`) for Pretio `>= 1.5.2`.
2. **Catalog Health Check — Automated Weekly:**
   - Handled by [`tooling/pretio_crawler/catalog_health.py`](tooling/pretio_crawler/catalog_health.py) via [`.github/workflows/pretio-catalog-health.yml`](.github/workflows/pretio-catalog-health.yml) every Monday `10:00 WITA` + manual `workflow_dispatch`.

3. **Crawl Watcher — Automated Hourly:**
   - [`tooling/pretio_crawler/watcher.py`](tooling/pretio_crawler/watcher.py) via [`.github/workflows/pretio-crawl-watcher.yml`](.github/workflows/pretio-crawl-watcher.yml) at `:11`, `:31` and `:51` every hour (GitHub drops many scheduled runs, so it asks often), right after the crawl or a CI check on a routine branch finishes (`workflow_run`), and by manual `workflow_dispatch` (with an observe-only switch).
   - Starts the crawl if none started in 13 h, opens the daily PR when the crawl could not, opens a prune PR (`automation/pretio-prune-expired`) when `main` holds expired items, starts the three CI workflows on routine PRs (PRs opened by `GITHUB_TOKEN` get no CI on their own), squash-merges routine PRs once every gate is green, and asks Pages to rebuild.
   - Routine = same-repo branch `automation/pretio-daily-highlights`, `automation/pretio-prune-expired`, `fix/pretio-adapter-*` or `fix/pretio-catalog-links-*`, touching only that branch type's allowed files (see `file_allowed` in `watcher.py`). Agents repairing adapters or catalog links should use those branch names so the watcher can merge their PRs.
   - Everything else, failed CI, conflicts on fix branches, and drops of more than half a country's live items are left open and listed under "Waiting on owner" in the run summary.

## What LLM Agents ARE Responsible For

Use an LLM agent **only** for bounded, high-leverage engineering tasks:

1. **Discover & Register New Official Catalogs + Build a New Adapter (1 country / 1–3 retailers per PR):**
   - Verify official retailer promo URLs (live `200 OK`, HTTPS, official host — never third-party aggregator blogs).
   - Register new hosts in `pretio/promos/catalog_app.json` (`allowed_hosts` + active `items` entry with canonical `locations`).
   - If the retailer exposes a public JSON API, GraphQL endpoint, or clean server-rendered HTML with genuine `normal_price` + `promo_price`, add a small adapter module in `tooling/pretio_crawler/adapters/<cc>_<retailer>.py`, register it in `tooling/pretio_crawler/adapters/__init__.py`, and add offline unit tests in `tooling/pretio_crawler/test_crawler.py`.
2. **Repair a Broken Adapter:**
   - When `pretio-daily-highlights.yml` reports `status: error` or `empty` for an adapter, inspect the live endpoint/HTML, update only that adapter + its unit test, and verify with `python -m tooling.pretio_crawler.runner --countries <CC> --dry-run`.
3. **Fix Broken or Expired Catalog Links:**
   - When `pretio-catalog-health.yml` reports `404` or `expired` entries in `pretio/promos/catalog_app.json`, verify the official replacement URL on the retailer's site (if rotating URL, include `valid_until` per `validate.py --baseline-catalog`), or remove genuinely discontinued catalogs.

## Non-Negotiable Rules & Merge Policy

- **Never push directly to `main`.** Always use a feature branch and open a concise PR first.
- **When the agent MAY auto-merge to `main` (`gh pr merge --squash --delete-branch`):**
  For routine Pretio public-content tasks (daily highlights sync, adding verified official catalogs/adapters, repairing a broken adapter, fixing 404/expired catalog links, or updating crawler docs), the agent **should squash-merge automatically** once ALL gates are verified:
  1. All local unit tests (`tooling/pretio_crawler` + `tooling/pretio_public_content`) PASS.
  2. Strict validators (`validate.py --strict-expiry`, `--validate-v2-only`, and `--baseline-catalog` when `catalog_app.json` changes) PASS.
  3. All GitHub Actions PR checks (`schema-and-contract`, `security-regression`, `browser-smoke`) finish **GREEN** (`pass`).
  4. No unexpected mass deletion (>50% non-expired drop in a country) and no unintended edits outside Pretio crawler/promo paths.
- **Hold for Owner approval** only if any check fails, a breaking schema/URL contract change is proposed, or non-Pretio site files are touched.
- **No synthetic/invented prices or UVP/MSRP comparisons.** Only publish genuine retailer own-price discounts (`promo_price < normal_price`, individual product HTTPS image, official host matching `official_match(source_host, catalog_host)`).
- **Never leak regional offers into v1.** Only `type: "country"` offers may enter `pretio/promos/highlights/<CC>.json`. Regional (`province`/`city`) offers go **only** into `pretio/promos/highlights/v2/<CC>.json` using exact codes/names from `pretio/location/v2/<CC>.json`.
- **Keep PRs small and clean.** Do **not** generate multi-file discovery/audit dumps (`discovery-batch-*.json`) inside `pretio/promos/highlights/audit/`.
- **LF line endings (`\n`) for all JSON feeds** so SHA-256 digests match identically across Windows and Linux.
- **No nationwide-only deletion.** Regional promos are valid and welcome in v2.
- **Do not block other countries/retailers** when one source fails or returns 403/404.

## Mandatory Verification Before Opening Any PR

Run all four checks from the repo root:

```bash
python -m unittest discover -s tooling/pretio_crawler -t . -p 'test_*.py' -v
python -m unittest discover -s tooling/pretio_public_content -p 'test_*.py' -v
python tooling/pretio_public_content/validate.py --strict-expiry
python -m tooling.pretio_crawler.runner --validate-v2-only
```

If `pretio/promos/catalog_app.json` was modified, also check URL rotation rules:

```bash
git show origin/main:pretio/promos/catalog_app.json > /tmp/pretio-catalog-baseline.json
python tooling/pretio_public_content/validate.py --baseline-catalog /tmp/pretio-catalog-baseline.json
```

For full technical details and ready-to-use operator prompts, see [`tooling/pretio_crawler/PLAYBOOK.md`](tooling/pretio_crawler/PLAYBOOK.md).
