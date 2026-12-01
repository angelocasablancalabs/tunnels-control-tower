# Tunnels Control Tower

A logistics control-tower dashboard for heavy-goods transport across the **Western Alps transalpine corridors** — the Fréjus axis (A43 / T4 / A32) and the Mont Blanc axis (A40 / TMB / A5 / RN205).

It answers one operational question for a refrigerated 5-axle semi-trailer: **when is each tunnel corridor closed over the next 10 days, and when is the next blocking window?** Traffic status is researched from official motorway and tunnel operators, normalised into a day-by-day JSON contract, and rendered as a 10-day rolling board with a 24-hour closure timeline per corridor.

> **Status (2026-12-01):** the dashboard runs on the **backend v2** (`pipeline/`, structured events extracted from official sources only, dispatch rules in code), which replaced the v1 pipeline (`fetch_traffic.py`) at the cut-over. Each corridor shows two timeline rails, one per travel direction. See [`PROGRESS.md`](./PROGRESS.md) §0 for where the work stands and what comes next.

## Key Features

- **10-day rolling board** — one row per day across both corridors (today in Europe/Rome + 9 days), with the current day highlighted.
- **24-hour Timeline Ribbon** — each day renders a proportional midnight-to-midnight strip (green = open, red = closed), so overnight closures are visible at a glance and carry over into the following morning.
- **Night-closure inference** — parses `21:00-06:00`-style windows (and `notturn` / `nuit` keywords) out of operator free text to reconstruct the early-morning closure span.
- **Micro-stop marking** — technical 45-minute construction windows (e.g. Fréjus Tube 1 works) highlighted separately from full closures.
- **Per-axis filtering** — All / Fréjus only / Mont Blanc only.
- **Full-text search** — across titles, details, micro-stops, dates and weekday names.
- **Responsive layout** — continuous table on desktop, stacked cards on mobile.
- **Status taxonomy** — `REGOLARE` · `RESTRIZIONE` · `BLOCCO_TOTALE` rendered as colour-coded badges.
- **Official source links** — SFTRF, SITAF, APRR, TMB-GEIE, ATMB, RAV S.p.A., SAV S.p.A., CCISS, Bison Futé.

## Tech Stack

| Layer | Technology | Version (installed) |
| --- | --- | --- |
| UI runtime | [React](https://react.dev) | 19.3.1 |
| UI runtime | [React DOM](https://react.dev) | 19.3.1 |
| Build tool / dev server | [Vite](https://vite.dev) | 8.3.4 |
| React integration | [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react) (Oxc) | 6.1.2 |
| Styling | [Tailwind CSS](https://tailwindcss.com) | 4.3.3 |
| Styling | [@tailwindcss/vite](https://tailwindcss.com/docs/installation/using-vite) | 4.3.3 |
| Icons | [lucide-react](https://lucide.dev) | 1.58.0 |
| Linting | [ESLint](https://eslint.org) (flat config) | 10.13.0 |
| Linting | [eslint-plugin-react-hooks](https://www.npmjs.com/package/eslint-plugin-react-hooks) | 7.1.1 |
| Linting | [eslint-plugin-react-refresh](https://www.npmjs.com/package/eslint-plugin-react-refresh) | 0.5.7 |
| Data pipeline | [Python](https://www.python.org) | 3.14.7 (local, verified 2026-11-29); CI: 3.12 for v1, 3.14 for v2 |
| Data pipeline | [google-genai](https://googleapis.github.io/python-genai/) (Gemini API) | 2.31.0 (3.6.1 exists on PyPI: major upgrade not yet evaluated) |
| Data pipeline | [python-dotenv](https://pypi.org/project/python-dotenv/) | 1.2.4 |
| Data pipeline v2 | [Pydantic](https://docs.pydantic.dev) | 2.14.4 |
| Tests (pipeline v2) | [pytest](https://docs.pytest.org) | 9.2.0 |

There is **no server, no database and no authentication**. The application is a fully static client-side bundle; the "backend" is an offline Python data pipeline run by GitHub Actions that commits JSON snapshots to the repository.

> **On these version numbers:** they are the versions **actually resolved in `package-lock.json` / installed**, verified live on **2026-10-16**. They are *not* read from the `^` ranges in `package.json`, which lag behind the resolved pins (see **TD-16** in [`PROGRESS.md`](./PROGRESS.md)).
> **Live currency check (2026-10-16):** every npm dependency above is at the latest published version — `npm outdated` reports **no** rows (ESLint was bumped `10.12.0` → `10.13.0` under **TD-18**/R-7). Both Python packages are at PyPI-latest and now install into the isolated `.venv` (**TD-20**).

## Architecture

```
PRODUCTION (v2, since 2026-12-01)  ->  .github/workflows/deploy.yml
python -m pipeline   (pipeline/)
  1 ingest   8 whitelisted official sources (HTML, PDF, image)
  2 extract  Gemini 3.8 Flash, Interactions API, JSON schema:
             facts only + source URL + verbatim quote
  3 validate Pydantic, event by event (models.py)
  4 derive   dispatch rule in code -> 10 days, per-direction segments (derive.py)
  5 publish  atomic write + per-run history
  ▼
public/traffic_data.json (schema 3) + data/history/
  │ fetch('./traffic_data.json')
  ▼
src/App.jsx  (dashboard: filters, two timeline rails per corridor (IT→FR, FR→IT),
              desktop table + mobile cards)
```

- **v1** (`fetch_traffic.py`, Gemini + Google Search writing free text) produced the data until the
  cut-over of 2026-12-01. It no longer runs; its files are kept until a separate removal commit.
- **v2** keeps the v1 text fields (`status`, `title`, `details`, `micro_stops`) for the text boxes and adds
  structured data (`events`, `event_ids`, per-day `segments` in minutes **per travel direction**). The UI
  draws the timeline rails from `segments` only: no time window is inferred from prose any more.
- **Timeline rails:** one rail per direction (left IT→FR, right FR→IT), fixed layout. Red = no transit for
  40-44 t trucks; ochre = restriction, the truck gets through; hatched ochre = detour not stated by the
  source (to verify); yellow = technical stop of 45 minutes or more (shorter stops: text only). Interchange
  closures and roadworks (lane reductions, carriageway crossovers) stay in the text only. The direction
  labels sit once in the sticky table header (desktop) or in the sticky page header (mobile), so a night
  closure reads as one continuous red band across two days. The rail covers the whole corridor (tunnel + A32/A43, A40/A5).
- **Dispatch rule (v2, single place: `classify_impact` in `pipeline/models.py`):** `BLOCCO_TOTALE` only for a
  closure whose detour is explicitly forbidden to 40-44 t trucks or does not exist (tunnel closures).
  Detours not qualified for trucks (`NON_INDICATA`), interchange-only closures (`CHIUSURA_SVINCOLO`),
  micro-stops, alternating one-way traffic and roadworks are `RESTRIZIONE`. A night closure counts for the
  status of the day it **starts**; its early-morning tail only colours the next day's timeline. Events
  longer than 24 h count for every day they touch.

Operator emblems live in `public/logos/` (`sftrf.png`, `tmb.png`). `src/App.jsx` references
them with relative `./logos/...` URLs, so Vite copies them verbatim into `dist/logos/` and
the same path works in dev and on GitHub Pages.

### Data contract (`public/traffic_data.json`, v1)

`quick_status` is still written by both pipelines but is no longer rendered by the UI.

```jsonc
{
  "last_updated": "YYYY-MM-DD HH:mm",
  "quick_status": {
    "frejus_next_block": "string",
    "monte_bianco_next_block": "string"
  },
  "days": [
    {
      "date": "YYYY-MM-DD",
      "day_name": "Venerdì",
      "is_today": true,
      "frejus":       { "status": "REGOLARE|RESTRIZIONE|BLOCCO_TOTALE",
                        "title": "string", "details": "string", "micro_stops": "string" },
      "monte_bianco": { "status": "REGOLARE|RESTRIZIONE|BLOCCO_TOTALE",
                        "title": "string", "details": "string", "micro_stops": "string" }
    }
  ]
}
```

Since the cut-over `public/traffic_data.json` is written by pipeline v2 and is a **superset** of the v1
contract above (`schema_version: 3`): it adds
`generated_at`, `window_start`, `window_days`, a top-level `events` list (corridor, location, direction,
kind, `start`/`end` in Europe/Rome, truck-detour status, detour road, delay, source URL + quote, computed
`impact` and `id`) and, per day and corridor, `event_ids` and `segments` (`start_min`/`end_min` from
midnight, `direction` `IT_FR` | `FR_IT`, type `closed` | `restricted` | `unverified` | `micro`). The
authoritative definition is `pipeline/models.py`.

## Prerequisites

- **Node.js** `^20.19.0 || ^22.13.0 || >=24` — verified on **v24.19.0** (Windows, CI) and **v26.8.1** (macOS, 2026-11-29) — and **npm** ≥ 10 (verified on **11.17.0**).
  — This is a **hard floor, not a preference.** Vite 8 and `@vitejs/plugin-react` require `^20.19.0 || >=22.12.0`, and ESLint 10 requires `^20.19.0 || ^22.13.0 || >=24`. **Node 20.0–20.18 will not work** → use Node 20.19+, 22.13+ or 24+.
  — **Lifecycle:** Node 24 is supported until **2028-04-30** (maintenance since Node 26 became LTS on **2026-10-28**). No EOL exposure today. *(Verified 2026-10-16 against the official [Node release schedule](https://github.com/nodejs/Release).)*
- **Python** ≥ 3.11 for pipeline v2 (`enum.StrEnum`); verified on **3.14.7**. Only needed to refresh or test the traffic data.

## Quickstart

```bash
# 0. Confirm you are on a supported Node runtime (see Prerequisites).
#    Node 20.0-20.18 will fail inside Vite. `nvm use` reads .nvmrc (24);
#    `engine-strict` in .npmrc makes npm reject an unsupported runtime.
#    Expected range: ^20.19.0 || ^22.13.0 || >=24
node --version

# 1. Install frontend dependencies (use `npm ci` on a clean checkout)
npm install

# 2. Start the dev server
npm run dev
```

The dashboard reads the committed `public/traffic_data.json`, so no API key is required to run the UI.

### Python environment and secrets (needed only for the data pipeline)

The `.venv` is per machine and is **not** in git: create it on every computer.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux
python -m pip install -r requirements-dev.txt   # runtime deps + pytest
```

`GEMINI_API_KEY` lives **outside the repository**, in a per-machine file (same convention as the
fleet-bridge project). It is not synced between computers: create it on each one that runs the pipeline.

| OS | Path |
| --- | --- |
| macOS / Linux | `~/.config/tunnels-control-tower/secrets.env` |
| Windows | `%USERPROFILE%\.config\tunnels-control-tower\secrets.env` |

Start from the tracked template [`.env.example`](./.env.example) (empty keys only). `python -m pipeline`
reads, in order of precedence: native environment variables (the CI secret) > that `secrets.env` > a
local `.env`; empty values never mask a value defined later. The legacy v1 scripts (`fetch_traffic.py`,
`fetch_traffic_whitelist.py`) only read a local `.env`.

> ⚠️ **Never commit `.env` or `secrets.env`.** `.env` and `.env.*` are git-ignored; the key must be rotated if it is ever exposed.

### Pipeline v2 (`python -m pipeline`)

```bash
python -m pytest                          # 86 offline tests (network and Gemini are mocked)
python -m pipeline --dry-run              # ingest the 8 sources only: no API call, no file written
python -m pipeline                        # full run (~3-4 min): writes public/traffic_data.json
                                          #   and data/history/YYYY-MM-DD/HHMM.json
python -m pipeline --min-interval 100     # skip if the snapshot is younger than 100 minutes (CI gate)
python -m pipeline --from-raw FILE        # rebuild the snapshot from a saved model response, no API call
```

Exit code `0` = published; `1` = not published (a corridor with no reachable source, extraction failure,
or more rejected than valid events: the previous snapshot is left untouched).

Sources (`pipeline/sources.py`): SFTRF tunnel and A43 pages, SITAF T4 and A32 monthly PDFs, TMB-GEIE
planning PDFs, ATMB A40/RN205 calendar, SAV A5 page, and RAV's worksite plan, which is published as an
**image** inside the latest "Pianificazione dei cantieri" news post. No web search is used.

### Legacy v1 scripts (production until the v2 cut-over)

`fetch_traffic.py` no longer runs in CI since the cut-over of 2026-12-01. It and the local A/B tools from
October (`fetch_traffic_whitelist.py`, `compare_runs.py`, `auto_runner.py`) are superseded by pipeline v2;
they will be removed in a separate commit and are documented below only for reference.

`fetch_traffic_whitelist.py` is a parallel, experimental pipeline that produces the **same JSON
contract** without Google Search grounding. It downloads the official sources in a fixed whitelist
(SFTRF T4 + A43, SITAF T4 + A32 monthly PDFs, TMB-GEIE planning PDFs, ATMB, SAV A5), sends the cleaned
text plus the PDF bytes as one multimodal request to `gemini-3.8-flash` with **no tools enabled**, and
writes `public/traffic_data_whitelist.json` (plus a root copy). It never touches the production files.

```bash
# 1. Ingest only — no API call, no files written (useful to check the sources are reachable)
python fetch_traffic_whitelist.py --dry-run

# 2. Full run — requires GEMINI_API_KEY. Uses the Interactions API (client.interactions.create).
python fetch_traffic_whitelist.py

# 3. Compare the two snapshots, day by day, on both axes
python compare_runs.py            # full report
python compare_runs.py --summary  # summary only

# 4. Keep the loop running unattended: fetch + compare, every 3 hours by default
python auto_runner.py             # Ctrl+C to stop cleanly
python auto_runner.py --hours 6   # longer interval
python auto_runner.py --minutes 5 # quick iteration
python auto_runner.py --once      # single cycle, then exit
```

`auto_runner.py` runs both steps with `sys.executable` from the repository root (they read
`public/...` and `.env` relative to the cwd), prints their output live with a timestamp before and
after each one, and appends a concise summary — including the comparator's `RIEPILOGO` block — to
`logs/shadow_test.log`, which is git-ignored. Launch it with the `.venv` interpreter so the pipeline
dependencies resolve. A failed fetch does **not** abort the loop: the comparison still runs against the
last available snapshot B and the anomaly is recorded in the log. `--once` exits `1` if either step
fails, which makes it usable as a CI smoke check.

To look at the whitelist snapshot in the dev server, create a git-ignored `.env.local` in the repo root:

```bash
VITE_DATA_FILE=traffic_data_whitelist.json
```

`src/App.jsx` reads `import.meta.env.VITE_DATA_FILE` and falls back to `traffic_data.json`, so:

- `npm run dev` with that file → the dashboard renders the whitelist snapshot (A/B evaluation);
- a production build **without** it (i.e. every CI/GitHub Pages run, since `.env.local` is git-ignored)
  → the emitted bundle is byte-identical to the pre-existing one and still loads `traffic_data.json`.

Delete the variable (or the file) to return local development to the production data source. The UI
itself is unchanged: there is no in-app toggle, by design.


## Available Scripts

| Command | Description |
| --- | --- |
| `npm run dev` | Start the Vite dev server with HMR |
| `npm run build` | Production build into `dist/` |
| `npm run preview` | Serve the production build locally |
| `npm run lint` | Run ESLint across the repository |
| `python -m pytest` | Run the pipeline v2 test suite (86 tests) |
| `python -m pipeline` | Pipeline v2 (production): regenerate `public/traffic_data.json` + history (see flags above) |
| `python fetch_traffic.py` | *Retired v1* (not run since 2026-12-01; removal pending) |
| `python fetch_traffic_whitelist.py` | *Legacy A/B:* regenerate `public/traffic_data_whitelist.json` |
| `python compare_runs.py` | *Legacy A/B:* diff between the grounding and whitelist snapshots |
| `python auto_runner.py` | *Legacy A/B:* loop fetch + compare locally, log to `logs/shadow_test.log` |

> Tests cover the Python pipeline v2 only. The frontend has **no test runner and no type-checker** (debt tracked in [`PROGRESS.md`](./PROGRESS.md)).

## Deployment

`vite.config.js` sets `base: './'` so the build emits relative asset URLs, which makes `dist/` deployable to a static host at any sub-path (e.g. GitHub Pages).

Deployment is automated by [`.github/workflows/deploy.yml`](./.github/workflows/deploy.yml) (production, v1). One job, started by an external scheduler, by fallback GitHub crons, by `workflow_dispatch`, or by a push (frontend only):

1. a freshness gate (`check_freshness.py`) skips **scheduled** runs if the data is younger than 100 minutes; `workflow_dispatch` and push always proceed;
2. except on push: installs `requirements.txt`, regenerates `public/traffic_data.json` with `GEMINI_API_KEY` from repository secrets (`TZ=Europe/Rome`) and commits it as `github-actions[bot]` (`[skip ci]`);
3. runs `npm ci`, `npm run lint` and `npm run build`;
4. publishes `dist/` through the official Pages actions (`configure-pages`, `upload-pages-artifact`, `deploy-pages`).

### Scheduling: why there is an external scheduler

GitHub cron is best-effort. Since 2026-10-21 the `15 8` UTC cron has been firing between 13:00 and 18:00
UTC and the `15 15` UTC cron between 16:00 and 24:00 UTC, every day, so data reached the dashboard 5-10 hours late.

Since **2026-11-29** a **cron-job.org** job (owner's account, job id `8972878`, title
"tunnels-control-tower dispatch v1 (10:15 / 17:15)") calls GitHub's API at **10:15 and 17:15 Europe/Rome**
(`15 10,17 * * *`, job time zone Europe/Rome, so no DST drift):

```
POST https://api.github.com/repos/angelocasablancalabs/tunnels-control-tower/actions/workflows/deploy.yml/dispatches
Accept: application/vnd.github+json · X-GitHub-Api-Version: 2022-11-28 · Content-Type: application/json
Authorization: Bearer <fine-grained token: this repo only, Actions read/write, with an expiry date>
body: {"ref":"main"}
```

- The token is stored **only** in that cron-job.org job, never in the repository. When it expires, the
  dispatch fails with 401: create a new token with the same scope and paste it into the job's
  `Authorization` header.
- Since the cut-over `deploy.yml` keeps two GitHub crons (08:15 and 15:15 UTC) as a fallback. They often
  fire hours late; `python -m pipeline --min-interval 100` skips the Gemini call when the data is younger
  than 100 minutes, otherwise a late cron costs one extra refresh.
- First automatic run: 2026-11-30 10:15. The cron-job.org "test run" button was disabled in the
  embedded browser, so the first real dispatch is the one to verify (see `PROGRESS.md` §0).

### Data refresh in CI (pipeline v2)

On `schedule` and `workflow_dispatch`, [`deploy.yml`](./.github/workflows/deploy.yml) runs `pytest`, then
`python -m pipeline` (scheduled runs with `--min-interval 100`), commits `public/traffic_data.json` and
`data/history/` with `[skip ci]`, then builds and deploys Pages with the data just written. If the tests or
the pipeline fail, the run stops and the site keeps the last good data; the history record of a rejected
run is still committed. A plain `git push` only rebuilds the site (no Gemini call). The former shadow
workflow (`shadow-v2.yml`) was removed at the cut-over; `data/compare/` is kept as an archive.

### One-off setup (GitHub UI)

- **Settings → Pages → Build and deployment → Source: GitHub Actions.** `configure-pages` fails if Pages is still on "Deploy from a branch".
- **Settings → Secrets and variables → Actions → New repository secret:** `GEMINI_API_KEY`.
- The repository should be **public** to stay within the free Actions-minutes and Pages tiers.
- Leave the `github-pages` environment without required reviewers, or scheduled runs will queue instead of deploying.
- The workflow must be on the **default branch** (`main`) before the schedule fires or the *Run workflow* button appears.

> **DST caveat (fallback GitHub crons only):** they are fixed UTC. Italy is UTC+1 in winter (CET) and UTC+2 in summer (CEST), so they shift by one hour in local time from late March to late October. The cron-job.org job is not affected.

## Project Governance

- [`AGENTS.md`](./AGENTS.md) — operational contract for AI coding agents working in this repository.
- [`PROGRESS.md`](./PROGRESS.md) — baseline health audit, technical-debt inventory, and roadmap.

## Data Sources

All traffic information is derived from official operator publications. This project is an independent aggregator and is not affiliated with any operator.

| Operator | Corridor | Source |
| --- | --- | --- |
| SFTRF | Fréjus / A43 | <https://www.sftrf.fr> |
| SITAF | T4 / A32 | <https://www.sitaf.it> |
| APRR | A43 (France) | <https://www.aprr.fr> |
| TMB-GEIE | Mont Blanc | <https://www.tunnelmb.net/it-IT/interruzioni-e-previsioni> |
| ATMB | A40 / RN205 | <https://www.atmb.com> |
| RAV S.p.A. | A5 (Aosta - Mont Blanc) | <https://www.ravspa.it> |
| SAV S.p.A. | A5 (Quincinetto - Aosta) | <https://www.sav-a5.it> |
| CCISS | Italy (national emergency) | <https://www.cciss.it> |
| Bison Futé | France (national emergency) | <https://www.bison-fute.gouv.fr> |

Pipeline v2 reads only the official-operator pages listed in `pipeline/sources.py` (SFTRF, SITAF,
TMB-GEIE, ATMB, SAV, RAV); APRR, CCISS and Bison Futé are not v2 sources. The v1 pipeline may cite any
of the above through Google Search grounding.

## License

No license file is currently present. Until one is added, this repository is **all rights reserved** by default.
