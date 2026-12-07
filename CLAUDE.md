# MineModelingPro — session handoff & operations guide

You are taking over management of **MineModelingPro (MMP)**. This file is the
context for that. (Project Closeology is managed in a *separate* chat — see
"Relationship to Closeology" below. Don't manage Closeology from here.)

## What MMP is

MMP turns drill-hole data into **interactive 3D deposit models** and extracts
**NI 43-101 economics** (NPV/IRR/payback/capex/AISC/LOM/resource tables) from
SEDAR technical reports. Output is a public gallery of orbitable grade models
plus per-deposit viewers.

- **Repo:** github.com/jaydeepdive/minemodelingpro (public)
- **Local (this Mac):** `~/minemodelingpro` — connect this folder to the session
- **Live site:** https://jaydeepdive.github.io/minemodelingpro/ (GitHub Pages, source = GitHub Actions)
- **Push auth:** the git remote embeds a fine-grained token (Contents R/W on this repo). `git push` just works. To hit the GitHub API, extract it: `TOK=$(git remote get-url origin | sed -E 's#https://([^@]*)@.*#\1#'); TOK="${TOK#*:}"`.

## Data streams (three inputs, one shard store)

1. **Government drill-hole backbone + geochemistry** — provincial collars/assays
   (`mmp-backbone`, `mmp-geochem` workflows) → size-capped parquet shards under
   `data/keep/mmp/` (committed).
2. **NI 43-101 technical reports** — two sources, one extractor.
   - **The MineTerminalPro partner catalogue** (`mtp_reports.py`): 4,687 reports
     from 920 companies filed since 2010. `/tech-reports` lists them,
     `/tech-reports/{id}/text` serves the whole report as layout-preserved text
     (`pdftotext -layout`), which every MMP extractor reads — so a report is read
     without downloading its PDF. The key lives ONLY in `MTP_API_KEY`; this repo
     is public and a leaked key is revoked, not recovered. Commands: `survey`,
     `refresh` (rebuild the catalogue), `fetch` (download text into
     `data/cache/mtp_text/`, gitignored, ~535 MB), `ingest` (fetch + extract),
     `reextract` (re-read everything cached — free, no API calls), `since <stamp>`.
     Downloading and extracting are deliberately separate: the extractor changes
     far more often than a filed report does, so improving it costs a local pass
     rather than four thousand requests against a 20,000/day limit.
   - **ceo.ca's public feed** (`ceo_sedar`), hourly, for new filings as they appear.
3. **Drill-result news** — recent full-assay releases from Closeology's drill
   bank, synced in at build time (see below), rendered as live, densifying models.

`minemodelingpro.export` merges gov + reports + news into the shard store;
`model3d.build_all('site')` renders the gallery + viewers + `models_index.json`.

## Repo layout

- `src/minemodelingpro/` — the package:
  - **Modelling (rebuilt 2026-09-19):**
    - `projects.py` — the **project registry**: ONE dataset per project. Clusters news holes, merges clusters of the same company/project, attaches each 43-101 report by shared hole IDs / location / name, unifies holes across sources by normalised hole ID (`holeid.py`), and lists every contributing source. Also **re-geolocates mis-zoned news releases** by matching published collar elevations to the DEM (`_repair_zones`). Manual name/company fixes: `data/keep/mmp_project_overrides.json` (`{slug: {name, company}}`).
    - `model3d.py` — per-project model: desurvey, grade SEGMENTS (overlapping "including" intervals split, remainder grade back-calculated), composites (gaps between intercepts = 0 grade), IDW² block model on the **report's parent block size** (else the median 43-101 block for that commodity), grade-tonnage + **contained metal** curve, terrain, gallery, `models_index.json`.
    - `model3d_viewer.html` — viewer template (three.js r128): screen-space-width drill intervals coloured by discrete grade bins, collapsible panels (bottom sheets on mobile), touch controls, double-click/double-tap pivot, zoom-to-cursor, go-to-hole, plan/section views, terrain with hillshade + contours + opacity, grade/tonnes/metal panel with the published-resource cross-check.
    - `gallery.html` — gallery template: search, commodity/region/source filters, sort (project A–Z default).
    - `terrain.py` — AWS Terrain Tiles DEM (cached in `data/cache/dem`, gitignored) + `region_of()` (province/state/country from `data/geo/admin_regions.json`, simplified Natural Earth).
    - `drill_tables.py` — **full drill-data extraction from 43-101s**, from PDF word positions (PyMuPDF) or from layout text (`extract_report_text`, `TextDoc`): collar tables, intercept/assay tables (multi-page, continuation pages, "incl."/"and" rows, ft→m, ppm/oz/t→std units), CRS/UTM zone (text, EPSG codes, then collar-elevation↔DEM matching), resource statement, parent block size, density, stated deposit extent, project name from the cover. One JSON per report in `data/keep/mmp_reports/` (committed). `python -m minemodelingpro.drill_tables all` processes every archived PDF; `mtp_reports reextract` re-reads the cached catalogue text. **Resource tables are read by their own column headers** (`_res_by_header`) and only fall back to arithmetic triples where no header speaks — `tonnes × grade = contained` is scale-invariant, so a header reading "Tonnage (000)" is the only thing that distinguishes 26 Mt from 50,000 t. Three tables on a page are three statements (`tbl`), the deposit's own metal is preferred over its equivalents (`primary`), and a resource has a floor in tonnes (`_RES_MIN_T`) and in grade (`res_grade_ok`) so a contact-ratio table is not read as ore.
    - `domain.py` — **the wireframe**: a surface triangulated through the mineralised intercepts in the body's own plane (principal axes), inflated to the thickness those intercepts show; a filled 3-D Delaunay for bodies with no plane to them. The alpha criterion drops any patch wider than the drill pattern, so the body ends where the drilling ends. On by default (`domain` setting); it moved every filed-statement project towards its filed tonnage and none away (Aurmac 0.83→1.01, Empire 0.89→1.07, Murray Brook 0.70→0.74).
    - `extent.py` — the body's dimensions as the report states them in prose ("traced over 1,200 m of strike, to 450 m depth, true widths of 2 to 15 m"). The qualified person's wireframe stated in words, and the only check on whether a model reaches its deposit that needs no filed tonnage. `model3d._coverage` turns it into the share of the described body each model covers; reported, never applied.
    - `model3d_legacy.py` was removed — the old per-source/per-cluster builder (git history if needed).
  - `export.py` — merge all sources → shards; `shards.py` — the sharded parquet store; `store.py` — working sqlite.
  - `gov_drillholes.py`, `gov_samples.py` — government backbone/geochem ingest.
  - `pdf_reports.py`, `sedar.py`, `sedar_collect.py`, `ceo_sedar.py`, `report_archive.py` — SEDAR 43-101 pipeline (economics/methodology/metallurgy text extraction + archive).
  - `closeology_sync.py` — mirrors ALL Closeology-collected data in at build time (see below).
  - `drill_sync.py` — **dormant.** Early direct-API adapter for MiningNewsTerminal. Keep as a stub.
- `src/site_theme.py` — standalone MMP nav/footer for the gallery.
- `data/keep/mmp/` — committed parquet shard store. `data/keep/mmp_reports/` — per-report drill extraction JSON (what the models use). `data/keep/mmp_*` json — report queue/index/ledgers.
- `scripts/` — `sedar_batch.sh` (run by launchd), `reextract_econ.py`, the launchd plist.

**Not committed (runtime, gitignored):** `data/keep/mmp.sqlite`, `data/keep/drillbank.sqlite` (synced from Closeology), `data/keep/sedar_pdfs/`, `data/closeology/`, `data/cache/` (DEM tiles).

## Build & deploy (GitHub Actions)

- **`mmp-daily-build`** (build.yml, daily 05:40 UTC): `closeology_sync` → `shards rebuild` → `export` → `model3d.build_all('site')` → commit `site/` + shards → deploy Pages. This is the one that publishes the site.
- **`mmp-43101-reports`** (mmp-reports.yml, daily 06:00 UTC): SEDAR report text extraction into shards, then **`drill_tables all`** — full drill-data extraction for any archived report not yet at the current extractor version (`EXTRACTOR` in drill_tables.py; bump it to force a re-extract, or dispatch with `refresh=true`).
- **`mmp-drillhole-backbone`** (mmp-backbone.yml, Mondays 08:00 UTC): rebuild the gov collar backbone (owns `mmp.sqlite` + the committed parquet).
- **`mmp-gov-geochem`** (mmp-geochem.yml, monthly): government geochemistry.
- **`mmp-ceo-sedar`** (ceo-sedar.yml, hourly): collect the SEDAR manifest from ceo.ca's public feed. (Renamed from `closeology-ceo-sedar` 2026-09-19.)
- **`deploy-pages-fast`** (deploy.yml): fast Pages deploy on ordinary `site/**` pushes.

Trigger any of these on demand: `curl -s -X POST "https://api.github.com/repos/jaydeepdive/minemodelingpro/actions/workflows/<file>.yml/dispatches" -H "Authorization: token $TOK" -d '{"ref":"main"}'`.

## Relationship to Closeology (important)

MMP is **downstream** of Closeology. They are separate repos, sites, and chats.
- MMP does **not** run in Closeology and Closeology does **not** build MMP. Never re-add MMP code to the Closeology repo.
- `closeology_sync` pulls Closeology's public data (drill bank, metal prices, MINFILE facts, boundaries) at build time — locally from `~/closeology` if present (`CLOSEOLOGY_REPO`), else from GitHub (public repo, no token needed). It also places `drillbank.sqlite` where the modeler reads it. Because it enumerates the data directory, new Closeology datasets flow in automatically.
- Closeology's **drill radar deep-links to MMP models** via the `models_index.json` MMP publishes (release_url → model_url map). Keep that file's shape stable (`by_release` object) or those links break.
- The **MiningNewsTerminal API integration lives in Closeology's crawler**, not here — because the API has no coordinates and Closeology already geolocates. MMP just inherits the geolocated bank.

## No machine of Jordan's is in the loop (2026-10-14)

Everything runs in the cloud: GitHub Actions collects and extracts, DigitalOcean
serves, and the app deploys itself. The **SEDAR+ direct scraper is retired** —
it drove a real Chrome session on the Mac for NI 43-101 PDFs, SEDAR+ changed its
search form in July 2026, and every run after that collected nothing.
`scripts/sedar_batch.sh` is now a stub that exits quietly (so a leftover launchd
job does no harm) and `sedar_collect.py` refuses to run as a script. New technical
reports come from the **ceo.ca public feed**, collected hourly by `ceo_sedar.py` in
CI. To remove the old agent from the Mac entirely:
`launchctl unload ~/Library/LaunchAgents/com.thedeepdive.sedar.plist && rm ~/Library/LaunchAgents/com.thedeepdive.sedar.plist`

## Local how-tos (on the Mac, via device_bash)

```bash
cd ~/minemodelingpro     # or $HOME/mnt/minemodelingpro inside device_bash
pip3 install -q --user pandas pyarrow shapely pyproj pdfplumber camelot-py opencv-python-headless pymupdf pytesseract
CLOSEOLOGY_REPO=$HOME/mnt/closeology PYTHONPATH=src python3 -m minemodelingpro.closeology_sync
PYTHONPATH=src python3 -m minemodelingpro.shards rebuild
PYTHONPATH=src python3 -m minemodelingpro.export
PYTHONPATH=src python3 -c "from minemodelingpro import model3d; model3d.build_all('site')"
```

## Gotchas learned (save yourself the pain)

- **`device_bash` runs in an isolated Linux VM with a 180 s cap per call, separate PID namespace.** A full `model3d.build_all` render can exceed 180 s and background processes do NOT survive across calls — let **CI** do the heavy render, or bound local runs. Files persist between calls; shell state does not.
- **git `index.lock` / `*.lock`** get left by concurrent jobs and block commits. Clear with `find .git -name '*.lock' -delete` (needs delete permission on the folder — request it once if `rm` says "Operation not permitted").
- **Pushes race** with CI/collector commits. Pattern: `git stash -u -q; git pull --rebase origin main; git stash drop; git push` and retry.
- **A failed push that says `could not read Username for 'https://github.com'` is usually NOT an expired token.** Two separate things produce it. (1) The nightly build and report ingest push to `main` while you work, so you are behind — but git checks fast-forward against the *local* remote-tracking ref and fails before it ever authenticates, so the error can appear as anything. (2) GitHub redirects the push URL (`…​.git` → `…​.git/`) and **git drops credentials across a redirect**, so a token stored as a bare username with no password is lost mid-request. Fix (2) once, in place, without ever printing the token:
  `git remote set-url origin "$(git config --get remote.origin.url | sed -E 's#^https://([^@:]*)@#https://x-access-token:\1@#')"`
  Check which one you have before blaming the credential: `git fetch origin && git rev-list --left-right --count origin/main...HEAD`.
- **Heavy assets are NOT in git** — never try to commit `mmp.sqlite`, `sedar_pdfs/`, `drillbank.sqlite`; they're regenerated/synced.
- **MCP connections drop** mid-session; reload deferred tools via ToolSearch and continue.
- A project model needs ≥3 located holes and ≥8 intervals on them (`projects.assemble`). Report intervals only place in 3D when their holes have collars — from the same report, another report, or a news release (joined by normalised hole ID). Reports with intercept tables but no collar table (common in PEAs) still contribute their published resource to the cross-check.
- Closeology's drill bank sometimes geolocates a release in the wrong UTM zone (e.g. Goliath's Golddigger put in Manitoba). MMP repairs these at build time by DEM-matching collar elevations; the build log prints `re-geolocated release …`. Worth fixing upstream in Closeology.
- **The site menu bar has exactly one definition: `site/nav.js`.** It had drifted into three (a hand-written block in `site/index.html`, `site_theme.header()` for the gallery, `chrome()` in `site/app/app.js`), which is why the bar differed page to page. Every page now renders `MMPNav.render({base, active, user})` into `<div class="topbar" id="topbar"></div>` — `base` is the path back to the site root (`""` at root, `"../"` under `app/`), `user` is passed when the page already has the session and omitted when nav.js should ask `/api/me` itself. Add a nav link in nav.js or it will not appear everywhere. The full-screen model viewer keeps its own slim bar on purpose.
- The cloud Claude session cannot call the GitHub API (proxy); clone/pull over git works, release-asset downloads work. Push from the Mac (device_bash) if the container has no push credentials.

## Constraints

- **ceo.ca:** collect from the PUBLIC feed only — never log in (the single work account must not be risked).
- Grades are inverse-distance estimates **for visualization only** — not a resource estimate. Every model page says so; keep that disclaimer.

## Current state (as of 2026-09-19)

- Viewer + gallery rebuilt (mobile, collapsible panels, pivot, grade-coloured drill intervals, realistic terrain, contained metal vs published resource). One model per project (≈66–80 projects from 201 archived reports + the news bank, depending on the drill bank snapshot).
- `drill_tables` extracted all 201 archived reports (both the ni43101 queue archive and the SEDAR/ceo.ca archive); ~98 SEDAR PDFs had been archived but never ingested before.
- Region labels come from the model's coordinates (not the SEDAR filing province).

## MMP Studio — accounts, uploads, private models (added 2026-10-13, moved to DigitalOcean 2026-10-14)

Studio lets an invited client upload their own drill data and model it privately,
beside the public gallery. It is **invite-only** (MMP runs on a client basis) and
runs entirely on DigitalOcean — no third-party auth, no keys in the browser.

- **Hosting:** one App Platform app (`minemodelingpro`, region Toronto) in its own DO
  project, built from this public repo over https (no GitHub authorisation on DO).
  `web` = FastAPI serving the site + API; `modeler` = the worker; an attached
  Postgres; Spaces bucket `mmp-studio` (tor1). Domains: **minemodelingpro.com**
  (primary), www, **minemodelingpro.ca** (alias). See `studio/DEPLOY-DO.md` for the
  spec, the environment variables and the operational commands; `.do/app.yaml` is the
  reference copy of the spec.
- `studio/server.py` — the API and the static site. Session cookie (scrypt passwords,
  HMAC-signed cookie); every query scoped to the signed-in account; admins issue
  invites at `/app/admin.html`.
- `studio/worker.py` — jobs: `import` (parse files → dataset JSON → build), `build`,
  `publish`, `delete`. Claims jobs with `FOR UPDATE SKIP LOCKED`.
- `studio/autodeploy.py` — **deploys are automatic**: a thread in the worker watches
  the tip of `main` on GitHub every 5 minutes and asks the DO Apps API for a
  deployment when it moves (code push, or the nightly gallery build committing
  `site/`). No webhook, no GitHub secret, no console clicking. Needs `DO_APP_ID` +
  `DO_DEPLOY_TOKEN` in the app environment (set); `MMP_AUTODEPLOY=0` disables it.
- `studio/store.py` — the only place that talks to Postgres (psycopg3) or object
  storage (Spaces via boto3; a local directory when `SPACES_*` is unset).
- `studio/schema_pg.sql` — users, invites, projects, datasets, jobs, events. Applied
  automatically at start; idempotent. (The old Supabase `schema.sql` was removed.)
- `site/app/` — `index.html` (sign in / invite sign-up), `dashboard.html`,
  `project.html` (upload, parameters, publish), `model.html` (private 3D viewer),
  `public.html` (shared models), `admin.html` (invites + people), `app.js` (fetch
  client), `config.js` (no keys — just `/api` and the accepted file types).
- `src/minemodelingpro/imports.py` — the importer: CSV/TSV/Excel/Access/zip/Parquet →
  collars, surveys, intervals; headers matched by meaning; ft→m; %/g/t/ppm/ppb/oz-t →
  standard units; EPSG/UTM/lat-long or a local grid; writes a dataset JSON in the same
  shape as a report, so `projects.assemble` merges it like any other source.
- `src/minemodelingpro/params.py` — per-project parameters and, importantly, the
  **precedence**: `layered()` merges `auto` (report → regional) < file `_defaults` <
  per-slug entry < dataset/web settings, and reports where each value came from.
- Viewer split: `src/minemodelingpro/viewer.js` is the renderer, `model3d_viewer.html`
  the shell. `write_viewer` copies both next to the pages (`site/models/viewer.js`,
  `_shell.html`), so public pages and Studio's private viewer share one renderer.
  **Never delete `site/models/_shell.html`** — `build_all` keeps files starting with `_`.

## Where modelling parameters come from (2026-10-14)

1. **The project's most recent technical report.** `drill_tables.extract_model_params`
   lifts parent block size, bulk density, composite length, search range, capping
   grade, reporting cut-off and estimator/power from each 43-101, and
   `drill_tables.effective_date` reads its stated effective date.
   `projects._report_params` then takes them **newest first**, per key, so a recent
   resource update supplies the block size even if an older PEA supplied the density.
   Carried on the dataset as `report_params` / `report_params_from`.
2. **Else what is typical for the region + commodity.** `minemodelingpro.regional`
   measures block size and density across the whole extracted corpus and narrows from
   region+commodity → commodity → region → global as the evidence allows (minimum
   counts per key; a group's density is dropped when it disagrees with the commodity
   as a whole). Cached in `data/keep/mmp_regional_params.json`; rebuild with
   `python -m minemodelingpro.regional --build`.
3. **Else the per-commodity default**, and above all of it, whatever the user set.

`model3d.auto_params(ds)` returns both the values and a human label for each; the
model carries `param_sources`, and the block panel says "block source: technical
report (2021)" or "typical for Au in Québec (7 reports)".

## What limits accuracy now (measured 2026-10-16, n=321)

The scoreboard is in `data/keep/mmp_validation.json` and stamped into every page.
It is measured over 321 projects with a filed statement, not the 17 an earlier
version of this section rested on — and the enlarged sample overturned part of
what that said. **Correct the record: the +0.91 correlation between error and
envelope coverage was an artefact of 17 projects. Over 63 with stated geometry it
is −0.17.** What predicts the error is how much drilling the filings published:

| | n | median | middle half | within 2× |
|---|---|---|---|---|
| under 20 assayed holes | 50 | 0.322× | 0.05–0.88× | 12 |
| 20 to 60 | 65 | 0.805× | 0.33–2.20× | 23 |
| 60 to 150 | 54 | 0.980× | 0.46–1.64× | 25 |
| over 150 | 24 | 0.983× | 0.62–1.82× | 13 |

Past sixty assayed holes the median is within 2% of the filed tonnage and the
middle half spans less than a factor of four. Below twenty it is 0.32× and the
spread is a factor of seventeen. `accuracy_bands()` in validate.py computes this
and `stamp()` writes each project's own band into its page, so a page quotes the
record for its band rather than one global figure.

Headline, same pipeline, 595 models:

      at their cut-off   n=121  median 1.017x
      like for like      n= 88  median 0.890x
      at their grade     n=193  median 0.756x   within 1.5x 48, 2x 73
      where we hold it   n= 47  median 0.981x   within 1.5x 14, 2x 18

### Tested and NOT worth redoing (all measured, all negative)

- **Block size against vein width.** The error grows monotonically with the ratio
  (|log err| 0.94 / 1.29 / 1.69 for block ≤ width, 1–3×, >3×) which looks causal
  and is not. Capping the block at the vein thickness on the 22 worst cases:
  median |log err| 1.416 → 1.427, within 1.5× 2 → 1. Confounded — the worst
  ratios are the thinnest veins, hard for other reasons.
- **The zero-fill margin, and removing the zero-fill.** Costs a median 57% of the
  grade, and the wireframe now does the bounding it used to do, so it was worth
  re-testing. Over 21 projects with ≥60 intervals: median 0.590× → 0.821× with no
  fill, error 0.991 → 0.993. It shifts the distribution rather than tightening it
  (Lockerby 0.76× → 1.16×, Zacatecas 11.2× → 22.9×). A bias knob, not an accuracy
  knob — leave `gap_fill` on.
- **The deposit style's density over the regional median.** `auto_params` fills
  density from the regional table when no report states one, and that average was
  reaching `density_for` as though the project's own report had stated it. Letting
  the style supply it instead is better reasoned — a Cu-Zn massive sulphide is
  3.2 t/m³ against a 2.7 corpus average, a fifth of the tonnage — and measured
  slightly worse: on the projects where the comparison is valid, |log err| 0.978
  → 1.005 and within 1.5× of filed 48 → 44. The regional medians are measured on
  the same corpus that filed the statements, which is worth more than the physics.
  239 of 595 models rest on that table. Left as it was.
- **Government collars to place orphaned assays.** 813,586 gov holes with
  coordinates; 95 of 199 orphaned-assay projects have gov holes within 25 km and
  there is **1 ID match in 199 reports**. Quebec logs its own internal numbers
  (`23121`) not company hole names (`GR-10-108`), and carries no assays. No join
  exists to build.

### Real and fixed today

- **Scoring a filed statement on the primary metal's cut-off curve.** Raising a
  lead cut-off does not concentrate copper, so a filed copper grade could sit
  above the whole series and clamp the score to the end of the curve. Each metal
  now carries an `own` series over the same deposit blocks ordered by its own
  grade (`_own_series`). Comparisons running off the curve 56 → 35, overall
  |log err| 1.312 → 1.234, within 2× 55 → 61.

### Still open, ranked

1. **Extractor recall.** 16% of the reports MMP read nothing from have a page
   that parses as a drill table; about half of those are genuine (São Jorge page
   62 is a standard intercept table with a two-line header that we walk past).
   **448 resource-estimate reports** are in that bucket and come with a filed
   statement, so recovering them adds drilling *and* a figure to score against.
   Build a labelled recall set from the candidate pages first — my crude probe's
   false positives were statistics tables.
2. **News-release joins.** 526 projects have located holes and no grades;
   Closeology's bank carries both. The join exists; its failure rate is unmeasured.
3. **Prose intercepts.** 44% of collars-only reports state intercepts in prose but
   only 9% name a hole we can locate. Worth 30–50 thin models. Last.

### The floor

1,904 reports tabulate no drill data at all (Diablillos cites 977 holes totalling
193 km and tabulates none); 54% of those still state a resource. Those projects
contribute a statement, the body's geometry and metallurgy, and will never produce
a model. 563 models from 4,927 reports is mostly this, plus the fact that reports
cluster: 4,927 reports describe ~2,736 distinct properties.

## Configuring the geology (2026-10-17)

For a project built from technical reports the style comes from the report's own
Item 8 deposit-type section (`deposit_style.from_text`, 94% hit rate). For an
**imported** dataset there is no report, so the chain is: `deposit_style` set for
the project → a styled report within `STYLE_BORROW_KM` (15 km) → `from_geometry`,
which infers it from intercept widths, grade variability and the commodity suite.
That last step is a guess, and it used to be the only option because the style was
not on the Studio form.

The form now leads with geology, and these are the settings that matter most:

- `deposit_style` — sets density, halo reach, block size and search anisotropy.
- `dip`, `dip_direction`, `plunge` — the structural trend, replacing the
  orientation MMP measures by principal components of the mineralised cloud
  (`model3d.frame_from_trend`). Worth setting when few holes have been drilled: a
  handful on one section have no shape to measure, and the trend they imply is the
  drill pattern's.
- `anisotropy` — search ratios along (major, intermediate, across).
- `true_width_m` — the body's thickness, used to inflate the wireframe.
- `domain_units` — **which logged geology codes ARE the mineralised body.**
- `domain` — whether to triangulate a body between the holes at all.

`imports.py` now reads **lithology and alteration intervals** (`parse_lithology`,
kind `"lithology"`), keeps the codes verbatim, and carries them to the dataset as
`lithology` with the distinct codes listed in `rock_units`. When `domain_units`
names some of them, `model3d.logged_body` samples those intervals down the hole
and the wireframe is triangulated through the LOGGED unit instead of through
whatever passes a grade threshold — the rock defines the domain and the assays
only say what grade is in it. The estimator still refuses to put a grade where no
assay reaches, so the gain is bounded by assay coverage, which is correct.

This is the direction Leapfrog takes further and is worth borrowing from:
implicit surfaces fitted to logged contacts as a signed-distance function rather
than a point cloud; a trend that warps the interpolation rather than only
stretching the search; explicit hangingwall/footwall vein modelling; and hard vs
soft contact treatment between domains, which MMP already *reads* out of reports
(the contact-plot tables) without honouring.

**Validator trap:** every list parameter but `elements` used to be coerced to
floats, so `domain_units` was silently dropped and `anisotropy` had no limits
entry. `NAME_LISTS` in params.py is the fix — add any new string-list parameter
to it.

## Importing a client's own drill files (2026-10-20)

A drill database arrives as separate tables and the importer takes them that way:
collars, downhole surveys, assays and logged geology, in any mix of files or
sheets, recognised by their columns and **joined on the normalised hole id**
(`holeid.key`; and see "Two sources spell a hole two ways" below — `key` ALONE
does not join `DDH-26-001` to `ddh26001`, which this line claimed for six days). What each file was
read as, which column filled which role, and how many hole ids matched across
them is written into the dataset's notes and shown on the project page — check
that table before trusting a model. `scripts/test_imports.py` holds the cases.

- **Assays may be wide or long.** A column per element (`Au_ppm`, `Cu (%)`) or one
  row per element (`ANALYTE` + `GRADE_PPM`). In long form the unit comes from the
  row's unit column, else the element label, else **the value column's header**,
  else the element's default — copper in ppm read as per cent is out by ten
  thousand. `_unit_in` treats `_` and brackets as separators, because an
  underscore is a word character to a regex and `Cu_ppm` used to hide its unit
  behind a missing word boundary.
- **Surveys may be stations or sections.** `HOLEID, DEPTH, AZIMUTH, INCLINATION`
  or `HOLEID, FROM, TO, AZIMUTH, INCLINATION`: a table with azimuth and dip, no
  assays and no logging code is a survey either way, and with sections each
  start is a station and the last end is the deepest point the survey reaches.
  A declination column is read and **reported, not applied** — it is as often the
  record of a correction already made as an instruction to make one. "Survey
  azimuths → magnetic" on the upload form adds it (`azimuth_ref`).
- **A collar file of x/y/z alone still orients its holes**: the shallowest survey
  station gives the azimuth and dip, the deepest gives the hole length, and one
  station is enough for the orientation (it just cannot curve the path). Before
  this those holes were drawn vertical.
- **The coordinate reference is worked out from the data** (`crs_mode="auto"`, the
  form's default). x/y inside ±180/±90 with a spread under two units are decimal
  degrees — no drill programme spans less than two metres — and which of the two
  is the latitude is settled by the terrain, or by which assignment lands in a
  known region. A bare easting/northing has its **UTM zone identified by matching
  the collar elevations to the DEM**: zones that land on land (`terrain.region_of`)
  are shortlisted at zoom 11 and judged at zoom 13 on three numbers — deviation
  about the mean difference, that offset, and the slope of ground against stated
  elevation. A constant offset is forgiven (a GPS z is an ellipsoid height), a
  wrong hillside is not, and the winner must beat its rival by a distance or the
  answer is reported as ambiguous and the data stays in its own grid. A flat
  plateau cannot be placed this way and says so. Feet are only considered after
  metres fail, because a compressed elevation range fits too many places.

## What a real client database costs the modeller (2026-10-20)

The first client upload — 602 collars, 10,779 survey stations, a 48,260-row
multi-element assay table — found four things, measured not guessed. The
modeller has **1 GB** (`apps-s-1vcpu-1gb`), and at that scale it peaked at
**1.67 GB**: the kernel killed it, which from the page looked like a parse that
never ended. After the fixes below the same build peaks at **720 MB** in 42 s.

- **A job that dies with its worker used to stay `running` for ever.** Nothing
  requeued it, nothing reset the project. `jobs.heartbeat_at` + `requeue_stale`
  + the sweep at worker start fix that; `scripts/test_jobs.py` covers it against
  a real Postgres (`apt-get install postgresql-16`, initdb under
  `/var/lib/postgresql`, `DATABASE_URL=...host=/var/run/postgresql&port=5433`).
  `/api/health` now reports the worker's pulse, so "is anything listening" is
  answerable without signing in.
- **The block search was chunked by block count, not by what the search
  allocates.** Every block carries its 24 nearest samples, so a 400,000-block
  chunk was half a gigabyte in flight. `MMP_BLOCK_CHUNK` (60,000 fine blocks)
  bounds it; identical results, and faster for cache reasons.
- **A modern ICP package reports 19 elements on every sample, and all of them
  are carried.** A client's multi-element package is data they paid a laboratory
  for, and the modeller is not the place to decide which of it was worth having
  — Jordan's call, and the right one. `elements` chooses what gets ESTIMATED; it
  does not decide what survives the import. What that costs is memory, and the
  memory is answered three ways: the import and the build are now separate jobs
  (the parse's several hundred megabytes are gone before the block model starts),
  `projects._materialise(consume=True)` releases each stored row as it reads it
  so two copies never coexist, and `imports.intern_rows` shares the hole ids,
  elements and units that JSON gives every row its own copy of. Measured at
  602 holes / 915,040 intervals / 19 elements: parse 409 MB in its own process,
  build 986 MB — against 1.67 GB before, in one process, reporting a third as
  many metals.
- **How many metals get reported is a question about the machine.**
  `model3d.mem_budget_mb()` reads the container's own limit, and `_by_metal`
  reports up to 24 metals with 1.8 GB or more and 8 below that, rather than
  being killed halfway through reporting all of them. **The modeler component
  needs 2 GB** (`.do/app.yaml` says so now): at 1 GB this deposit peaks at
  ~0.99 GB with 8 metals and 1.07 GB with all 19 — too close either way. The
  live spec is in the DO console, not in the repo.
- **A lab export names au_cert_num, au_analysis_code and au_flag beside
  au_ppm.** All four start with the element, and all four were being read as
  gold; a certificate number makes a six-figure grade that passes every
  plausibility check. `_element_of` now requires the words beside the element to
  be units or grade words. (Related, same day: stripping a unit suffix before
  matching every column role turned `y_ppm` — yttrium — into the northing. The
  stripped name answers for the value column only.)
- **A collar table with a `zone` column has already answered the coordinate
  question.** `_stated_zone` uses it, and the terrain check still runs as a
  cross-check rather than as the only method.

`POST /api/datasets/{id}/reimport` ("Read the files again") re-parses stored
files in place, so an importer fix costs the client no second upload.

## Intervals are columns, not rows (2026-10-21)

`src/minemodelingpro/ivtable.py`. A drill assay was a dictionary — about 360
bytes of dictionary and three boxed floats for 26 bytes of measurement — and a
client database is 900,000 of them, carried twice. They are now five numpy
arrays and a few short string tables, written to disk as deflated buffers rather
than as text, and built back into row objects **one element at a time**, because
that is how the modeller reads them (composite this metal, then that one).

Measured on a 600,000-interval import:

| | rows | columns |
|---|---|---|
| dataset on disk | 65.9 MB | **2.1 MB** |
| load | 0.93 s | **0.05 s** |
| in memory | ~330 MB | **22.8 MB** |

And at the client's scale (602 holes, 915,040 intervals, 19 elements), the build
peaks at **663 MB** with every metal reported — against 1.67 GB when this started.

**Nothing about the data changes**, and that is held to the corpus rather than
asserted: `scripts/test_ivtable.py` checks 28 properties including 82 real
extracted reports round-tripping unchanged, and the harness in the session notes
rebuilds real projects and diffs the model JSON field by field — 11 of 11
identical, timestamps aside. Keep that habit for anything that touches this
path.

- `Intervals` holds the columns; `Row` is a `__slots__` object that answers to
  `x["grade"]` and `x.get(...)` exactly as the dictionary did, so the estimator,
  the compositing and the wireframe did not have to learn a new shape.
- `ByElement` is the `by_el` mapping the modeller had, over the table. Only the
  element being worked on is ever built into rows (cache of one).
- `sanity.fix_table` is `fix_intervals` on columns — the same `fix_values`
  decision, different plumbing. `dedupe`, `restrict_keys`, `max_to_by_key` and
  the per-element means are all vectorised; none of them builds a row.
- `to_store` / `from_store` are the storage seam. `from_json` reads **either**
  shape, so the 4,931 committed report JSONs still load as lists and nothing had
  to be re-extracted. Converting those to columns too is the next easy win —
  `assemble()` holding every report's intervals as dicts is what the nightly
  build's memory is now mostly made of.
- Depths and grades stay float64 on purpose. float32 would round the fifth
  decimal of a grade, and "the same data" has to mean exactly that.

## Which metal a deposit is about (2026-10-21)

A silver mine was reported in copper. The cause: `score(el)` ranked elements by
**how many holes carry them**, and a modern laboratory package assays every
element on every hole — so every element tied, and the tie fell through to
`ELEMENT_PRIORITY`, a generic list on which Cu sits two places above Ag. The
same tie ordered `_by_metal`, so the metal table and the NSR value formula left
the silver out of a silver deposit as well. One cause, three visible wrongs.

`ore.py` is the fix: the grade at which each metal starts to be ore, and
`significance(el, grades)` — how far above that floor this element gets here, in
orders of magnitude, measured at the 99th percentile rather than the middle,
because a deposit is the few per cent of the rock worth mining. Ranking is now
`holes x (0.05 + significance) x bonus`.

**Measured, not asserted.** Against the metal the filed resource names, with the
filed-element bonus removed from both scorers so neither is helped: ranking by
hole coverage picked it for 156 of 269 projects (58%); ranking by ore
significance picks it for 175 (65%). Against each project's own stated
commodity: 81% -> 84%. Of 449 multi-element projects, 39 change primary, and the
ones that can be checked against the geology are nearly all corrections —
Pulacayo, San Acacio, Haldane, La Parrilla and Cachinal to Ag; Lucky Shot,
Rajapalot and Frotet to Au; Accha and Brabant-McKenzie to Zn; Maniitsoq to Ni;
Opemiska to Cu.

Also on the back of that build:

- **A cut-off tonnage on its own misleads every reader of the project card.**
  "7 kt" was the rock above a 0.1% *copper* cut-off on a silver property whose
  model held 13.26 Mt. The card now shows the whole model's tonnage beside the
  cut-off slice, names the metal in both labels, and lists which elements were
  estimated with a line saying `elements` overrides the choice.
- A collar table with a zone column that yields no usable zone now says so
  rather than reporting "no UTM zone given".

**A model built before this is wrong in these ways and does not fix itself** —
the stored dataset and model are what they were. "Read the files again" re-parses
and rebuilds; "Rebuild model" alone re-runs the model on the old parse, which is
why a rebuild did not restore the coordinates.

## How far mineralisation is carried between holes (2026-10-24)

Jordan: "we aren't accounting for mineralisation in the gaps between holes which
are a reasonable distance apart ... we are coming up too short." He was right,
and the corpus says by how much.

**What qualified persons actually search.** 796 extracted reports state the
search range their own estimate used; 149 of those are projects MMP also models,
so the range can be read as a multiple of the drill spacing MMP measures from
the same collars.

| style | n | stated range, median | as a multiple of spacing |
|---|---|---|---|
| orogenic | 63 | 45 m | 1.4x |
| vms | 40 | 60 m | 2.2x |
| bulk | 123 | 100 m | 2.2x |
| pegmatite | 81 | 65 m | 2.7x |
| skarn | 69 | 75 m | 3.7x |
| vein | 284 | 60 m | 4.7x |
| iron | 30 | 100 m | 5.0x |
| porphyry | 58 | 200 m | 5.9x |

MMP searched **0.75x the spacing, capped at 70 m, for every deposit on earth** —
a median envelope of 31 m, clamped at the cap on 134 of 612 projects. (Also
worth knowing: nearest-neighbour spacing understates the pattern. The median
distance to the *fourth* nearest hole is 2.34x the nearest, because collars
cluster on pads. The multiples above are measured against the same
nearest-neighbour definition MMP uses, so they already absorb that.)

**What shipped.** `STYLE_REACH` + `reach_for_style`, and the key distinction:

- **Inside the body** — the gaps between holes — the estimate now carries as far
  as filings of that style carry it (`domain_reach`), bounded by the upper
  quartile of what those filings state. This is the change that fills the gaps.
- **Outside the body**, every metre is extrapolation past the last hole, and
  that leash is unchanged: 0.75x the spacing, capped at 70 m.
- The three passes now tier on **distance as well as hole count** (0.35 / 0.65 /
  1.0 of the envelope, with 3 / 2 / 1 holes), which is what a classification is.
  The tiers stay MMP's own words — well / moderately / thinly drilled — not CIM
  categories.
- The search radius is now never smaller than the envelope. It could be, and a
  block at the edge then had nothing to be estimated from: a silent hole.

**Measured on 78-33 projects with a filed statement, same projects each arm:**

| | med abs log error | median ratio | within 1.5x | within 2x | worse than 10x |
|---|---|---|---|---|---|
| grade-matched, as it was | 1.097 | 0.82 | 16 | 26 | 20 |
| grade-matched, shipped | **1.029** | **0.87** | 17 | 27 | 20 |
| at their cut-off, as it was | 1.149 | 1.41 | 7 | 9 | 3 |
| at their cut-off, shipped | **1.047** | 1.41 | 7 | 10 | 4 |

### Tested and NOT shipped: the long reach outside the body too

Letting the style reach set the extrapolation envelope as well looks better on
the band counts (within 1.5x 7 -> 11 at their cut-off) and is not worth having:
it leaves the symmetric error flat on the larger sample (1.097 -> 1.100), and it
creates blow-ups. **Blue Moon went to 121x its filed tonnage**, Cachinal to 9.5x,
Eastern Borosi to 7.9x — small deposits on wide spacing, where 0.75x a sparse
pattern is a long way and nothing stops it. Twelve projects moved closer to
their filing and nineteen moved further.

A related mistake, caught the same way: raising the **wireframe's** link reach to
the estimator's reach. The body's shape is a geological question — how far a unit
of this kind can be carried between two holes before the link is invention — and
`halo_max_m x 3` is what bounds it. The estimator may search further than the
body is drawn; it may not redraw the body.

**What is actually limiting accuracy now is not reach.** 20 of those 78 projects
are off by more than 10x in *both* arms, and no setting of this knob touches
them. That bucket — not the search distance — is where the next gain is.

## Why twenty of seventy-eight were ten times out (2026-10-25)

They are not comparisons of the same deposit. One number separates them, and it
is not about the model: **the tonnage the filing claims for every assayed hole
the report published.**

| filed t per assayed hole | n | median | within 2x | worse than 10x |
|---|---|---|---|---|
| under 30 kt | 10 | 3.42x | 1 | 3 |
| 30 kt - 100 kt | 9 | 1.08x | 6 | 0 |
| 100 kt - 300 kt | 9 | 1.92x | 5 | 0 |
| 300 kt - 1 Mt | 9 | 0.86x | 6 | 1 |
| over 1 Mt | 14 | 0.44x | 4 | 3 |

The correlation between log(filed tonnes per assayed hole) and log(model/filed)
is **-0.53** over 79 projects, and every >10x failure sits in one of the two
tails:

- **Under ~30 kt per hole — "the filing covers part of what we model."** Aguila
  files 112 kt Indicated; MMP holds 45 holes across the property and models all
  of it. Cajueiro files 254 kt Indicated while its own Inferred is 11 Mt. These
  read 4.4x high as a group, and the model is not wrong — it is answering a
  different question from the one the filing answers.
- **Over ~1 Mt per hole — "a resource published without its drilling."**
  Duparquet files 69 Mt behind 5 assayed holes and 7 intervals: 9.9 Mt of filed
  rock per published interval. No estimator reaches that from that data. This is
  the floor documented above, now measured rather than asserted.

What is NOT the cause: MMP's own tonnes per assayed hole is steady across the
groups — 240 kt where the score is within 2x, 268 kt filed on the same projects,
and 662 kt on the over-group. The estimator is behaving consistently; the
denominators are not.

**What shipped.** `validate.py` gains `comparability()`, `mark_comparability()`
and `comparability_bands()`, the headline gains a comparable-only line, and
`stamp()` writes each project's own verdict into its page, so a reader can see
whether the filing beside the model describes the same rock.

      AT THEIR GRADE    n=51  median 1.006x  within 1.5x 14  2x 22
      COMPARABLE ONLY   n=27  median 1.076x  within 1.5x 10  2x 17   >10x: 1
        set aside: 22 resource published without its drilling
        set aside: 19 filing covers part of what we model

Quoting one blended figure over all 51 describes neither population. Where the
filing and its drilling are in the same world, **63% of models land within 2x
and exactly one is more than 10x out.**

**The next real gain is per-zone modelling.** The 19 "filing covers part of what
we model" projects are properties with several mineralised zones where the
statement covers one. MMP builds one model per project by design; clustering the
mineralised intercepts and reporting the zone that matches the filing's own
extent would make those nineteen comparable. That is the work, not more reach.

## One project, modelled body by body (2026-10-25)

`src/minemodelingpro/zones.py`. A property is not a deposit. Triangulating every
mineralised intercept on a property together draws a sheet across the ground
between two lenses a kilometre apart and fills it with grade — which is how
Aguila's 112 kt filing came to sit beside a model of the whole property.

A **zone** is a connected body: intercepts reachable from one another in steps no
longer than the style's own reach. Each zone now gets its own wireframe, and the
project is the union of them plus a body built from mineralisation that belongs
to no zone — **the zones take rock away from the bridges between them, never from
the drilling itself.** Dropping those leftovers was measured and is worse (see
below). 71 of 79 scored models carry more than one zone.

**It is still one model.** `el["zones"]` carries each body's holes, span, bounding
box, block count and its own tonnes/grade/contained series on the project's own
cut-offs; every block carries a zone id (`blocks.zone`). The viewer shows a Zones
panel listing what each body holds, and picking one isolates its blocks and flies
to it — the totals above it stay the project's. Measured in a browser on
Forrest Kerr: 12,027 blocks whole, 7,598 for Zone 1, 4,425 for Zone 2.

**Measured on the 79 scored projects, same projects each arm:**

| | med abs log error | median | within 1.5x | within 2x | worse than 10x |
|---|---|---|---|---|---|
| one body per project | 1.013 | 0.89 | 18 | 28 | 20 |
| zones, leftovers dropped | 1.073 | 0.83 | 16 | 29 | 18 |
| **zones, leftovers kept** | **0.994** | **0.91** | 16 | 28 | 19 |

Accuracy is a small net gain, not a transformation — the point of this work is
that a property with four lenses can now be *assessed*: what each body holds,
how much of the project it is, and which one the filing beside it describes.
Splitting without keeping the leftovers is the trap: it helps the over-estimates
(Auld Creek 112x -> 92x) by shrinking everything, and pushes the already-short
further down (Aurora 0.40x -> 0.11x).

## Improvements reach models on their own (2026-10-25)

Jordan: "do i need to have the model itself rebuilt every time we improve our
modeling processes? if so that is counter intuitive." Correct, and it was true.

A model is a stored artifact, not a live calculation. The public gallery hid
this — CI rebuilds it nightly from current code — but a client's private model
sat at whatever the code was the day they pressed the button, with nothing
telling them a newer one existed.

`model3d.MODEL_VERSION` is stamped into every model and into the project's
`stats`. `worker.refresh_stale_models()` finds ready projects whose stamp is
behind and queues a build: `REFRESH_BATCH` (3) at a time, newest first, only when
the queue is otherwise empty so a client's own upload always goes first, never
for a project that already has a build queued. `MMP_AUTO_REFRESH=0` switches it
off. A resumed gallery run (`resume_after`) also refuses to skip a page whose
stamp is behind — "built recently" and "built by this code" are different things.

**Bump MODEL_VERSION when a change alters what a model CONTAINS** — estimator,
wireframe, reach, primary metal, deposit style, block sizing. Not for a viewer or
page change: those re-render anyway and a bump costs every client's data a trip
through the estimator for nothing.

## Presence is not grade (2026-10-25)

Two faults, one mistake, found in one screenshot: a silver-cobalt property
modelled as a **primary gallium** deposit of **sedimentary phosphate** type.

- `ore.FLOOR` wrote every floor as a bare number under a comment saying which
  unit was meant. Gallium is assayed in g/t and was floored at 0.01 as though
  that were per cent, so 17 g/t of plain crustal background scored
  `log10(16.3/0.01)` = 3.2, clipped to the maximum 1.0 — it outranked silver at
  300 g/t (0.708) on every package that assayed it. Floors now carry their own
  unit, `ore.floor(el, unit)` converts, `Intervals.ore_fraction` passes the
  table's actual unit, and the by-product metals get the grade they are mined at
  (Ga 50 g/t, Ge 50, In 20, Te 5). `drill_tables._DEFAULT_UNIT` and `ore.FLOOR`
  are checked against each other in `test_imports.py` — keep them in step.
- `deposit_style.from_geometry` had `if "P2O5" in com: return "phosphate"` with no
  grade and no width test, so any lab package reporting phosphorus made the
  property a bedded phosphate horizon — which then set the block size, density,
  search reach and anisotropy. `model3d` now filters the suite to elements that
  reach ore grade before passing it as evidence, and the phosphate rule needs a
  bedded width as well.

The general rule, and it has now cost three visible wrongs: **a modern ICP
package reports thirty elements on every sample, so "is it present" discriminates
nothing. Only grade does.**

## Seeing the body, zone by zone (2026-10-25)

Jordan, on gaps between nearby holes: "i need to be able to toggle the wireframe
that is being used so i can get a better sense of what the model has imagined
exists in terms of deposit shape, not just the block model."

The wireframe decided which blocks may exist and was then discarded, so a hole in
a block model had two unreadable explanations: the body never reached there, or
it did and the estimator found nothing. `el["body"]` now carries the domain on the
block grid — deduped cells, capped at `BODY_MAX_CELLS` (120,000) and thinned onto
a coarser lattice beyond that — **with a zone id per cell**. The viewer draws it
as a translucent envelope under "Deposit shape (wireframe)", coloured by zone
(`ZCOL`, shared with the zone chips and the per-zone rows so a body is the same
thing in the picture and in the table), labelled in place, and isolated to one
body when a zone chip is picked. Zone 0 is real mineralisation belonging to no
named body: grey, labelled as such, never hidden.

Browser-verified on Angilak (17 bodies): 100,473 cells, Zone 2 isolates to 12,847
cells and 13,137 blocks, back to all restores 100,473. Los Ricos North (55
bodies): 36,309 cells, Zone 1 isolates to 2,516. No page errors.

**Measured while checking the gap complaint.** Share of mineralised intervals with
no estimated block within one block diagonal, on the four most heavily drilled
public projects: Adelita 2.3%, Angilak 4.6%, Pico Machay 4.0%, Los Ricos North
4.2% — median 4.1%. The estimator is not systematically refusing ground the
drilling tested. What to watch instead is body fragmentation (55 bodies on one
property), and modelling the wrong metal: a diffuse background element fragments
into many small zones and looks exactly like a gappy deposit.

## The landing page had no menu bar (2026-10-25)

`/nav.js` was not in `_OPEN_EXACT` in `studio/server.py`, so a signed-out visitor
got `401 {"detail":"sign in first"}`, `MMPNav` was never defined, and the empty
`<div class="topbar">` rendered as nothing — a page returning 200 with no way to
sign in. The open list is hand-maintained and nav.js was added when the bar was
unified (2026-10-19) without updating it. `scripts/test_public_assets.py` walks
every public page's scripts and stylesheets and fails if one would be refused or
is missing from disk. **Add any new asset a public page loads to `_OPEN_EXACT`.**

## Reading the drilling against the model built from it (2026-10-25)

Jordan: "i need to be able to see hole data outside of the model. the drill data
on the modeling screen is saying we have long intervals of mineralization that
was intersected but the model is not reflecting the same type of data."

That is a checkable statement, so the viewer now checks it instead of leaving it
to the eye. Blocks sit on a regular lattice, so "is there a block at this point,
and what grade did it get" is a hash lookup (`blockCells`, `blockAt`) rather than
a search. `reconcile()` walks every assay interval at or above the current
cut-off down its own hole at half a block a step and records how much of its
length falls inside an estimated block. Entirely client-side, on data the page
already carries — no rebuild, and it follows the cut-off slider (debounced 260 ms,
since it is a full pass over the intervals).

- The Holes table gains **Ore m** (interval length at or above the cut-off) and
  **In model** (how much of it the blocks cover). A hole under 50% is shaded.
- One line under the table says it for the project: "the assays report N m at or
  above X, and the block model covers P% of it."
- Three CSV exports: **Holes**, **Intervals** (every interval with its position,
  whether a block exists there and that block's grade) and **Unmodelled
  intervals** (the ones under 50%, longest first). Coordinates are labelled
  `x_local_m`/`y_local_m` because the model is recentred on the drilling, with
  real `latitude`/`longitude` beside them from `frame.lat0/lon0`.

Measured on Angilak: 723 m of U3O8 at or above 0.05%, model covers 89% (645 m);
156 intervals totalling 72 m sit mostly outside the blocks. The whole pass takes
1.6 s over 3,668 intervals.

## The renderer was stale for six days (2026-10-25, found while doing the above)

`site/app/model.html` fetches `../models/_shell.html` and `../models/viewer.js`.
Those are **build artifacts committed into `site/`**, refreshed only when the
nightly gallery build runs — so every viewer improvement since 2026-10-19 (the
zones panel, the deposit-shape toggle, this drill-data work) reached a client's
private model a day late at best, and not at all if the build failed. The same
staleness that made models need a button press, one layer down.

`studio/server.py` now serves `/models/viewer.js` and `/models/_shell.html` from
the **package** (`src/minemodelingpro/`), which is this deployment's own code.
The explicit routes are registered before the `app.mount("/")` static mount, so
they win; `scripts/test_public_assets.py` asserts both the routes and that
ordering. The committed copies under `site/models/` are still refreshed (public
gallery pages on GitHub Pages are served statically and have no FastAPI in front
of them) — but Studio no longer depends on them.

**Old model pages are safe with a new renderer**: every new panel lookup guards on
a null element, so a page whose baked shell predates a control simply does not
show it. Keep that habit.

## A build that failed silently, and names that lied (2026-10-25)

Three complaints, three real causes.

**"building the model also keeps failing."** The card said "attempt 2" and gave no
reason, because there was none to give: `requeue_stale` put a dead job back on
the queue without writing anything, and `log()` on the attempt that succeeded
overwrote whatever had been there. A build that died once and worked the second
time was indistinguishable from one failing for ever. `jobs.notes` (idempotent
ALTER) now accumulates a line per dead attempt — "attempt 1 stopped responding
after 20 minutes and was restarted — most often the modeler ran out of memory and
the kernel stopped it without a message" — and the project card shows it in red
above the log. Four tests in `test_jobs.py`, including that a later success does
not erase it.

**The worker now says how much memory it has**, on every beat
(`worker._pulse()` → `/api/health.worker_note`: "mem 2048 MB · model v8"). The
modeler is sized in the DO console, not in the repo, and a build that dies at
1 GB and survives at 2 GB looks identical from the page. Check this first when a
build dies.

*Caught by the test, worth remembering:* `concat_ws(chr(10), notes, %s)` fails
with "could not determine data type of parameter $1" — Postgres cannot infer a
bare parameter's type inside `concat_ws`. It needs `%s::text`, and without the
cast `requeue_stale` raises, the sweep swallows it, and **no stale job is ever
requeued again**. Always exercise a store change against the real Postgres.

## The zone names were in the wrong place (2026-10-25)

Jordan: "zone labels are completly blocking my ability to be able to see the
model" and "why does the wireframe not correspond whatsoever to the zones being
outlined."

The second is the real bug. A label was drawn at its zone's **mean** cell
position, and a body that bends round a corner or sits in two lobes has a mean
in empty ground — or inside a different zone's body. The names genuinely did not
correspond to the shapes. The viewer now computes each body's **medoid** (the
cell nearest the mean, which is always a cell of that body) when it builds the
mesh — client-side, from cells already shipped, so no rebuild — and anchors the
name there. Verified 17/17 anchors are cells of their own body on Angilak.

The first is a default: nineteen names over a deposit cover the thing they
describe. Labels are now **opt-in** ("Name each body on screen", nested under the
shape layer, which only appears when the shape is on), smaller and at 82%
opacity. Picking a zone still names that one body, because then it is the only
label on screen.

**And the question under both:** "is this telling me the bulk of the
mineralization has been excluded from the wireframe?" That is answerable, so the
shape note now answers it in place rather than leaving it to the eye: *"Of the
723 m of U3O8 the assays report at or above 0.050%, the model covers 89%"* —
turning red with "open Drill data to see which holes" below 70%. `reconcile()`
got there by desurveying once per interval instead of once per sample step (a
surveyed path is straight to well under a block over a metre of core): 1.6 s →
1.1 s, and it scales with the intervals above the cut-off, not all of them.

## The data browser belongs on the project page (2026-10-25)

Jordan asked four times to be able to see his own drill data, and I answered
three of them by building something inside the 3D viewer. **Someone checking what
was imported is on the project page, not orbiting a block model.** That is the
lesson; the feature was never the hard part.

`GET /api/projects/{id}/data?table=assays|collars|surveys&q=&el=&limit=&offset=`
reads the parsed dataset straight out of storage — so it shows exactly what the
modeller was given, not a re-derivation — and pages server-side, so a 919,152-row
assay file opens as fast as a small one. The project page gains a **Your data**
card: three tabs, an element filter, a hole filter, paging, and a CSV of the
current page. `scripts/test_data_api.py` (14 tests, real Postgres) covers the
three tables, both filters, paging, the limit bound, another account's project
being refused, and a project with no parsed data saying so.

*Caught by the test:* a stored interval's element key is **`el`**, not
`"element"` (`ivtable.from_rows`). Collars are `e`/`n`/`z` + `hole`, surveys are
`md`/`az`/`dip`. The endpoint accepts `x`/`y` as well, but check `from_rows`
before assuming a key name.

**The first version 500'd on the real file and the tests did not catch it**,
because the fixture had four rows. It built a `Row` object per interval to count
and slice them — a million objects in a web process on a 919,152-row assay file.
The endpoint now does every selection, filter and count on the numpy columns and
materialises **only the rows on screen**: `index()` for the element, `isin` on
the hole NAME TABLE (a few hundred strings, not a million), then a slice.
`test_data_api.py` builds a **720,000-row** dataset and asserts the first page,
a page at offset 700,000, both filters, and that peak RSS does not move across
them — 510 MB before and after. **Any endpoint over a client's data gets a test
at a client's scale; a four-row fixture proves nothing about this.**

**And it 500'd a second time, for a different reason the tests also missed.**
`do_import` stores `IVT.to_store(dataset)`, whose `intervals` is a **dict of
deflated base64 buffers**, not a list of rows — and `Intervals.coerce()` reads a
list or a table, so on a dict it iterated the keys as though each string were a
row. Every fixture I had written was a list, so the endpoint was only ever tested
against a shape production does not store. `test_data_api.py` now builds its
fixture with **`IVT.to_store`** — the production writer — and asserts the dict
shape, the round trip and the filters on it. **Write the fixture with the code
that writes production data, or the test is checking a shape nobody stores.**

The page layout followed the same lesson as the viewer panel: **Your data** sits
*above* the import log, and the log's prose ("using 32 of 338 columns…", which
column became what) is folded into `<details>`. A wall of text between the person
and their data is the same mistake as a wall of controls.

## Zones were being split by the wrong distance (2026-10-25)

Jordan: "if mineralization is intersected at roughly the same depth theyre just
trying to prove continuity. it doesnt mean theyre entire new fucking zones", and
"why is no continuity being inferred anywhere".

Right, and the cause was a conflation I introduced. **Two different questions had
one answer:**

1. *How far may I draw a solid between two holes?* — the wireframe's. Tight on
   purpose and measured: a long one invents rock (Blue Moon, 121x).
2. *Are these two intercepts the same body?* — the zone's. A step-out hole exists
   precisely to prove continuity across more ground than (1) allows.

Zone membership was using (1)'s answer — 26 m on Langis — so every step-out
longer than that started a new "zone", giving 19 of them on one vein system, and
because each zone gets its own wireframe, **no blocks filled the ground between
them.** The fragmentation and the missing continuity were the same bug.

Zone membership now uses `max(wireframe reach, el_reach)` — the distance this
style's own filings infer continuity over — **in the deposit's own anisotropic
frame** (`zones.warp`, the same transform the estimator searches in), so it is
generous along strike and down dip and tight across. The wireframe keeps its own
bound, unchanged. MODEL_VERSION 9.

Measured: Los Ricos North 55 bodies -> 32, Pico Machay 15 -> 2, Angilak 17 -> 11,
Adelita 2 -> 1.

## The viewer panel had become a scroll (2026-10-25)

Jordan: "i dont want to have to scroll for fucking ever to toggle everything on
screen this layout is retarded", and "why is this being shown in the fucking
toggle menu" (19 zone chips and a zone table, inside the Model panel).

Fair. I had been appending each new feature to one panel. Now:

- **Show (the toggles) is first** — it is the most-used control and was four
  scrolls down. Opacity sliders are in a `<details>` under it.
- **Bodies is its own panel** (`pZones`), minimised, with its own button in the
  mobile tool strip. Zone chips are a reading of the model, not a display toggle.
- **Size & extent** is a `<details>` at the bottom; the nav hint went inside it.
- The shape note is one line with the detail on `title=`, not a paragraph.

**Rule for anything added next: a new control goes in the panel whose question it
answers, and prose goes on a tooltip.**

## Efficiency inside 1 GB, measured not assumed (2026-10-25)

Jordan: "im not increasing the monthly cost of this. you need to find a way to
make it more efficient." The modeler stays on **1 GB** (`/api/health` reports
what it actually has: `"mem 1048 MB"` — `.do/app.yaml` asks for 2 GB but that
file is a reference copy; the live size is only in the DO console).

**Every build now reports its own time AND memory per phase** (`Phases`,
`_rss_mb`), stamped on the model as `timings` / `memory_mb` / `peak_mb` and
printed on the project card: *"44s: estimate 38s, wireframe 5s, metal table 1s ·
peak 882 MB"*. Measure before optimising; this is the instrument.

Measured at a client's scale (602 holes, 910,224 intervals, 27 elements):

| phase | time | memory added |
|---|---|---|
| block estimation | 26 s | 150 MB |
| metal table (24 metals) | 12 s | **0 MB** |
| wireframe | 4 s | 46 MB |
| zones | 4 s | 41 MB |

**The 8-metal cap below 1.8 GB was wrong.** It was set when every metal's
intervals were dictionaries; on the columnar table the metal table reuses the
primary's blocks and estimates a grade at their centres, so 24 metals cost
**12 s and no memory at all**. Cutting a client to 8 metals on a 1 GB box bought
nothing and removed the one check that catches a wrong primary metal — which has
now been wrong twice (copper, then gallium), and is exactly why Jordan requires
every metal. Threshold is now 900 MB, so a 1 GB modeler reports all 24.

`grade_at` also caches its search plan (`_geom_key`, `_LRU(2)`): every metal is
estimated at the same block centres from composites at the same positions, so it
was one neighbour search repeated per metal with only the grade vector changing.
The plan is bounded by a share of `mem_budget_mb()` and skipped when it would not
fit — the modeller has been killed by exactly this kind of "small" extra before.

**The next lever, not yet taken:** `estimate` is 60% of the build and runs once
per element in `elements` (3 by default). The metal table already carries every
metal's grade at the primary's block centres, so two of those three full block
models exist mainly to let "Colour by" switch layers. Serving those from the
metal table instead would cut the dominant phase by about two thirds. It changes
what the viewer reads, so it needs the field-by-field model diff first.

## Compositing used the midpoint, not the interval (2026-10-25)

Jordan: "are we not using the full length of an interval to properly assess metal
content and modeling". **We were not.**

A composite took the grade of whichever segment its **midpoint** landed in. So a
metre of 1,000 g/t inside a 5 m composite scored **0 g/t-metres** when the
midpoint missed the vein and **5,000** when it hit — the same metre of core worth
nothing or five times itself depending on where it sat in the hole. The error is
the composite length over the sample length, which on narrow veins (1 m assays,
5 m composites) is the deposit. Both cases are in the commit; metal was not
conserved in either.

A composite is now the **length-weighted average of everything it spans**:
`sum(overlap x grade) / composite length` with the zero-fill on, `/ assayed
length` with it off. Metal is conserved exactly. `MMP_COMPOSITE=midpoint`
restores the old rule so this stays A/B-able.

**Measured, 52 projects with a filed statement AND at least 60 assayed holes —
the population where the comparison means anything** (`/tmp/claude-0/ab.py`,
resumable because each pair takes longer than a tool call):

| | median ratio | med abs log err | within 2x | >10x |
|---|---|---|---|---|
| midpoint | 0.441 | 1.324 | 17 | 17 |
| **length-weighted** | **0.520** | **1.222** | 16 | **16** |

Paired: length is closer to the filing on 28 projects, midpoint on 23, one tied.
**That is a weak edge, and it must be read with the mechanism, not instead of
it.** Sampling a spike at the midpoint *inflated* composite grades; removing that
inflation lowers them, so at grade-match a lower cut-off is needed and more
tonnage comes with it — tonnage rose on 41 of 52. Most MMP models are short, so
that helps (Cahuilla 0.131x -> 0.896x); the ones already over get worse
(Cajueiro 13.7x -> 93.9x, Herbert 0.67x -> 3.22x). Cajueiro is a known "filing
covers part of what we model" case, so its ratio was never a measure of the
estimator.

**Shipped on the mechanism, not the median.** A rule that turns one metre of
1,000 g/t into either nothing or five times itself is indefensible whatever it
scores in aggregate, and the corpus is at worst neutral on it. An early sample
sorted smallest-project-first showed the opposite and was noise: those are the
"resource published without its drilling" projects where every ratio is 0.1x.
**Sample the population where the comparison is valid, or measure nothing.**

## The assay table was broken by a duplicate id (2026-10-25)

Hours of this, and the cause was two characters. The project page already had
`<button id="del">Delete project</button>`. I added `<select id="del">` for the
element filter. **`querySelector` returns the first match**, so every `$("#del")`
resolved to the Delete button, and `.options.length` threw
*"Cannot read properties of undefined (reading 'length')"* on page load — before
a single row could render.

It survived because the symptom pointed everywhere except at the markup: the
endpoint answers 926,478 rows in 0.17 s and 50 MB, the route is live, the static
assets are current, the server is fast. **All of that was true and none of it was
the bug.** What found it was putting the first stack frame into the error message
and counting lines: `project.html:275:30` is exactly `.length` on line 275 of the
deployed commit.

The filter is now `#d-el`, and `test_public_assets.py` fails on a duplicate id in
any page under `site/` — verified to flag `del` when the duplicate is put back.

**Lesson, and it cost a day: when a page throws, read the stack frame before
theorising about the server.** I blamed deploys, object storage, memory and row
counts in turn, shipped four changes against those theories, and the browser had
been naming the line all along.

## A detection limit is not a grade (2026-10-25)

Jordan, reading his own assay table: "several metals appear to have 'filler'
values in them. for instance on the gallium which says 10 across the board for
some holes or 5 or whatever." He is right, and it is why Langis reported
**12.9 g/t Ga over 91% of its tonnage and 7.40 Moz of contained gallium**.

A laboratory reports a sample under its detection limit as `<10`. An export turns
that into the number `10` — or `5`, half the limit. Those are not measurements of
anything; they say *we looked and found none*. Carried as grades they make a
metal look pervasive at a constant low value, which inflates its mean, its
contained metal, and its `ore.significance` — the same background-metal failure
as the gallium floor, arriving by a different road.

`sanity.detection_fill` finds the signature: one exact value repeated across at
least a quarter of the positive assays (minimum 40), sitting at the very bottom
of the distribution (nothing meaningfully below it), and not the entire
population. Those samples become **zero**, not half the limit — MMP's question is
whether a metal is ore here, and DL/2 answers it with a number nobody measured.
`strip_detection_fill` runs first in `fix_table`, so every later step — ore
significance, the primary metal, the estimate, the metal table — sees non-detects
as non-detections. Reported in "Repaired on the way in", never silent.

**Measured against the corpus before shipping:** over 1,385 element populations
in the extracted reports it fires on **23 (1.66%)**, and every one is a textbook
limit — Zn 0.003%, Mo 0.001%, Bi 0.0005%, Ni 1e-05%, Cu 0.01%, Ag 1 g/t. Five
tests in `test_imports.py` cover the catch and the four ways it must decline:
a real lognormal population, an element that is one value everywhere, too few
samples, and a spike that is not at the bottom.

Both of the items this screenshot left open are now done — see the two sections
below.

## The ground, interpolated from the collars (2026-10-25)

A project in a local mine grid has no map position, so no DEM can be read for it
and every intercept was drawn against a **flat datum**, which misplaces the whole
deposit in depth. But a drill collar is a surveyed point ON the topography, and
it is the one elevation record every drill database has.

`terrain.from_collars` fits the ground from them: inverse-square over the twelve
nearest collars, on a lattice about half the collar spacing, smoothed by half a
cell. **Local rather than global on purpose** — a weighted mean of every collar
reverts to the property's average elevation wherever the drilling thins, which
flattens exactly the relief this exists to show. `model3d.build_project` uses it
whenever `terrain.grid` returns nothing, and it carries `from="collars"` plus a
note, so the viewer says what it is instead of passing it off as a DEM.

Measured over 32 local-grid public projects: the surface passes within **0.82 m**
of the collars it was built from (median of medians), median p90 3.6 m, median
payload 122 KB.

**It also finds bad data.** 75 of 5,256 collars (1.43%) state an elevation no
surface can pass through — Goldboro has two 1.6 m apart differing by 75 m, South
Mountain two 21 m apart differing by 431 m. Mixed datums between reports, not
hillsides, and one of them bends the ground around it. They are dropped and the
count goes into the model's note rather than being smoothed over silently.

**The outlier test is a SLOPE, not a number of metres.** A first version used a
flat 20 m allowance and threw away real folded hillsides: 5.44% dropped across
the corpus and 1 in 80 on noiseless synthetic ground. Judged instead against
twice the neighbours' own baseline, clean data loses nothing and the 47:1 slopes
go. `scripts/test_terrain.py` holds 19 checks, including that ordinary survey
scatter is not called an outlier and that a planted 400 m collar does not move
the ground near it.

## Why the wireframe looked nothing like the veins (2026-10-25)

Jordan: "there seems to be minimal correlation between the wire frame and the
actual mineralization. this is a vein type system." Two separate faults, and the
number he was reading was one of them.

**1. The fill ratio was measuring the cut-off slider.** "The estimate fills 31%
of this shape" was computed in the browser against `blockCells()` — and the page
only ever receives the blocks above the display threshold (`shown_from`), never
the rest. So it compared a whole shape against a cut-off slice. Counted at build
time against every estimated block (`body.filled`), the same projects are Avino
**91.8%** (the old metric: 6.9%) and El Cubo **98.2%**. **Any ratio computed in
the viewer is computed over the blocks the page carries, which is not the model.**

**2. Mineralisation belonging to no named zone was drawn as ONE body across the
whole property.** Intercepts too isolated for the zone finder to name are kept
rather than dropped (dropping them shrinks models that are already short) — but
they were all triangulated together, and on the worst cases that sheet *was* the
model: White one sheet spanning **6,825 x 7,800 m**, 8,169 of 8,173 cells, with
its two named zones holding 2 cells each; Castle **1,940 x 1,124 x 622 m**,
52,755 of 52,757. Each triangle passed the alpha test individually; the sheet was
a legal chain across ground the zone finder had already judged discontinuous.
That is the failure the zone split exists to prevent, reintroduced for the
remainder.

Each leftover is now its own connected body, built **exactly as a named zone is**:
clustered at the continuity distance, then given the composites that belong to it
before triangulating. Clustering at the wireframe's tighter reach instead, with
no second step, left most components under three points and collapsed White from
8,173 cells to 12 — one fiction for another. A body one or two holes have seen
gets no surface (three intercepts are needed for a triangle) and is drawn as the
intercepts themselves; `no_surface` counts them and the viewer says so rather
than showing an all-but-empty layer.

**Measured over 131 projects, same projects both arms:**

| | median fill | lower quartile | under 60% | under 30% | median cells |
|---|---|---|---|---|---|
| one leftover sheet | 0.805 | 0.52 | 47 | 14 | 13,353 |
| **leftovers as bodies** | **0.968** | **0.92** | **3** | **2** | 4,571 |

Fill improved on 76 projects and worsened on **0**. By style it is exactly the
two that go down the tabular-sheet branch, and the styles that were already right
barely move:

      vein       55   0.545 -> 0.945        skarn      11   0.993 -> 0.995
      orogenic   13   0.468 -> 0.983        porphyry    7   0.998 -> 0.998

**Against the filed statements it is neutral, and shipped on the mechanism.**
114 projects with a statement and >=60 assayed holes, `MMP_LEFTOVER=sheet`
restores the old rule so this stays A/B-able:

| | median ratio | med abs log err | within 2x | >10x |
|---|---|---|---|---|
| one leftover sheet | 0.800 | **1.210** | 41 | 32 |
| leftovers as bodies | 0.789 | 1.260 | **42** | 32 |

Median tonnage change **0.998x** — one project moves more than 2x down
(Castle, already at 0.049x of its filing), none up. Paired it is a coin flip:
closer on 31, further on 33, tied 50. The movers that matter moved the right way
(Auld Creek 130x -> 84x, Montauban 3.35x -> 1.72x). A sheet drawn 6.8 km across a
property from intercepts already judged discontinuous is indefensible whatever it
scores, and the corpus is neutral on removing it.

MODEL_VERSION 13. `scripts/test_zones.py`: 15 checks, including that two lenses a
kilometre apart stay two bodies, that triangulating them together does span the
gap (the failure, pinned), that lone intercepts are kept, and that clustering
happens in the deposit's own frame.

## A client's own build does not queue behind the auto-refresh (2026-10-26)

`refresh_stale_models` queues `REFRESH_BATCH` (3) rebuilds on a version bump, and
there is **one worker** — so a client pressing "Rebuild model" sat behind all of
them, which is part of "why are rebuilds taking so fucking long". `jobs.source`
(idempotent ALTER, default `'user'`) marks what the sweep queues as `'refresh'`,
and `claim_job` orders by `(source = 'refresh'), created_at`: a person waiting on
their own build goes first however long a refresh has been queued, and among jobs
of the same kind oldest still wins. Five more tests in `test_jobs.py` (31 total),
including that the sweep actually tags its own jobs — without the tag the
ordering is a no-op.

**Running the Postgres tests in this container:** the log path must be writable by
the postgres user, which is why `pg_ctl -l /tmp/...` fails and
`-l /var/lib/postgresql/pg.log` works:

```bash
mkdir -p /var/run/postgresql && chown postgres /var/run/postgresql
su postgres -c "/usr/lib/postgresql/16/bin/pg_ctl -D /var/lib/postgresql/t \
  -o '-p 5433 -k /var/run/postgresql' -l /var/lib/postgresql/pg.log start"
su postgres -c "/usr/lib/postgresql/16/bin/psql -p 5433 -h /var/run/postgresql \
  -c 'create database mmptest' postgres"
DATABASE_URL='postgresql://postgres@/mmptest?host=/var/run/postgresql&port=5433' \
  PYTHONPATH=src python3 scripts/test_jobs.py
```

The pool prints "couldn't stop thread … within 5.0 seconds" at exit after the
summary line; it is noise from psycopg's pool teardown, not a failure — grep for
`passed,` rather than reading the tail.

## A drill database is read hole by hole (2026-10-26)

Jordan, looking at 144,774 rows of one-metre assays paged 200 at a time: "this is
impossible to read. i need one line per drill hole, with the ability to expand the
data on each hole."

Right, and the shape was the whole problem. The table was one row per **element
per metre**, so a 602-hole database assayed for four elements over 60 m is
144,480 rows — 723 pages — to find out what is in one hole. A drill database is
read hole by hole, and a metre of core assayed for twenty elements is ONE interval
with twenty numbers on it, not twenty rows.

**The hole list is now the default** for Assays and Surveys (Collars is already
one line per hole, so its view control is hidden). Click a hole and its intervals
open inline, **pivoted wide**: one row per from/to, a column per element with its
unit. "Every row" keeps the flat table for anyone who wants it.

      All elements   hole | samples | elements | from | to | assayed (m)
      Ag picked      hole | samples | from | to | assayed (m) | max Ag | mean Ag

- `GET .../data?group=hole` — one row per hole, vectorised over the interval
  columns (`np.bincount`, `np.minimum.at`, `np.unique` on `(hole, from, to)`),
  cached per (stored file, element) in `_HOLE_CACHE`. **Never builds a Row**, the
  lesson from the first version of this endpoint.
- `GET .../data?hole=X&wide=1` — that hole's intervals, pivoted.
- **Assayed metres are CORE metres.** Summing interval lengths over a 20-element
  package counts every metre twenty times; the length comes from distinct
  `(hole, from, to)` triples. Both the server and the client grouping do this, and
  both are tested for it.
- The page groups client-side when it is reading the built model (those rows are
  already in memory) and server-side for the raw parse. Two implementations
  because they sit over two different sources; `groupByHole` / `pivot` in
  `project.html` and `_read_holes` / `_read_one_hole` in `server.py`.

*Caught by driving it in a browser:* on a project whose model is not written yet
the page falls back to the raw parse, and the element dropdown was only ever
filled from the model — so "All elements" was the only choice those projects ever
offered. The raw path now fills it from the response's own `elements`.

`scripts/test_data_api.py` is 68 tests. At 720,000 rows the hole list returns
**600 holes** rather than 720,000 rows, a second call is served from the cache,
and expanding one hole returns 60 rows with 23 columns rather than 1,200 rows.
Browser-verified on both sources with no page errors: 39,600 model rows -> 220
holes, expanding LM-16-001 gives 60 intervals as `48.6 | 49.6 | 1 | Ag 0.1 |
Co 0 | Ni 0`.

## Adding a source that was never a file (2026-10-26)

Jordan: "it seems my assay data is missing some details that werent provided for
the langis project. i need a way to add additional sources to the model (i.e.
data pulled from a news release or whatever) to better assemble the model."

Two mechanisms already existed and neither reached: a project merges every
dataset on it by normalised hole id (so a second upload already adds drilling),
and `attach_to` folds a PUBLIC MMP project in. **There is no public Langis data
in the corpus** — checked — so attaching could not help. What was missing is the
way drilling actually arrives when there is no file: a news release, which states
its numbers in a space-aligned table nobody exports.

`drill_tables` already reads exactly that — it is the extractor behind four
thousand technical reports. So the work was plumbing, not parsing:

- `imports.release_text()` runs it over a text file and returns the importer's
  OWN collar and interval shapes. `build_dataset` calls it when a text file
  yielded no table a reader could see, so **a paste is an ordinary dataset** —
  merged by hole id, shown in the import log, present in the hole list. There is
  no second kind of source in the model, only a second way in.
- A release names its grid in the words above its table ("NAD83 UTM Zone 17N")
  and `detect_crs` reads it. Without that the collars fall back to a local grid,
  which the importer's own note says "cannot merge with other sources for the
  same project" — the one thing an added source exists to do. With it, the
  Langis-style fixture places at EPSG 26917, 47.430 N 80.016 W: Cobalt, Ontario.
- `POST /api/projects/{id}/sources/preview` reads a paste and stores nothing.
  `POST .../sources` keeps it as the .txt it is, so "Read the files again"
  re-reads it like any upload.

**The preview is the feature.** The row counts are not what decides whether a
source reaches the model — whether its holes JOIN does. A release naming
`LM-26-101` against a collar table that says `LM26101` lands nowhere, silently.
The card reports, before anything is stored: how many of its holes are already in
the project, how many are new, and **how many carry results but have no collar
anywhere** — naming them *as the release wrote them*, never as normalised keys,
because nobody recognises `ZZ-99-1` as their own `ZZ-99-001`.

**`validate` now takes `standalone`.** A release of six intervals on three holes
is a good addition and a bad standalone database, and `do_import` RAISES on a
validation error — so holding an added source to "at least 3 collars, at least 8
intervals, collars sharing hole ids with its own assays" made every added source
fail. The minimums apply to a project's FIRST dataset; an addition only has to
hold something. Whether it joins is answered against the project's holes, at
preview time, which is the right place and the right question.

*Caught by driving the page:* `app.js`'s `api()` stringifies the body itself, so
`body: JSON.stringify({...})` sends a JSON **string** and `.get` on a `str` is a
bare 500. `_body(request)` now says "the body looks double-encoded" instead.
**And the helper must sit ABOVE the `@app.post` decorator** — defined between the
decorator and its function, the route binds to the helper, and every call fails
with "Field required: query.request".

*Also caught, in an existing test:* "another account's data is refused" was
passing on a 404 that meant "that project has no data". The test account is an
admin (the invite-only fallback makes one) and an admin may read any project. It
now checks with a plain user against a project that does have data, and asserts
separately that an admin still can.

`scripts/test_data_api.py` is 109 tests, including the full round trip: the paste
imports without raising, its dataset is `ready` and marked as read from a release,
and its new hole appears in the hole list beside the upload's. Browser-verified
with no page errors.

**Still not read: prose.** "returned 845 g/t silver over 3.5 metres from 210.1 m"
yields nothing — it needs a hole id, a from and a to, and a grade column. That is
the same gap ranked third under "Still open" above, and the card says so rather
than failing silently.

## This container's corpus is REPORTS-ONLY unless the drill bank is synced (2026-10-26)

**Read this before claiming MMP holds nothing for a property.** I told Jordan
"there is no public Langis data in the corpus", having checked `assemble()` here.
There is: `langis-brixton-metals`, Brixton Metals, 125 holes, 179 intervals, **10
sources, every one a news release with a URL** — and its page has been committed
since the 2026-10-25 nightly build.

The cause: `data/keep/drillbank.sqlite` is **gitignored** and synced from
Closeology at build time, so a fresh container has `load_news()` returning **0
holes**. Every project whose drilling comes from releases is simply absent —
673 projects here against **758** once the bank is in place. Any measurement run
without it is over reports only, and any statement of the form "MMP has nothing
for X" is unsound.

Fix it before measuring. `closeology_sync` lists files through the **GitHub API**,
which this container's proxy refuses with 403 — but `git clone` works:

```bash
git clone --depth 1 https://github.com/jaydeepdive/closeology.git ~/closeology
cd ~/mmp && CLOSEOLOGY_REPO=$HOME/closeology PYTHONPATH=src \
  python3 -m minemodelingpro.closeology_sync      # places drillbank.sqlite
```

(759 MB clone, 21 MB drill bank, ~1 minute.) The corpus sweeps earlier in this
file were run reports-only; that is the right population for filed-statement
scoring, which comes from reports — but it is not the whole gallery.

## Every public model page was black (2026-10-26)

Jordan: "what is going on with the public modeling. its just black."

One line. A model page is a **baked artifact** — its shell is whatever the
nightly build wrote that day — while `/models/viewer.js` is served from the
package and is this deployment's **current** code. The deposit-shape layer added
`L-body`; pages baked before it have no such element; and

    $("L-body").onchange = fn

on a null is a TypeError thrown at **module level**. The renderer stopped before
it sized the canvas: canvas 300x150, every panel dead, the whole page black. On
every page in the gallery, over one optional toggle.

This file already stated the rule — *"every new panel lookup guards on a null
element"* — and I did not follow it. `ctl(id)` makes it structural now: the
element, or a sink that swallows writes and reads back empty. **19 sites across
9 controls** an older shell can lack go through it (`L-body`, `L-zlabels`,
`body-op`, `body-op-v`, `body-note`, `checknote`, `iv-n`, `ivnote`, `zone-n`,
`zones`), and the audit that found them — ids viewer.js writes to, minus ids a
deployed page has — now returns nothing.

**`scripts/test_viewer_render.py` is the guard.** It renders real committed pages
AND one stripped of every optional control, against the renderer as it stands,
and fails on a page error or a canvas still at its default 300x150. Verified to
catch this exact bug: with the guard removed, three of three real pages fail with
the original message. It skips cleanly where playwright is absent.

**The general shape of this failure will recur**, because the renderer is live
and the pages are not. Anything the renderer touches that a page might not have
goes through `ctl()`.

*Also worth knowing:* `/models/*` is gated unless `MMP_PUBLIC_GALLERY=1`
(`PUBLIC_GALLERY` in server.py, default off), so a signed-out visitor to a model
page is redirected to sign-in. That is a deliberate setting, not a bug — but it
means "the public gallery" on minemodelingpro.com is not public today.

## Where an added source came from (2026-10-26)

Jordan: "i want to be able to provide the source url."

A public model credits the release it was built from — Langis lists ten, each
with its link. An added source now does the same: the Add a source card takes a
link beside the text, `build_dataset(source_url=...)` carries it onto the
dataset, and `projects.assemble` prefers it over `_filing_url`, so it appears in
the Sources panel as a link like any news release. A dataset read through
`release_text` is also labelled `source_kind="news release"` rather than
"imported data", so it reads as what it is.

**Fetching the URL was considered and is not worth building:** globenewswire
returns **403** to an automated request, and that is where these releases live.
The card says so — the link is the attribution, not the input.
`_clean_url` accepts http(s) only (`javascript:` and `ftp:` are refused, tested).

## Connecting a public model to a project that already exists (2026-10-26)

Jordan: "i still cant connect another model to it" / "i need to be able to add a
project after the initial one has been created."

Two separate reasons it could not work.

**1. There was no control.** `attach_to` could only be set on the dashboard when
the project was CREATED; the project page merely printed "built on X". A project
that turned out to have a public counterpart could never be joined to it.

**2. And it would have died if there had been one.** Finding one public project
meant `PROJ.assemble()`: the whole drill bank (**643 MB**) plus every extracted
report (**516 MB**, 599,838 intervals as dicts), 758 projects materialised —
**1,298 MB peak, 127 s**, on a modeler that has **1,048 MB**. The kernel would
have stopped the build, which from the page looks like nothing happening.

`projects.published_sources(slug)` reads the published page's own model JSON,
which already lists every source with its id, and `assemble_slug(slug)` loads
**only those releases and reports** — `load_news(release_ids=...)` filters in the
SQL, `load_reports(only=...)` reads a handful of files. Same answer:

      assemble() + find the slug     1,298 MB    127 s
      assemble_slug(slug)               35 MB      0.0 s

End to end on a real project: 220 holes of the client's own upload + the 125
public Langis holes = **345 holes, 39,828 intervals, 6,023 blocks, 3 s, 177 MB
peak**. Merged on normalised hole id, so a hole both sides have is one hole.

**A slug with no published page is refused** (`_attachable_or_400`). Stored
silently it would attach to nothing, the build would use only the client's own
data, and it would look like it had worked. `GET /api/public/attachable` lists
what can be picked; the project page has a search box, a picker, Connect and
Disconnect, and either queues the rebuild or says to press Rebuild model.

*Two bugs worth keeping in mind, both found by the tests:*

- **A report id carries whichever catalogue's prefix it came from** — `mtp:` for
  the partner catalogue, `ni43101:` for the SEDAR archive. Filtering on
  `ni43101:` dropped every report source silently, so a report-built project
  attached to nothing. The split is "news, or not". And the FILE is the id with
  the colon doubled into underscores (`mtp:0017c…` -> `mtp__0017c….json`), so
  matching on the bare hex finds nothing at all.
- **`ru_maxrss` is a high-water mark that a forked child INHERITS.** Measuring a
  subprocess's memory from a parent that had already read the drill bank reported
  1,160 MB for a call that uses 35. Measure in a fresh process, spawned *before*
  anything in the test balloons — `scripts/test_attach.py` does the probe first,
  on purpose, and says why.

## Two sources spell a hole two ways (2026-10-26)

**Correct the record.** This file said `holeid.key` joins `DDH-26-001` and
`ddh26001`. It does not, and never did:

      key("DDH-26-001") -> "DDH-26-1"        key("ddh26001") -> "DDH-26001"

`key` tokenises letters and digit runs, so a punctuated id is three tokens and an
unpunctuated one is two. They can never meet. Every cross-source join that
depended on that line was silently missing the holes written the other way.

`holeid.loose` strips separators (`LM-26-003` and `LM26003` both -> `LM26003`)
and `holeid.keyset` carries BOTH rules, because neither does both: `key` joins
across leading zeros, `loose` joins across missing separators. Two holes are the
same when their keysets intersect (`holeid.same`). The cost, stated rather than
hidden and pinned in a test: `LM-1-23` and `LM-12-3` both loosen to `LM123` and
collide. Both spellings have to be wrong in the same way for it to bite.

## Merging a public model into a client's project, on the client's terms (2026-10-26)

Jordan: "data uploaded from the private source should take precedence. but if
there is collar details but not assay details, then we need to defer to data
from the other sources."

      collar      the client's, always
      assays      per hole: the client's if the client assayed that hole at all;
                  otherwise the other source's, for that hole only
      a hole only the public source has: both

`worker._fold_public` is that rule. What it replaced simply appended **every**
public interval, which **double-counts every hole both sides assayed** — the same
metre of core twice, from two sources, in one estimate — and compared hole ids
RAW, so `LM-26-101` and `LM26101` came in as two holes standing in the same place.

The gap it exists to fill is real and large on a client database: a collar table
of ~603 holes with assays on ~456 of them leaves ~147 holes positioned and
ungraded, and those are exactly the holes a public release or a filed report can
supply.

**The build log says what the merge did**, because a merge that silently adds
nothing — no hole ids matched — looks exactly like one that worked:

      from langis-brixton-metals: 1 collar(s) this project did not have;
      2 hole(s) had a collar here and no assays, and took grades from it
      (LM-26-002, LM26003…); 1 hole(s) are assayed in both — your own assays
      were used and the public ones ignored; 4 interval(s) added

`scripts/test_merge.py` holds 23 checks on a fixture with one hole assayed both
sides, one collar-only, one spelled without separators, and one only the public
source has. *An earlier version of that test asserted the opposite for the
third* — it confused "the same hole" with "the same hole, already assayed". The
rule is about whether the CLIENT has grades there, not about whose hole it is.

## The rock's orientation, not the drill pattern's (2026-10-26)

Jordan: "i want the GEOLOGY to be modeled. i want the system to be able to
visualize veins and orebodies."

The first thing a vein needs is its attitude, and MMP had the parameters without
ever filling them. `dip`, `dip_direction` and `plunge` orient the wireframe and
stretch the search along strike and down dip (`model3d.frame_from_trend`) — and
nothing ever set them from a report, so a vein was oriented by the principal axes
of the **drill pattern**, which is the orientation of the drilling, not the rock.

`extent.attitude(pages_text)` reads it out of the words: "dipping 75° to the
north", "dips at approximately 62 degrees", "dip direction of 085". Compass words
become azimuths; a qualitative statement stands in when no number is given
("steeply dipping" -> 70, "flat-lying" -> 10) and is **flagged as a word, not a
measurement** — those do NOT become parameters, only the numbers do.
`drill_tables` stores it as `attitude` and `_with_attitude` carries a numeric dip
into `model_params`, where `_report_params` already picks it up. EXTRACTOR dt20.

**The trap, and it is a sharp one.** `extent.stated`'s "dip" is the down-dip
EXTENT in metres, bounds 20–2,500 m — a different quantity wearing the same word.
Conflating them reads "7,710 ft down dip and 2,707 ft along strike" as a
7,710-degree dip. (I briefly believed `stated` was broken for exactly this reason
and nearly "fixed" a module that was right; reading it settled it.) Four checks in
`scripts/test_attitude.py` pin that a down-dip length never yields an angle, and
one pins that a sentence carrying both gives the angle to `attitude` and the
length to `stated`.

Measured on the prose snippets stored in the corpus's own extent blocks (3,427
reports, a keyhole — only the few sentences around each dimension, because the
full report text cache is not in this container): **271 dips** (median 70°, every
one inside 0–90) and **119 dip directions**. Against full report text it will be
far higher; Item 7 of nearly every report states an attitude.

### What this does NOT do yet

Geophysics is not read at all. Reports state IP chargeability, magnetics and EM
conductors mostly as FIGURES — raster maps and sections — which no table
extractor reaches. The buildable path, in order: (1) accept a geophysical survey
as an uploaded table (x, y, z or depth, value, method) and render it as its own
layer beside the block model; (2) read anomaly and conductor TABLES out of
reports where they exist as tables; (3) only then consider using it as a soft
constraint on the domain. Do not promise inversion of a published map image.

## A vein that bends, and a bed that folds (2026-10-28)

Jordan: "veins are rarely perfectly straight in any plane. They pinch, swell,
twist and turn" and "we need to improve our modeling on *all* deposit models,
not just veins".

The spine builder existed and **never once fired on real drilling** while
beating a plane easily on synthetic vertical veins. Two arithmetic faults, both
measured, both charging a vein for having a dip.

**1. The spine was a VERTICAL CURTAIN.** `Unrolled`'s across-coordinate was the
horizontal offset from a curtain hung through the spine, so a dipping vein's own
lean counted as a departure from its own surface. On a vein bent through a right
angle at 75 degrees the offset reads 17.9 m, of which **16.7 m is the vein
hanging over as it goes down** and 3.2 m is a real departure; at 60 degrees it is
38.4 m against a true 11.8 m. The fitted lean matches 1/tan(dip) to two
decimals, so it is the dip and nothing else. `Unrolled` now fits that lean and
takes it out, keeps the coordinates invertible (round trip median 0.000 m), and
`normals()` returns the leaning sheet's own normal rather than a horizontal one.

**2. The spine and the plane were compared in different units.** The plane's
residual is measured PERPENDICULAR to it, the spine's HORIZONTALLY across it,
and for a body dipping d those differ by 1/sin(d). So the spine was penalised
for the dip a second time: on a 23-degree body it was recorded as 75% worse than
the plane when it is in fact a third as far out. Both call sites now convert
before comparing, and `test_veins.py` pins the conversion.

With those fixed, three things work that did not.

**`_rejoin` — the facets of one bending vein are put back together.** `sheets`
finds planes, and a vein that bends is not one plane, so it came back as several
— each piece trivially planar, each drawn as its own body, the bend showing as a
gap between two sheets that in the ground are continuous. Measured over 16
drilled vein properties, **4 of the 16 components holding two or more steep
facets were one vein cut up this way** (los-ricos-south 4 facets over 459 m of
strike with 19 m of across-strike spread; el-tigre 3 over 463 m with none); the
other 11 were genuine stockwork and stay apart. The test is NOT attitude
agreement — two facets of a near-vertical vein can report dip directions 144
degrees apart, because the dip direction of a 90-degree body is arbitrary, so
comparing attitudes rejects exactly the cases this is for. Instead the contacts
are pooled, a spine is run through them, and the merge is kept only if every
pooled contact still sits about as close to that one curved sheet as it did to
its own plane. El Tigre: **34 facets -> 23 veins**, including a 756 m vein from 4
pieces and a 523 m vein from 8. Lawyers, which the signature calls stockwork,
joins nothing: 15 facets in, 15 out.

- The bar is relative (multiples of the vein's own width) AND absolute
  (`ACROSS_WIDTHS` of it), because a relative bar alone lets sloppy facets
  license a sloppy merge: **24 slivers cut from Gaussian noise merged into one
  body** before the absolute guard, since a flexible spine fits noise better
  than a plane does. Pinned in a test.
- Bounded at `REJOIN_MAX` (24) facets with pair results memoised — the pass is
  quadratic per round and fits a frame per test. A component with thirty facets
  is a stockwork, which is the case this declines anyway.

**`Draped` — a flat-lying body is drawn as its own folded horizon.** A
horizontal offset from a bedding-parallel horizon is a distance ALONG it, not
across it, which is why the spine has a dip gate and why a fold was fitted to a
plane however hard it folds. Three of Lawyers' contact groups dip 21.9, 23.3 and
14.8 degrees and every one was refused for being too flat; Langis's veins dip 4,
21 and 32. `Draped` is the mirror construction: plan position along the body,
and the offset VERTICAL. The tilt is fitted as a plane and only the departure
interpolated, so **a tilted bed is reproduced exactly** (max offset 0.000 m —
interpolating the elevations directly would flatten the bed toward its own mean
beyond the last hole, losing the dip where the body is being carried) and a fold
of any shape is captured by the residual. On a bed folded 90 m over 400 m the
plane residual is 23.7 m and the draped 4.2 m. The dip now ROUTES between the
two — spine for steep, drape for flat — instead of one of them refusing the
group. Langis's 43-hole horizon at 2.8 degrees comes through draped, plane
residual 3.1 m -> 1.3 m.

**`BEDDED` — the stratiform styles reach the sheet branch at all.** The branch
was gated on `TABULAR`, and TABULAR means vein-like, so **iron formation,
laterite and sedimentary phosphate** — stratiform by definition, bodies that ARE
a surface with a thickness on it — took the proximity path and were drawn as
blobs with one global frame. `SHEETED = TABULAR + BEDDED` routes them.

### Measured against the filed statements

76 projects with a statement, same projects each arm, three arms
(`MMP_VEINLEAN=off`/`MMP_VEINJOIN=off` restore the old behaviour):

| | median ratio | med abs log err | within 2x | worse than 10x |
|---|---|---|---|---|
| before | 0.810 | 1.098 | 25 | 18 |
| + de-leaned spine | 0.810 | 1.098 | 25 | 18 |
| + facets rejoined | 0.810 | 1.098 | 25 | 18 |

**Identical, no Blue Moon, and one project moved at all** — bandeira-lth
4.332 -> 4.295, closer to its filing. Triangles 316,183 -> 307,920.

**Tonnage-neutral is the expected result and not the point.** What changed is
the SHAPE: a 756 m vein instead of four disconnected sheets is the same rock
described correctly, and tonnage cannot see that. Spot-checked against shipping
code, every project that moved moved toward its filing, with large triangle
reductions at essentially unchanged tonnage — the same body as continuous sheets
rather than fragments, which is a payload win too:

      bandeira-lth   (pegmatite) 4.332 -> 4.295   tris  3,221 ->    334
      beatons-creek  (orogenic)  0.863 -> 0.874   tris  9,042 ->  5,218
      akie           (sedex)     1.485 -> 1.479   tris  4,233 ->  4,213
      cassiar        (vein)      2.446 -> 2.430   tris 40,364 -> 17,584
      el-tigre       (vein)   2319.3   -> 2316.5  tris 26,664 -> 21,426

Bedded styles on their own population (7 with a statement,
`MMP_VEINBED=off` + `MMP_VEINDRAPE=off` is the control):

| | median ratio | med abs log err | within 2x |
|---|---|---|---|
| before | 0.550 | 1.273 | 2/7 |
| bedded | **0.643** | 1.273 | 2/7 |

Adumbi 0.550 -> 0.654, B-Gin-Lamarche 2.555 -> 2.534 with **two draped horizons
and FEWER triangles** (9,822 -> 8,228), Alliance's body restored from 2
triangles to 16. Nothing moved the wrong way. MODEL_VERSION 22.

The viewer's vein chips now say which description was used — "folded",
"curved", "N stretches joined" — because a vein followed round its bend is a
different claim from one flattened onto a plane, and a reader should be able to
tell.

### Tested and NOT shipped: a search frame that varies through the deposit

This is the "trend that warps the interpolation rather than only stretching the
search" named as a direction to borrow from Leapfrog, and the first half of it
checks out. `implicit.trend()` reads a frame per neighbourhood off the
mineralised samples, and measured on 14 drilled properties the local
across-body direction sits a **median of 50 to 71 degrees** off the global one —
porphyry 68, bulk 71, orogenic 66, skarn 60, vein 50 — with the local
neighbourhoods themselves tightly planar (third singular value 0 to 3 per cent
of the first), so the orientation is well determined locally and genuinely
different from place to place. One global ellipsoid really is searching ACROSS
the body in one half of a deposit and ALONG it in the other.

**It makes no difference to the surface, and that is the finding.** On a thick
folded body — 60 m between walls, folded +-140 m, drilled on a grid, which is
what the non-tabular styles look like — the built surface sits this far from the
true margin:

      trend off, walls inferred   median 1.07 m   p90 8.17 m
      trend on,  walls inferred   median 1.05 m   p90 8.93 m
      trend off, walls stated     median 1.30 m   p90 8.07 m
      trend on,  walls stated     median 1.13 m   p90 8.92 m

All four agree. A signed-DISTANCE field barely cares which way the search points
because the values it interpolates are **already geometric**; the frame's
orientation matters to a GRADE estimate, where the value really does vary along
the structure. `model3d.estimate_blocks` is where a trend would pay, and that is
the tonnage path, so it needs its own corpus run before it goes near a default.

Two things were tried on the way and are kept behind flags with their
measurements, so neither gets re-derived from scratch:

- **`MMP_TREND=on`** — the varying frame above. Also worth knowing: given the
  CORRECT frame, the old estimator got *worse*, which is informative. Inverse
  distance cannot extrapolate past the range of its own data, so on the outward
  side of a wall every constraint in reach is ore (negative) or contact (zero)
  and the field has nothing positive to cross. What placed the wall was far
  barren samples being pulled in by a frame that does NOT suppress the
  across-body direction — a node 20 m outside the wall had 3 barren samples
  among its nearest sixteen globally and **none** locally, so the field stayed
  negative out to 25 m and the surface drew itself 15.7 m off its contacts.
- **`MMP_WALLSIDE=on`** — offset constraints a short step beyond each logged
  wall, positive, which is how implicit modelling states a contact whose sense
  it knows. It fixes the above in principle and buys nothing measurable (table
  above). On a vein it cannot help at all: **a 4.8 m vein against a 6 m
  smoothing length is below the lattice's resolution** whatever constraints it
  is given, which is why a vein goes through `veins.py` and not through the
  field.
- **`MMP_BARRENBOUND=on`** — the barren drilling bounding the body
  geometrically (`F >= -distance to nearest barren sample`) rather than by
  interpolation weight. Correct and only ever subtracts, so it needs its own
  tonnage run before it ships.

**The general lesson, and it cost most of a day: when two residuals are
compared, check they are the same KIND of distance.** Perpendicular against
horizontal, and horizontal against vertical, are the two mistakes here, and
each one hid a working mechanism behind a number that said it did not work.

## A vein's thickness is not a number (2026-10-29)

Jordan: "thickness is not a constant number when it comes to geology. these
things pinch, swell, twist, turn, get narrow then wider. sometimes one side of
deposit is pinching while the other is swelling ... im certain you are measuring
thicknesses incorrectly on some of these."

He was right, and the evidence was sitting in the model's own output:

      avino-asm    core width   min 3.0   median 3.0   max 3.0   (n=9)
      doc-hans     core width   min 0.3   median 2.1   max 9.3   (n=22)

Nine intercepts of a vein at EXACTLY 3.00 m. No vein does that. It is the cap.

`domain._vein` passed `max_thick = float(thickness) * 3`, where `thickness` is
`true_width_m` — one number, out of the report's prose. Avino's report says
"1 to 3 m true width"; Avino's core measures **3.00 to 13.20 m** with a
coefficient of variation of 0.48. The prose and the rock disagree fourfold, the
code believed the prose, and **all eighteen intercepts were pinned to 3.00 m.**

A ceiling can only ever remove swells, never pinches, so the error is
one-directional: every body comes out narrower than its own drilling, and a
vein that fattens at depth or along strike is drawn flat. And it is luck of the
draw which project it hits — Doc-Hans lost 1 intercept of 34 because its cap
happened to sit above its widths; Cruz de Plata lost 23 of 144, including 10 of
one body's 22.

The ceiling still has a real job. Cruz de Plata's widest "true widths" are
140.85 m and 152.05 m against a 25 m median — a hole drilled down the dip of a
vein measures core, not thickness. So `veins._width_cap` does that job from the
drilling's own distribution instead of from one number:

- a robust ceiling, 2.5x the median of the measured widths, floored at the
  upper quartile so a vein whose widths are tightly grouped is not trimmed at
  all;
- `true_width_m` may RAISE it — a report describing a wider body than this hole
  saw is evidence — and may never lower it below what was measured;
- and the guard that is the whole point: a ceiling that would clamp more than
  one intercept, or more than 10% of them, is describing the vein rather than
  its outliers, so it is refused and nothing is clamped. **Counting intercepts
  and not only their share is what makes a small body work** — nine intercepts
  with one bad hole puts 11% above any sane ceiling, so a share-only rule gives
  up and keeps the artefact.

Measured on the three projects that found it:

      avino-asm        3.0 / 3.0 / 3.0   ->   3.0 /  6.5 / 13.2   (nothing trimmed)
      doc-hans         0.3 / 2.1 / 9.3   ->   0.3 /  2.1 / 13.3   (the swell survives)
      cruz-de-plata    0.3 /23.3 /36.0   ->   trims the 152 m hole, keeps the rest

`MMP_VEINCAP=prose` restores the old rule. Seven checks in `test_veins.py` pin
the three cases that matter: a vein that swells fourfold keeps every intercept,
a hole down the dip is still rejected, and a vein that doubles along its length
is left alone.

**Measured on 68 projects with a filed statement, same projects each arm, and
it is the first real accuracy gain in a long run of neutral results:**

| | median ratio | med abs log err | within 2x | worse than 10x |
|---|---|---|---|---|
| before (prose cap) | 0.879 | 1.000 | 24 | 15 |
| **measured thickness** | **0.905** | **0.910** | 25 | 16 |
| and bounded to the body | 0.708 | 0.995 | **29** | 15 |

The thickness fix moves the median toward its filing AND tightens the symmetric
error by 9% — both, which is what distinguishes an accuracy gain from a bias
knob. Nothing in the sample moved away from its filing: aurmac 0.992 -> 1.002,
cruz-de-plata 0.899 -> 0.958, beatons-creek 0.874 -> 0.925, and the flat ones
are the projects whose cap never bit. Bodies get thicker where the core says so
(triangles 262,313 -> 290,116).

### The block model and the wireframe are not the same body

Found while chasing the same question, and it is the larger fault. Bounding
blocks to the cells the wireframe itself occupies:

      avino-asm    291,695 blocks  ->  47,328     6.2x smaller
      doc-hans     176,499 blocks  ->  19,473     9.1x smaller

A block joins the model by being within `max_gap` of a composite in the
stretched frame. The body is never consulted, because of a policy stated in
`estimate_blocks`: *"The skeleton ADDS reach; it must never take any away."*
That was right when it was written — the skeleton was then a handful of
intercept centroids and seeding from it shrank every model (error 0.54 -> 0.11,
recorded in the comment). It is wrong now that the domain is a real surface
built from logged walls with an interpolated thickness. So **the wireframe on
screen and the tonnage underneath it have never been the same body**, which is
why toggling the shape layer never explained the numbers.

`MMP_BODYBOUND=on` bounds them, as exact membership of the body's own block
cells (`model3d.body_cells`) rather than as a distance — a distance test cannot
do it, because any tolerance loose enough to keep a body's interior blocks is
loose enough to admit blocks well outside it: bounding a 3 m vein that way left
it 56 m thick, the tolerance it needed ALONG the body having become its
tolerance ACROSS it.

**ON BY DEFAULT** (`MMP_BODYBOUND=off` restores), and the reason took one more
measurement than expected. Over all 68 scored projects it looks like a bias
trade — five more inside 2x and a worse symmetric error. Scored on the
population where the comparison means anything, it is not close:

| 34 projects, filing and drilling describe the same rock | median | med abs log err | within 1.5x | 2x | >10x |
|---|---|---|---|---|---|
| before | 1.019 | 0.783 | 12 | 16 | 4 |
| **bounded to the body** | 0.934 | **0.618** | **14** | **18** | 4 |

A **21% cut in symmetric error** and no project pushed past 10x. The
all-projects table is diluted by the 39 that are set aside for comparability —
21 "resource published without its drilling", 18 "filing covers part of what we
model" — and averaging those in hides the result. **Score a geometry change on
the comparable population or measure nothing.**

### Tested and NOT shipped: a longer reach for the sheet, with the bound on

The reasoning was good and the corpus agreed, and it is still wrong. With the
blocks bounded, the model IS the wireframe, so the bounded model's shortfall is
at its edges — the sheet stops at `reach x 0.25`, about 15 m on a 60 m reach,
against a filing that carries its own wireframe half a drill spacing or more.
And the Blue Moon warning (121x) was measured on the ESTIMATOR's envelope,
which grows as a ball in every direction; a body bounded to its own sheet can
only grow along the sheet. So the knob that was reckless alone should be safe
in company.

On the comparable 34 it measured as the biggest gain of the lot — a full reach
gave a median |log error| of **0.545** against 0.618 bounded-at-0.25 and 0.783
before, with 16 inside 1.5x against 12 — and Blue Moon itself came out at 5.33,
BELOW its 6.78 baseline.

**`test_veins.py` refused it.** Two veins with barren ground between them, and
anything above 0.25 of the reach puts 930 lattice points in the middle of that
ground: the SHEETS bridge. The block bound cannot save that, because the blocks
are bounded TO the sheet — if the sheet crosses barren rock the blocks follow
it across. The extra tonnage the corpus rewarded was partly borrowed from
between the veins, which is the exact failure the zone split exists to prevent.
0.4 of the reach already fails; only 0.25 passes.

**This is the counterpart to every "shipped on the mechanism" entry in this
file.** A change that scores better by doing something indefensible is refused
on the same grounds as a change that scores neutral while fixing something
indefensible is accepted. What would work is an extrapolation bounded by the
distance to the NEXT body — a sheet at the edge of a property runs on, a sheet
facing its neighbour stops — and `MMP_VEINEXTRAP` is there to measure it.

Three ways this fix was wrong before it was right, all of them silent:

- **Bounding to a body that has no surface.** A lens one or two holes have seen
  comes back as the intercepts themselves, so bounding to its cells confines
  the model to the drill holes: Desmaraisville 1.070 -> 0.013, Bama Star
  0.603 -> 0.192. The bound now uses only the parts of the domain that are a
  surface, and only judges a block whose own nearest composite sits inside one.
- **A distance test instead of cell membership.** Any tolerance loose enough to
  keep a body's interior blocks is loose enough to admit blocks well outside
  it; a 3 m vein bounded that way came out 56 m thick, the tolerance it needed
  ALONG the body having become its tolerance ACROSS it.
- **Reading `_mesh` after `_keep_mesh` popped it.** `_keep_mesh` pops `_mesh`,
  `_thick`, `_contacts` and the rest out of the info dict. Reading it afterwards
  marked every body as surfaceless, so the bound silently never fired — and an
  arm that never fires looks exactly like an arm that changes nothing. **Capture
  anything you need from a wireframe's info dict BEFORE `_keep_mesh` sees it.**

### Measuring a deposit's shape: two traps, both fallen into

Both of these produced confident numbers that did not survive checking, and
both are easy to fall into again.

**A property is not a lens.** `_coverage` compares the whole project's block
model against `extent.volume`, which is strike x down-dip x true width — "an
upper bound on ONE lens", as its own docstring says. On a corpus where 71 of 79
models carry more than one zone that comparison is meaningless, and it duly
reported a model **690x** the volume its report describes. That is why the
correlation CLAUDE.md once quoted at +0.91 and later at -0.17 has been
correlating against noise, and why this check has always been "reported, never
applied".

**An across-axis through a property sums its veins.** Measuring thickness as
volume over footprint on the whole model gave Avino 74 m and Doc-Hans 186 m
against 3.0 m and 2.1 m cores, and the profile looked like one continuous
hump — so I reported a 2.1 m vein drawn as a 186 m slab. Split into connected
pieces, the wireframe's own bodies are 4.4 to 8.7 m (Avino, 12 of them) and 1.8
to 8.2 m (Doc-Hans, 18 of them). The bodies were about right; the measurement
was summing twelve veins spread over 60 m of across-strike ground. **Cut a
deposit into its connected bodies BEFORE measuring any dimension of it**, or
the number describes the property's scatter rather than the rock.

## Structural controls: built, measured, and NOT wired in (2026-11-02)

Jordan: "we need to ensure we are properly mapping major fault splays, bends
and relay zones, places where east-west deformation corridors cross other
faults, fold hinges, contacts between rocks of differing strength, and areas
with a high density of fractures."

`src/minemodelingpro/structure.py` finds five of those from the body geometry
the vein work left behind, and `scripts/test_structure.py` holds 20 checks on
it — a straight vein yields no bend, two bodies a kilometre apart in depth are
not a relay, a plane-dipping horizon has no hinge, a shale against a siltstone
is not a competency contact.

- **bends** — a change of trend along a body's own trace, measured over an ARM
  that scales with the body (a seventh of the trace). Adjacent-bin angles miss
  a 50-degree bend entirely, because the trace has to be smoothed (an
  unsmoothed trace reports the sampling's wobble as geology) and smoothing
  spreads the turn across several segments: the same bend reads 0, then 24,
  then 36 degrees as the arm grows.
- **hinges** — the same construction in section. The fold closes along the plan
  direction in which the ELEVATION varies most, which is not the body's second
  plan axis: a horizon folded along its own long axis has no elevation change
  across that axis, and looking there finds a textbook arch perfectly flat.
- **splays, relays, intersections** — relations between two bodies: strikes
  converging with ends approaching; sub-parallel and overlapping along strike
  while standing apart across it; crossing at a high angle. Depth has to
  overlap or a plan-view coincidence is read as a relation.
- **corridors** — trends shared by three or more bodies, and where two trends
  cross. Inferred from the BODIES because the geophysics cannot be read: 93
  projects mention surveys and every mention is prose with a method and a page
  number, no coordinates.
- Capped at the 40 largest bodies (`PAIR_MAX`), because the pairwise tests are
  quadratic and Alamos comes back with 239 bodies — 30,000 candidate relations
  is not a structural map, it is a fragmented model.

### The measurement, and it is a flat negative

The easy half of this feature is drawing a circle where two veins cross. The
half that decides whether it belongs is whether the grade is actually there,
and the naive test is rigged — sites sit on the bodies and so do the
composites, so "ore is near a site" is true of any point on a vein. So every
site is compared against DECOYS drawn at random positions on the same traces.

LIFT = the share of a project's top-decile composites within R of a site, over
the share of ALL its composites within R. 43 projects, four radii:

| radius | real sites | decoys | real beats its own decoy | sign test |
|---|---|---|---|---|
| 40 m | 1.00 | 0.96 | 17/31 | p=0.36 |
| 80 m | 1.10 | 0.99 | 16/36 | p=0.80 |
| 150 m | 1.04 | 1.03 | 21/39 | p=0.38 |
| 300 m | 1.03 | 1.02 | 9/25 | p=0.95 |

**Nothing, at any scale.** A separate run on mean grade rather than top-decile
lift agreed: real 1.010 against decoy 1.062, real winning 23 of 54 (43%),
p=0.89. By kind at 150 m, relay 1.20 and splay 1.13 are nominally above one and
their decoys are too.

**And the reason is structural, not statistical.** MMP's bodies are defined by
the drilling, and the drilling was aimed at the grade — so the geometry is
DOWNSTREAM of where ore was already found. A bend in a vein whose shape was
drawn from ore intercepts is not independent evidence of a dilational site; it
is a reflection of where the holes went. It cannot say where to drill next
because it already contains where people drilled.

So this does not drive the model or the targets. It is kept because it is
correct, tested, and ready for the input that would make it work, and because
the next person should not rebuild it to find the same thing.

### What the two that could NOT be built would need

- **Contacts between rocks of differing strength.** `competency_contacts` and a
  `COMPETENCE` ranking are written and tested (a granite against a shale is a
  contact; a shale against a siltstone is not), and they return nothing on the
  public corpus by construction: **0 of 758 projects carry any logged
  lithology.** `rock_units` arrives only with an uploaded drill database, so
  this fires the moment a client uploads logged geology — and that is the one
  piece of structural evidence here that is independent of the assays.
- **Fracture density.** Needs RQD or fracture counts. Even a client's assay
  table rarely carries them; they belong to a geotech log.

The honest path to what was asked is an INPUT, not an inference: accept mapped
structure the way `domain_units` accepts logged geology — a fault trace, a
lithology log, a geophysical grid with coordinates — and measure against that.
Inferring structure from the orebody will keep returning this same null,
however good the geometry gets.

## Why the site keeps answering 503 (2026-11-06)

Jordan, on a 503 at /app/: "Why does this keep happening."

Not a crash. **Every deployment of this app is an outage, and it deploys three
or four times a day.** `.do/app.yaml` already said the first half, in a comment
I wrote on 2026-10-27 and then stopped reading:

> There is ONE instance, so a deployment replaces it: until the new container
> passes a health check there is nothing for the edge to route to, and the
> whole site answers 503 for the length of this delay.

`initial_delay_seconds` was 15, which is not a timeout but a FLOOR: the probe is
not attempted before then, so every deployment was at least fifteen seconds of
503 however fast the app came up (it starts degraded and serves the gallery
without a database, so it is ready in about two). And the trigger was wide:

      commits in 14 days touching Dockerfile|studio|src|site|.do    50
      of those, site/ only                                           2

So the driver was not the nightly gallery build — **it was ordinary code
pushes, mine, at three or four a day**, each buying a fifteen-second window in
which anyone reloading the site gets a 503. Over a fortnight that is a dozen
minutes of hard downtime scattered unpredictably through the day, which is
exactly what being hit by it repeatedly looks like.

Three changes, none of which costs anything:

- **The floor, 15 s -> 3 s.** Safe in the other direction: a slow start now
  costs a failed probe rather than a failed deployment, because
  `failure_threshold` (5) x `period_seconds` (20) still allows a hundred
  seconds to come up.
- **`site/**` and the `workflow_run` on `mmp-daily-build` dropped from
  `do-deploy.yml`.** The gallery does not need a restart to publish:
  `studio/sitesync.py` mirrors `site/` from the GitHub tarball to Spaces in the
  WORKER (`mirror()`, 600 s) and the WEB pulls it (`pull()`, 180 s) and serves
  it over the baked copy when it is fresher — so a nightly build reaches the
  live site in about thirteen minutes with no deployment at all. The daily
  build commits only `site/` and the shards under `data/keep/`, so that trigger
  was one guaranteed outage a day to publish content already arriving on its
  own. `autodeploy.py` has treated these paths as content-only since it was
  written; the workflow simply never agreed with it.
- **And fewer pushes.** Three deploys a day is a choice, not a fact. Batch
  unrelated commits rather than pushing each one.

### `.do/app.yaml` is a reference copy, so a fix in it changes nothing

This is the trap that nearly made the above pointless. The live spec is in the
DO console and the two have drifted — the file asks `apps-s-1vcpu-2gb` for the
modeler and `/api/health` reports `mem 1048 MB`. Editing the file is a comment,
not a change.

`do-deploy.yml` gains a step that reconciles exactly ONE field: it reads the
LIVE spec, sets the web service's `health_check.initial_delay_seconds` to what
the file says, and puts it back. **It does not apply the file**, because
applying it wholesale would resize the modeler and change the bill. It is
idempotent (acts once, then never again), and `continue-on-error` so it can
never take a deployment down with it.

Six checks in `test_do_deploy.py` run that step's own python against a stand-in
API, including the one that matters: after the reconcile, the modeler's size in
the body that goes back is **exactly what the live spec had**.

*Caught by the existing tests:* they took `steps[0]["run"]`, so putting a step
ahead of the deploy step silently pointed every scenario at the wrong script —
five failures that looked like the deploy logic breaking. **Address a workflow
step by name, never by position.**

## It was never 503 — it was 504, and the cause was the event loop (2026-11-07)

Jordan: "This is still fucking happening. I can't even load a model on my phone."
After the deploy-window fix. **Because that was a different fault.** His
screenshot carries the answer in a red box: the dashboard HTML renders — nav,
"My projects", the New project button — and then **504**. Probing confirmed the
code: `504 504 200 200 200 200 200 200 200 200`.

**503 is no healthy upstream; 504 is a gateway timeout.** The deploy work
(`429d6c9f`) addressed the first and could not touch the second. A 504 means the
container is up and the request was never answered in time.

### The web process has one event loop, and eleven endpoints were blocking it

FastAPI hands a `def` endpoint to a worker thread, where it may block all it
likes. An `async def` endpoint runs **on the loop** — so every millisecond it
spends in Postgres, in scrypt or in object storage is a millisecond in which the
process answers **no other request at all**: not the dashboard, not a static
file, not `/api/health`. The edge waits, gives up, and returns 504.

Eleven handlers and the auth gate were doing exactly that:

      async POST  /api/auth/login              DB + scrypt
      async POST  /api/auth/signup             DB + scrypt
      async POST  /api/auth/password           DB + scrypt
      async POST  /api/invites                 DB
      async POST  /api/projects                DB
      async PATCH /api/projects/{pid}          DB
      async POST  /api/projects/{pid}/publish  DB
      async POST  /api/projects/{pid}/uploads  DB + up to 200 MB to Spaces
      async POST  .../sources/preview          DB + the whole importer
      async POST  .../sources                  DB + storage
      async POST  /api/adopt                   DB
      the `gate` middleware                    a DB round trip on EVERY page
                                               view of every signed-in session

`Depends(require)` was never the problem — FastAPI threads sync dependencies.
The handler bodies were.

**Measured, paired, on a local Postgres with the real app.** `/api/health` is
open, needs no database and runs in the threadpool, so its latency is a clean
reading of whether the loop is free:

| 24 concurrent requests | wall | health latency while it ran |
|---|---|---|
| POST /api/auth/login (async, on the loop) | 0.96 s | idle 3 ms, **max 952 ms** |
| GET /api/projects (sync, threadpool) | 0.03 s | idle 2 ms, max 18 ms |
| **POST /api/auth/login, after the fix** | **0.68 s** | idle 3 ms, **max 70 ms** |

A 13x cut in the worst stall, and the logins got *faster* because they now run
across threads instead of queueing on one loop. And 24 logins is the gentle
case: an upload pushes up to 200 MB to Spaces and a paste preview runs the
importer, both of which held the loop for as long as they took. **That is the
504 — a 40 s import is 40 s in which the whole site answers nothing.**

### The fix

`off_loop = run_in_threadpool`, named for why it exists. An `async def` handler
now awaits the request body and nothing else; the work goes to `off_loop`. The
blocking bodies were extracted as plain sync functions (`_login`, `_upload_record`,
`_preview_source`, …). `upload` keeps its `await f.read()` — reading the parts is
real async I/O — and threads `files().usage()` and every `put`.

### `/api/health` could not see any of this, by design

CLAUDE.md records that health was moved to a snapshot thread so it never touches
the database — right for the question the edge asks, and the reason weeks of
504s went unseen. **It answers 200 in a millisecond while every real request
times out**, so polling it told me the site was fine while Jordan could not load
his dashboard. I repeated that to him more than once. Health being green was a
misleading instrument, not evidence.

So health now reports **loop lag**: an async task sleeps 250 ms and reports how
late it woke. Waking late means the loop was busy with something that should not
have been on it, and a loop busy for seconds *is* the 504. It costs one task and
no I/O, and it is the one number that sees this class.

      "loop_lag_ms": 1.8, "loop_lag_worst_5m_ms": 10.6,
      "loop_lag_worst_ms": 10.6, "loop_lag_worst_at": "2026-11-07T10:38:26+00:00"

Idle 0.4 ms; 2–11 ms under the load that used to stall it ~950 ms. The status
code stays 200 on a busy loop — the edge is asking whether the process is alive,
and it is. The number is there to be read.

### `scripts/test_event_loop.py` — 49 checks, and it guards the class

A static guard, so an endpoint added next year cannot reintroduce this: every
`async def` route handler may await the request body and `off_loop`, and must
touch nothing blocking. **It follows calls**, which matters — the first version
read only the handler's own body, and putting the fault back as
`return _login(b)` sailed straight past it. Verified against all three shapes:

      blocking call inlined in the handler    caught
      moved one call deep (`return _login(b)`) caught
      `F.put` on the loop inside upload        caught
      the gate calling `me()` directly         caught

And it does not trust the name `off_loop`: it runs a blocking call through it and
watches the loop tick (on the loop 404 ms, through off_loop 16 ms), then blocks
the loop for 800 ms and asserts the lag instrument reports it (650 ms).

### Measured and NOT changed: the connection pool

With the work threaded, a loop stall becomes pool contention — 40 anyio threads
over `max_size=4` — so that had to be checked rather than assumed:

      4 concurrent /api/projects   wall 0.02s  p95  13 ms  health max  3 ms
     20                            wall 0.05s  p95  48 ms  health max 34 ms
     40                            wall 0.12s  p95 102 ms  health max 55 ms
     80                            wall 0.18s  p95 162 ms  health max 87 ms

Linear, no cliff, no errors, nothing stalled. The pool is not the bottleneck and
was left alone.

**The lesson, and it is the same one as the duplicate `id` and the vein
residuals: check the instrument before theorising.** I polled health through
every one of these failures and read its 200 as proof the site was well. The
endpoint cannot see this failure and never could, so for weeks "health is green"
meant only that the process was running — which was never in doubt.

MODEL_VERSION unchanged: this alters nothing about what a model contains.

## Quebec's magnetic data, and what the rest of Canada publishes (2026-11-07)

Jordan: "all geophysics and magnetic data is uploaded to quebecs public system.
I need you to pull ALL of that data and structure it in a manner that it can be
used on any deposit or project located in quebec" — then, "review all data
published by other Canadian jurisdictions".

This is the INPUT the structural work needed. `structure.py` measured a flat
null (lift 1.00-1.10 against decoys, p=0.36 to 0.95) and the reason was
structural, not statistical: MMP's bodies are drawn from the drilling and the
drilling chased the grade, so the geometry is downstream of the answer.
Magnetics is independent of MMP's drill holes, so for the first time the
question can be asked honestly.

### The GeoTIFF is a picture. The data is in a format GDAL cannot read.

Geologie Quebec publishes the province-wide compilation twice, and this is the
trap: `Quebec_MAG_TIFF.zip` (3.06 GB) is **3-band uint8 RGB** — a rendered
colour image of the magnetic field, 255/255/255 across the middle of the
province. Anything built on it is a screenshot wearing a raster's clothes. I
downloaded it before checking the band count and dtype, which is the lesson:
**check dtype and band count before downloading three gigabytes, not after.**

The values are in the Geosoft Oasis montaj `.grd`, and GDAL has no Geosoft
driver — only unrelated drivers that claim the `.grd` extension (Golden Software
Surfer, Northwood), which answer "not recognized as being in a supported file
format". So `src/minemodelingpro/geosoft_grid.py` reads the format: a 512-byte
little-endian header (ES, SF, NE, NV, KX, then DE, DV, X0, Y0, ROT, ZBASE,
ZMULT as doubles), data following, vectors stored **south to north** so a
north-up raster needs them reversed, dummies at +-1e32.

Two checks make that safe rather than hopeful, and both are asserted in the
reader and the tests:

- **`512 + ES*NE*NV` must equal the file size exactly** — 2,572,153,632 bytes
  to the byte. That identity pins ES, NE and NV together; misread one and it
  breaks.
- **the georeferencing must reproduce the ministry's own rendered GeoTIFF
  bounds**, and it does to the metre: (-877012.5, 13462.5, 829987.5, 2132437.5)
  against the published (-877012, 13462, 829989, 2132436).

      ES=4  SF=2 (IEEE float)  NE=22,760  NV=28,253  75 m  EPSG:32198
      643M cells, 1,707 x 2,119 km, 31.8% of the province surveyed

### Four products, as COGs

residual total field, first vertical derivative, analytic signal, tilt
derivative — the ministry's own MAGMAP output rather than my recomputation, so
there is no question of whether my analytic signal matches theirs.
`scripts/qc_mag_to_cog.py` converts each in about 50 seconds:

      qc_mag_residual.tif          741 MB   -29196.2 to 58957.9 nT
      qc_mag_dv1.tif               837 MB     -219.2 to   363.0
      qc_mag_analytic_signal.tif   783 MB        0.0 to   363.5
      qc_mag_tilt.tif              823 MB       -1.6 to     1.6

A COG because a project is a few kilometres across, the grid is a province, and
the modeller has a gigabyte: **five 3 km windows read in 0.08 s** out of 643
million cells. The province is never loaded.

**Three independent correctness checks, all passing**, chosen because a
byte-order or type error breaks them:

- an analytic signal is a magnitude and is never negative — min 0.0;
- a tilt derivative is an arctangent and cannot leave +-pi/2 — max |tilt| 1.55;
- and the geological one: **Lac Tio, the largest ilmenite deposit on earth,
  must be the strongest anomaly.** It is, by an order of magnitude.

      Lac Tio 9,948 nT   Casa Berardi 659   Renard 350   Eleonore 286
      (magnetic relief over a 3 km window)

A grid read with its rows flipped or its axes swapped puts that signal
somewhere else, so this is a real regression test and not a victory lap.
`scripts/test_geosoft_grid.py` is 27 checks; the province-wide ones skip
cleanly where the COGs are absent.

### The licence is unresolved, and that is the blocker

**Availability is not the constraint; commercial redistribution is.** Studio is
a paid product and the gallery is on the public internet.

- The **vector** geophysics (EM anomaly picks) on Donnees Quebec is explicitly
  **CC BY 4.0**. Clear.
- The **magnetic rasters** state **no licence at all** — not on the download
  directory, not in the readme. The same host carries
  `documents/sigeom/Licence.pdf`, an end-use licence limiting use to the
  licensee's own premises, forbidding transfer to third parties, permitting
  intranet/extranet but not the public internet, and requiring **written MERN
  authorisation** for anything else.
- A third-party catalogue lists SIGEOM as CC BY 4.0. That is confirmed for the
  Donnees Quebec vector sets only, and is NOT what the raster directory says.

Downloading and evaluating internally is fine on any reading. Shipping derived
products to clients is not established. The resolution is one written question
to service.mines@mern.gouv.qc.ca. **Do not put these rasters behind a client
feature until that answer is in hand.**

### What the rest of Canada publishes

`data/keep/mmp_geodata_sources.json` — 19 sources, 14 jurisdictions. Each entry
carries `verified`: **`source`** means I read the agency's own page or licence
in this session (6 entries); **`catalogue`** means it came from a third-party
index and the agency's terms have NOT been checked (13 entries). Do not build a
client-facing feature on a `catalogue` entry.

The strategically important finding: **the federal compilation is the right
baseline.** NRCan's national aeromagnetic compilation (700+ surveys since 1947)
is 200 m and 1 km — coarser than Quebec's 75 m — but it covers the whole
country under **Open Government Licence Canada 2.0**, which is unambiguous for
commercial use. So the architecture is federal everywhere, with provincial
high-resolution data as an uplift where licensing permits, rather than a
province-by-province patchwork with a different legal question each time.

**Its download host blocks automated access** (`gdr.agg.nrcan.gc.ca`,
robots-disallowed), so this session cannot fetch it; it needs a manual download
or an alternate mirror.

Two non-geophysical entries are worth as much as the magnetics:

- **BC's assessment-report drillhole database** (GeoFile 2025-11/2026-11) is
  drill holes **with assays**, already extracted and structured — the same
  thing `drill_tables.py` works to recover from PDFs, done.
- **SIGEOM's bedrock geology** is province-wide logged lithology.
  `structure.py`'s competency-contact arm returns nothing because **0 of 758
  projects carry any logged lithology**; this supplies it, and independently of
  the assays.

And one exclusion: the NWT catalogue entry reports **non-commercial use only**,
which would put it out of reach for Studio. Verify before using anything from
there.

### Not done yet

The COGs are in this container, not in Spaces, so the app cannot reach them
yet; there is no viewer layer and no per-project sampling in the model; and
**the question that decides whether any of this earns a place — does the
magnetic signature actually predict where ore is — is not yet measured.** That
measurement gets the same decoy treatment `structure.py` got, because a
magnetic high near a mine proves nothing if magnetic highs are everywhere.

## Magnetics predicts ore — measured, with the confound killed (2026-11-09)

The first positive targeting result in this file. `structure.py` returned a flat
null and the reason was structural: MMP's bodies are drawn from the drilling and
the drilling chased the grade, so the geometry already contained the answer. **A
magnetic survey was flown without reference to where anyone later found ore**,
so for the first time the question can be asked honestly.

44 Québec projects from `models_index.json`, each compared against decoys drawn
from an annulus of nearby **surveyed** ground — surveyed, because otherwise this
measures flight coverage rather than rock. Deciles from 1,008 decoy windows.

| 1.5 km window | deposits | ordinary ground | ratio | beats own decoys | sign p |
|---|---|---|---|---|---|
| residual field relief | 358.8 nT | 108.5 | **3.31x** | 33/40 | 0.0000 |
| analytic signal p90 | 1.312 | 0.320 | **4.10x** | 34/40 | 0.0000 |
| horizontal gradient, median | 0.368 | 0.100 | **3.68x** | 36/40 | 0.0000 |
| tilt edge fraction | 0.120 | 0.118 | 1.01 | 21/40 | 0.875 |

Note the fourth row. "How much contact structure is here" discriminates
**nothing**, while field relief and gradient magnitude discriminate strongly.
A blanket win across every feature would have been the suspicious result.

At a 5 km window the same contrast is 2.2-2.9x — weaker, which is what a signal
local to the deposit should do and not what a regional artefact would do.

### The confound, and the control that killed it

**Deposits get flown at tighter line spacing.** Tighter lines resolve more
short-wavelength signal, and more short-wavelength signal *is* higher relief,
higher analytic signal and higher gradient. That alternative explanation
produces this entire table with no geology in it, so it had to be excluded
rather than acknowledged.

| arm | relief | analytic p90 | gradient |
|---|---|---|---|
| baseline, decoys 6-45 km | 3.10x (p<0.0001) | 3.75x (p<0.0001) | 3.30x (p<0.0001) |
| **control 1** decoys 2-8 km, same survey block | 2.07x (p=0.039) | 2.53x (p=0.039) | 2.26x (p=0.0002) |
| **control 2** low-passed to 450 m | 3.26x (p<0.0001) | **4.21x** (p<0.0001) | 3.30x (p<0.0001) |
| control 1+2 together | 2.14x (p=0.039) | 2.35x (p=0.081, ns) | 1.94x (p=0.017) |

**Control 2 is the decisive one.** Low-passing to 450 m throws away exactly the
wavelengths where a line-spacing difference lives. A resolution artefact would
have died there; the effect instead got *stronger* (4.21x on analytic signal).
It is rock, not flight planning.

Control 1 halves the effect, and that is expected rather than damaging: ground
2-8 km from a deposit is often the same mineralised structure, so those decoys
are partly real deposits and the contrast is diluted on purpose. Under the
hardest arm (both controls at once) the effect is ~2x and holds on relief and
gradient; analytic signal loses significance at n=40.

### What shipped, and the limit of the claim

`src/minemodelingpro/magnetics.py` — `sample(region, lat, lon)` returns the
magnetic signature of a window, `favourability()` returns where that ground sits
in the measured distribution of ordinary ground, 0 to 1. Calibration is baked in
(deciles of the 1,008 decoy windows) so it needs no data file. `MMP_MAG_DIR`
points at the COGs; **a region with no grid, or ground that was never flown,
returns None or `surveyed: False` — never a number it cannot support.**

      Lac Tio (ilmenite)     0.90        Casa Berardi (Au)      0.50
      Éléonore (Au)          0.73        Montréal (no deposit)  0.23
      Renard (kimberlite)    0.60        unsurveyed Laurentides None

**This is a prior over ground, not a drill target, and it is reported as one.**
What was measured is that known deposits sit on magnetically active ground. That
is not the same claim as "the high-scoring spot inside a project is where to put
the next hole" — that is a finer question, at a scale this measurement never
tested, and it needs the drill-hole-level comparison that is the next piece of
work. Do not let a favourability score become a target until that is measured.

`scripts/test_magnetics.py` (27 checks) pins the direction of the effect, that
the score is bounded, and above all that unsurveyed ground gets no score.
`scripts/mag_calibrate.py` rebuilds the calibration.

*Caught while calibrating:* `rasterio.warp.transform` returns `(xs, ys)`, so
naming the result `la, lo` sends every decoy to a mirrored point off the grid
and the ordinary-ground population comes back empty. The crash was an
`IndexError` inside `np.percentile` — four frames from the actual mistake.

### And within a property it is a null (2026-11-09)

The 3.3x result above is between-place: known deposits sit on magnetically
active ground. The drill-targeting question is finer and has to be asked inside
one property, where the belt-scale signal is held constant. It was, and the
answer is no.

Every mineralised segment of each Québec model desurveyed to its real plan
position (an angled hole puts its intercept 100 m+ from the collar, which
matters at 75 m), binned at 150 m, each bin's best grade against that bin's
magnetic features, Spearman **within** each project and only then combined —
25 projects, `scripts/mag_within_project.py`:

| | median rho | positive | sign p |
|---|---|---|---|
| residual field relief | +0.045 | 16/25 | 0.230 |
| analytic signal p90 | -0.008 | 12/25 | 1.000 |
| horizontal gradient | -0.063 | 12/25 | 1.000 |
| *control A* grades shuffled among the same bins | -0.061 | 12/25 | 1.000 |
| *control B* magnetics sampled 400 m off each bin | +0.003 | 13/25 | 1.000 |

**The real arm is indistinguishable from its own null controls.** So the
province-wide compilation discriminates between properties and says nothing
about where to drill inside one.

Three reasons, and the first is sufficient: a 75 m grid flown on 100-300 m
line spacing cannot resolve a target tens of metres across — the information is
not in the data. Second, what the magnetics is seeing is the host (iron
formation, mafic volcanics, alteration) at deposit scale, not the ore shoot
within it. Third, grade truth here exists only where someone drilled, and
drilling already followed the best ground, so the within-property variance is
compressed before the test starts.

**So `favourability()` stays what it says it is: a prior over ground, for
comparing properties.** It must not be presented as a drill target, and the
earlier result does not license that however good it looked.

What would answer the within-property question is higher-resolution data over
the property itself — a company's own ground or drone magnetic survey, which is
typically flown at 25-50 m line spacing and published in technical reports as a
FIGURE. That is the gap the report-image importer exists to close.

## Reading values off a published geophysical figure (2026-11-09)

Jordan: "i also need you to be able to import geomagnetic images etc from
technical reports or news releases. youve avoided this in the past and thats no
longer acceptable."

Correct on both counts. This file previously said *"Do not promise inversion of
a published map image"* and left it there. That was the right caution about the
wrong thing: inverting the **physics** from a picture is not possible, but
**reading the map** is — the figure carries a colour ramp with numeric labels
saying what each colour means, and a coordinate frame saying where each pixel
is. A geologist does it by eye. `src/minemodelingpro/geophys_figure.py` does it
arithmetically.

### Measured, against grids the figures were drawn from

Real Québec magnetic windows rendered as report-style plates, recovered, and
compared cell by cell with the data they came from — `scripts/test_geophys_figure.py`,
10 windows per condition:

| condition | figures read | median error | p90 |
|---|---|---|---|
| clean PNG, viridis | 10/10 | **2.13%** | 17.1% |
| clean PNG, jet | 10/10 | 2.14% | 17.1% |
| clean PNG, turbo | 10/10 | 2.11% | 17.0% |
| clean PNG, plasma | 10/10 | 2.14% | 17.1% |
| vertical legend | 10/10 | 2.11% | 17.9% |
| JPEG 85 | 10/10 | 2.18% | 17.2% |
| JPEG 70, jet | 10/10 | 2.16% | 17.1% |
| JPEG 50 | 10/10 | 2.24% | 18.0% |
| JPEG 30 | 10/10 | 2.41% | **64.4%** |

Error is a share of the legend's own range. **Roughly 2% of range, stable
across four colour maps, both legend orientations, and JPEG down to quality
50.** The p90 near 17% is the honest other half: the worst tenth of cells —
annotation edges, anomaly boundaries, the resampling in the comparison itself —
are far worse than the median, so this is good for reading a field and bad for
reading any single pixel. At JPEG 30 the tail collapses and the figure should
not be used.

### The bug that mattered, and why the first numbers were wrong

The detector kept choosing **a vertical slice through the map** instead of the
legend. A slice of a real magnetic map traverses the same colours in roughly
the same order, so neither smoothness, nor ramp length, nor "how much of the
image does this palette explain" (all of which I tried) can separate them.

What separates them is the physical definition of a colour bar: **it is constant
across its width.** Measured on a real plate, the legend reads `across = 0.000`
and every slice through the map reads 0.55 to 1.56. The original threshold was
6.0, which admitted all of them.

That single number was also the whole of the "JPEG problem". JPEG recovery had
measured **25.3%** error and I had already written a median-blur to fix it;
with the legend correctly located, the same JPEG plate recovers at **1.93%**.
The denoise stayed because it is cheap and right, but it was never the cause —
**a 25% error that looks like codec noise was a detector reading the wrong
rectangle.**

Three other gates earn their place, each pinned by a test:

- **a greyscale legend is refused.** Grey is not injective against black
  annotation and a white page; measured error 45% of range. It returns a
  refusal, not a grid.
- **off-ramp share is measured over the pixels asked for**, not the whole
  image. Measured over the image it is dominated by the page around the panel
  and every correct figure looks unreadable — which is exactly what happened,
  and 0 of 6 good figures were read until it was fixed.
- **fewer than 3 coordinate control points refuses.** A figure with no readable
  frame has no place on the ground, and assuming the image spans some bounding
  box would put a client's anomaly in the wrong township.

### What it does and does not do

`read_figure(img, points=, vrange=, map_box=)` → `Recovered`, with `ok` False
and `why` naming the failed gate. `figures_in_pdf()` pulls the raster plates out
of a report, largest first, because a magnetic plate is the biggest picture on
its page and a logo is not. `find_colour_bar`, `read_bar_labels` (OCR, tesseract)
and `affine_from_points` are separable so a half-readable figure can be driven
manually.

It does not invent a coordinate frame, extrapolate past the legend's range, or
read a greyscale plate. Those refuse. Reading the frame's tick labels by OCR is
implemented but is the weakest link in the chain — on a scanned plate it is
worth passing control points explicitly.

**Why this matters more than it looks:** the within-property magnetic null
above is a resolution limit, not a geological verdict — a 75 m regional grid
cannot resolve a target tens of metres across. A company's own ground or drone
survey over its property is flown at 25-50 m and exists, in public, only as a
figure in its technical report. This is the path to that data.

## A CI failure that was never MMP's (2026-11-13)

Jordan forwarded a GitHub email: `mmp-ceo-sedar: All jobs have failed`, 10m 52s,
3 annotations.

**It had already self-healed.** Run #257 failed; #258 to #264 all passed, at the
usual ~1m 30s. Worth reading the run list before reading the logs — "is this
still happening" is a cheaper question than "why did it happen", and the answer
changes how urgent the second one is.

The cause, at `#step:4:372`:

      E: Failed to fetch .../fonts-ipafont-gothic_00303-23ubuntu1_all.deb
         Temporary failure resolving 'security.ubuntu.com'
      Failed to install browsers
      Error: Installation process exited with code: 100

`playwright install --with-deps chromium` shells out to **apt-get**, so an
Ubuntu mirror having a bad minute takes the job with it. The runner could not
resolve `archive.ubuntu.com`, `security.ubuntu.com` or
`azure.archive.ubuntu.com`; apt retried for ten minutes and exited 100. Nothing
to do with MMP's code, with ceo.ca, or with the collector — which was verified
working in this container the same day: 52 slugs in 9 seconds.

And the packages it died over are **fonts** — ipafont, freefont, unifont,
xfonts-cyrillic, xfonts-scalable — which a headless scrape of a text feed never
renders.

**The fix** splits the browser out of the deps step and lets it survive a bad
mirror: try `--with-deps` three times, and failing that install the browser
alone rather than losing the hour's collection to someone else's DNS. The runner
image already carries most of chromium's shared libraries; the fonts are what
come from apt. A fallback that ITSELF fails still fails the step — verified
across all three paths, because a retry wrapper that swallows a real breakage is
worse than the flake it was added for.

*Also in those annotations, benign and present on the passing runs too:* Node 20
deprecation on `actions/checkout@v4` and `actions/setup-python@v5`, and the
`ubuntu-latest` migration to Ubuntu 26 from 2026-10-19. Neither failed anything;
both are worth doing before they do.

## 602 real drill collars with no map position (2026-11-17)

Jordan, on his own Langis upload: "DO YOU SERIOUSLY HAVE THE FUCKING MODEL WHERE
I HAVE GIVEN YOU EVERY FUCKING DRILL HOLE CONDUCTED AT LANGIS ALONG WITH THE
FUCKING COORDINATES SET AS BEING IN FUCKING BRITISH COLUMBIA."

His coordinates were perfect. The model had no map position at all.

      frame: {"kind": "local", "lat0": null, "lon0": null}
      region: "British Columbia"
      block_source: "typical for deposits in British Columbia (5 reports)"

`region_of` cannot have produced that label — it only runs when holes carry
lat/lon, and these had none. The label came off the attached public project,
whose news releases include Brixton's BC properties, and it then chose the
**block size and density** for an Ontario silver camp from British Columbia
statistics.

### Why a flat property cannot be placed, and the guard that guaranteed it

`infer_utm` matches collar elevations against the terrain each candidate zone
would put them on. Two numbers come back: `mad`, how well the SHAPE of the
ground matches, and `off`, whether it is at the same HEIGHT. The ambiguity guard
compared **only `mad`**. On his 602 collars:

      17N Ontario     mad 1.94   off    2.5 m     <-- the truth
      33N Austria     mad 2.62   off   92.2 m
      threshold = max(2.5 x 1.94, 1.94 + 8) = 9.94   ->  2.62 < 9.94  -> "ambiguous"

Comparing shape alone is pathological on flat ground, because **every flat place
on earth has the same shape**. Langis is 42 m of relief over 3 km. Austria's
elevations were out by ninety-two metres and still counted as an equal rival.

The flat `+8 m` slack made it worse in exactly the wrong direction: the better
the true fit, the more rivals it manufactures. A 1.9 m fit was indistinguishable
from a 9.9 m one.

**The fix:** a rival must be comparable on BOTH numbers. A constant offset is
still forgiven — a GPS z is an ellipsoid height and the geoid is tens of metres
out — so `OFFSET_SLACK_M` is a generous 35 m. Ninety-two is not a rival to two.
The mad slack scales with the fit instead of a flat +8.

      after: infer_utm -> EPSG:26917 (Ontario), 47.5808 N -79.5704 W

`scripts/test_utm_zone.py` (8 checks) pins the real collars resolving to 17N and
landing in Ontario, and pins that the guard still guards — a rival that matches
on shape AND height still forces a refusal rather than a guess. Verified to
catch the regression: with the old rule, 3 of the 8 fail and the real collars
come back REFUSED.

**The lesson is the same one as the vein residuals and the colour bar: when two
things are compared, check that the comparison uses every number that
distinguishes them.** Shape without height is not a place.

### Still open on that model, found in the same pass

- **A shallow population is being modelled as rock.** 101 of 602 holes are under
  20 m, p10 is 3.05 m, the shallowest is 0.18 m, against a median of 161 m and a
  maximum of 501 m. Jordan: "we have seemingly mixed a tailings pile that sits
  on surface with what is contained in rock below the surface." MMP has no
  concept of surface fill, and nothing separates it.
- **The headline is the zero-cut-off number.** 76.39 Mt at 2.65 g/t Ag is the
  whole rock mass; the same model at its 15 g/t cut-off is 4.04 Mt at 31.4 g/t.
  For a narrow vein system the default view answers the wrong question.
- **No scale bar, no depth readout, nothing saying open pit or underground.**

### And the region that chose the parameters was not the region on the page

Found immediately after, on the same project, and it is why fixing the zone did
not on its own fix the model:

      region:       "Ontario"
      block_source: "typical for deposits in British Columbia (5 reports)"

`auto_params` takes the block size and the bulk density from what is typical for
the project's REGION whenever no report states them. It read that region off the
dataset at the top of `build_project` (line 1701) — while the real one was
recomputed from the coordinates nine hundred lines further down (line 2590), at
output time. `fr = ds["frame"]` sat four lines BELOW the call that needed it.

So a silver camp at Cobalt, Ontario was estimated on a British Columbia block
size and density, and then labelled Ontario. The stale label had come off the
attached public project's BC news releases; the coordinates said Ontario all
along and nothing asked them until it was too late to matter.

The region is now resolved from the frame once, before anything reads it, and
the output reuses that value rather than recomputing from a stale fallback.
`scripts/test_region_params.py` (6 checks) pins that the coordinates override a
stale label, that a correct label is left alone, that a local grid with no map
position still uses the dataset's own region, and that real British Columbia
coordinates still give British Columbia. Verified to catch the regression: with
the old order 2 of 6 fail.

MODEL_VERSION 25 — this changes what a model contains.

## Two properties called Tower (2026-11-17)

Jordan: "you've tied together 3 reports for the tower gold project with 1 for
the tower mountain project and yet you still only have FOUR FUCKING HOLES."

Both halves were real, and they are different faults.

### The merge

Three reports on STLR's **Tower** (Timmins, centre 48.4934 -80.0028) attached to
Thunder Gold's **Tower Mountain** (Thunder Bay), 700 km away, so one project
page showed four unrelated filed resources from two companies.

`name_key("tower")` is a substring of `name_key("towermountain")`, a substring
scored **+6**, and the attach threshold is **>= 6** — so a substring name match
attached unaided, with no company agreement and no location check. Measured
over the corpus, that is wrong more often than right:

      located report pairs whose names contain one another   792
      of those, more than 150 km apart                       435  (55%)
      "polaris" vs "newpolaris"                           10,943 km
      "storm" vs "goldstorm"                               3,818 km

And the 150 km guard that would have caught it **never ran**. It read a report's
centre only when `crs.kind` was utm/latlon, and all four Tower reports are
`local` — a mine grid. But `crs.kind` describes the COLLAR coordinates, not the
property's position: **840 reports carry a centre that gate ignored, and not one
of them is implausible as a latitude and longitude.**

Now: an exact name is +6, a substring is +3 and must be corroborated by the
company or the location, and the centre is read whenever it is there.

      STLR 2022-05  Tower        substring +3, far -20 (700 km)  = -17  stands alone
      STLR 2025-05  Tower        substring +3                    =   3  stands alone
      TGOL 2026-01  Tower Mtn    exact name +6                   =   6  ATTACHES

`scripts/test_report_attach.py`, 8 checks, including that corroborated
substrings still attach so the rule has not simply been tightened into
uselessness.

### The missing holes

Separate, and not fixed by the above: those four reports hold **252 intervals
and zero collar tables** between them. Report intervals only place in 3D when
their holes have collars, so the drilling that reached the model came from news
releases alone — 12 holes, 1 interval. This is extractor recall, already ranked
first under "Still open", and it is the larger of the two problems.

## The mining shape, and why the viewer looked 2D (2026-11-18)

Three complaints, one session, and they turned out to be three different
problems wearing the same face.

### 1. A solid that could not occlude anything

`#body-op` was `min="4" max="60" value="18"`, and the surface material carried
`depthWrite:false`. So the deposit shape was drawn at 18% opacity with a
**ceiling of 60%**, and never wrote depth — meaning it could not hide its own
far wall, could not hide the blocks inside it, and could not hide a drill trace
behind it. That is not a translucency setting, it is a flat film, and it is why
a 3D viewer kept being described as showing 2D bodies. It also explains the
companion complaint that "all the high-grade blocks are outside the blob":
nothing on screen distinguished a block inside the body from one behind it.

Now `min="10" max="100" value="60"`, and the material writes depth from 55% up.
The geometry never changed — it was a closed two-wall mesh with a rim all
along (`veins._skin`). Only the rendering said otherwise.

### 2. The mining shape

A 1 m vein is not a 1 m stope. The narrowest a machine can take a drive is
about 2 m, so what gets BROKEN is the vein plus the wall rock the equipment
cannot avoid — and the difference is dilution carried at the grade the
estimator gives that rock, not at zero.

Leapfrog keeps the geological solid and the mining shape apart, and so does
this. `veins._one` already built the geological solid properly (reference
surface through the contact midpoints, thickness interpolated in the vein's own
frame, min/max thickness, pinch-out where the walls close, voids where drilling
proved the vein absent). It now builds a second shell on the SAME lattice at
`MINE_WIDTH_M = 2.0`:

        THM = np.maximum(THK, mine_width)

It only ever thickens, and it never widens the footprint — where the walls have
closed there is no vein to mine, so the mining shape stops where the geological
one does. A lens already wider than the drive is left alone (measured: a 6 m
lens comes back at ratio 1.000, a 1 m vein at 1.96).

Carried through `domain.wireframe` → `model3d._keep_mesh` → `surface_payload`
as its own `mine` block (`_pack_solid`, same body/vein draw ranges as the
geological surface), with `vol_ore_m3`, `vol_mine_m3` and `dilution_pct`.

On the public Langis model: 42,058 triangles, 6 veins, thickness 0.3–31.1 m
(median 2.1), mining shape **+15.0%** by volume. Small, and correctly so —
most of that deposit is already wider than a 2 m drive, so only the thin parts
open out. A rule that inflated everything by a fixed factor would have been
wrong here and would not have shown it.

### 3. The viewer: three views, not two

`Shape · Mining shape · Cells`. The mining shell is drawn amber and always
see-through (`MINE_OP = 0.26`, no depth write) **around** the vein rather than
instead of it, so a reader sees how much of what gets broken is ore. Grey was
tried first and was invisible against grey terrain; opaque was tried and simply
hid the vein.

### A surface that held nothing

`_spine_sheet` and `_drape_sheet` only had to beat a PLANE, never to hold their
own contacts within a vein width. Both are now gated on
`holds_its_contacts(resid, width)` — `resid <= max(3 * width, 4 m)`, the same
bar every facet from `sheets()` and every merge in `_rejoin` already faced.
Better than a plane is not the same as being a sheet.

**Recorded because it nearly shipped as a lie:** the diffuse-cloud evidence for
this gate was measured against a SYNTHETIC stand-in I generated to mirror a
client project's shape, not against that project. In that fixture every hole
carries one vein at the same downhole depth on a flat collar grid — which
genuinely is a horizontal sheet, so the "17 degree blanket" it produced was the
fixture being flat, not the modeller being broken. Re-probed on synthetic vein
swarms, the ungated fitters correctly refuse all 11 geometries tried. The gate
is right on its own terms; the diagnosis it came from was not evidence about
the client's data. **Check whether the thing you measured is the thing you are
talking about.**

### Two latent crashes found on the way

- `dom_surf` was only ever bound inside the zoned branch of `build_project`, so
  an element taking any other path reached the estimator call with the name
  undefined — `UnboundLocalError`, whole build dead. Initialised with its
  siblings.
- `updHud()` looked up `#scalebar .sb` with no guard, so any shell without the
  bar threw and took the compass down with it, leaving the viewer with **no
  distance reference at all**. Each piece is now set only if it is on the page.

`scripts/test_vein_hold.py` (10 checks) covers the hold gate. Suites run green
after: veins 65, vein_hold 10, surface 39, viewer_render 130, zones 15,
implicit 14, attitude 26, structure 20, targets 22, region_params 6,
report_attach 8, utm_zone 8.

### Tonnes by shape, and the number that explains the distrust

Each block now carries which solid it falls in — `blocks.shape`, 0 outside
both, 1 the vein, 2 the mining shape only — so the viewer sums tonnes and grade
PER SHAPE at whatever cut-off is on screen rather than freezing one headline
server-side. Dilution is therefore carried at the grade the estimator gave that
rock, never assumed barren.

It also puts a number on the complaint that started this. On the public Langis
model at a 15 g/t cut-off:

      In the mineralised body     2.98 Mt @ 80.0 g/t
      In the mining shape         3.02 Mt @ 79.6 g/t
      Outside every modelled body 1.81 Mt @ 72.6 g/t   <- 35.3% of the metal

**1,104 blocks above the cut-off sit in rock no modelled shape encloses, and
they were already inside the headline tonnage.** That is why the picture and
the figure disagree, and why a reader stops trusting the number: the page was
reporting a tonnage its own wireframe does not contain, and said nothing. The
share barely moves with cut-off (35.3% at 15 g/t, 33.9% at 72 g/t), so it is
not an edge effect of weak blocks — it is ore the body failed to enclose.
Previously measured: outside blocks above 60 g/t sit a median 8.8 m from a real
assayed intercept, CLOSER than the inside blocks at 9.8 m, and 0% beyond 30 m.

Stated on the page in those words rather than quietly folded into the headline.
Disclosure is not the fix.

### The hold test was measuring with a ruler the suspect had bent

`holds_its_contacts` took its width from the thickness measured PERPENDICULAR
TO THE SURFACE BEING TESTED — and that quantity is set partly by the surface's
own attitude. Lay a flat sheet through a swarm of steep veins and the thickness
it reports is the veins' VERTICAL extent, which is large; three times that then
licenses the very sheet that produced it. The test justified itself and the
blanket stood.

Found on the client's own 602-hole Cobalt-camp property, whose style MMP reads
off its own core as a **narrow vein system, 1.0 m median intercept**:

      5 draped surfaces held 377 of the 494 contacts
      dips 37.8, 17.3, 8.4, 0.0, 12.8 degrees
      reporting 4.6 to 8.9 m thick
      one of them: 235 contacts across 343 m at 17 degrees

Steep narrow veins flattened into blankets, and the projected width passed
every one. So the hold test now uses `measured_width(hw, fw)` — the wall
separation as a DISTANCE, the hole's own measurement, which no fitted surface
can inflate, and which is an upper bound on true width (a vein cut obliquely
reads longer, never shorter) so it errs towards keeping real folded horizons.

Synthetic check both ways: a 78-degree narrow-vein swarm drilled by vertical
holes measures 1.02 m, is refused by the drape, and `sheets()` then finds 8
veins; a real folded 5 m horizon measures 4.97 m and is still taken whole.
The public Langis model is UNCHANGED by this (its intercepts really are 2.1 m
median, so its allowance is legitimately wider) — the fix bites where the
drilling says the veins are narrow.

### A drape is a height field. Ask the data if it is one.

`measured_width` was still not enough, and the reason is worth keeping: on the
client's property the median wall separation in the blanket group is **7.5 m,
the 90th percentile 28 m and the maximum 94 m**. A 94 m "wall separation" is a
hole running DOWN a vein, not a width. So the measured width was itself
contaminated and the allowance stayed wide. Any test keyed on thickness was
going to be gamed by that data.

The test that is not: a drape maps (x, y) -> z, so it can only ever describe
data that is single-valued in plan. Stack several steep veins and one plan cell
holds contacts tens of metres apart vertically, which NO draped surface can
represent — and the residual will not say so, because it is measured about a
surface that has already averaged them together.

`single_valued(mid, dip, width)` bins the contacts in plan and asks what share
of multi-occupancy cells spread further vertically than twice what that vein's
OWN dip and thickness allow (`t/cos d + b*tan d`, so dip is accounted for, not
charged). Refuse above 0.25. Measured per vein on the client's model:

      vein 3  draped  17.3 deg  235 contacts   0.38
      vein 4  draped   8.4 deg   60 contacts   0.50
      vein 7  draped  12.8 deg   35 contacts   0.40
      vein 6  a real steep vein, 73.9 deg      0.00

Complete separation, and the test knows nothing about the camp — only whether
one elevation per plan position can describe the data at all. The public Langis
model is again UNCHANGED (its single drape really is single-valued), so this
removes blankets without touching surfaces that earned their place.

**Build cost**: the vein finder now runs on components the drape used to
swallow, about 8 s per large one. The client's 602-hole project went from
roughly 4 minutes to 23. That is a real cost and is listed below.

### Gate the fitters, and the blankets come back anyway

Both earlier gates were put on `_spine_sheet` and `_drape_sheet`, and the
client's model rebuilt **byte-identical** — same 5 draped surfaces, same 377 of
494 contacts, same dips. The reason is worth keeping, because it is the same
mistake twice: the blankets are not built by either fitter.

They are built in `_rejoin`'s `resid()` helper, which merges plane-fit
stretches into one curved sheet and asked only `curved < flat` — "is this
better than a plane". That is precisely the test both other fitters were gated
out of, left untouched on the third path. Checking the two places I had been
looking at and not the one the data went through is how a fix ships, passes its
suites, and changes nothing.

So `resid()` now faces the same bar when it proposes a DRAPE: the contacts must
be single-valued in plan and the sheet must hold them. If not, it keeps the
plane rather than merging.

### The width estimate was biased the one direction that defeats every test

Gating `_rejoin` moved the client's model by 6 contacts out of 494. The reason
is the same contamination as before, and this time measured directly on the
model's own contacts: these tolerances all scale with a width, and the width
was the MEDIAN wall separation — which in the blanket group runs 1.0 m at the
10th percentile, 7.5 m at the median, 28 m at the 90th and **94 m** at the
maximum. A 94 m "wall separation" is a hole drilled down the vein, not across
it. A width estimate biased UPWARD defeats, by construction, every test whose
job is to catch a surface being given too much room.

`measured_width` now takes the **lower quartile**. Scored on the client's own
contacts, as the share of plan cells spreading beyond what the vein's dip and
thickness allow:

                        median width      lower quartile
      vein 3  draped        0.21              0.45
      vein 4  draped        0.20              0.75
      vein 7  draped        0.09              0.63
      vein 6  real vein     0.00              0.00

Threshold 0.25. With the median all three blankets passed, which is exactly
why two correct fixes changed nothing. The public Langis model is unchanged
again.

### Every vein now records which fitter made it

`vein_info[].by` is `spine`, `drape`, `sheets` or `rejoin`. Three rounds of
this bug cost a 23-minute rebuild each to discover which code path a body came
from, and twice the answer was "not the one you just fixed". The model now
says. Public Langis reads: four from `sheets`, one from `drape` at 2.8 degrees,
two too small to fit.

**The lesson is the diagnostic order.** Both earlier fixes were argued from
geometry and verified on synthetics; neither was verified against the path the
client's data actually takes. A print of which fitter produced each vein would
have found this in a minute.

### Tailings on surface, and the datum that nearly cried wolf

"We have mixed a tailings pile that sits on surface with what is contained in
rock below the surface." Measured on the client's property at a 15 g/t
cut-off: **10.7% of the metal sits within 10 m of the ground** (0.6% above it,
5.9% in the top 2 m, 4.2% in the next 8), across 246 blocks, on a property
where 101 of 602 holes are under 20 m deep. That is exactly the shape of a
historic tailings or waste pile, and the model does not tell it from rock.

It is NOT deleted. Nothing here can prove a shallow intercept is tailings, and
quietly dropping a tenth of someone's metal on a guess is worse than the
blending. It is stated: the page now reports tonnes and grade within 10 m of
surface beside the other shapes, with what it might be and the instruction to
check before quoting the total.

**The datum trap, worth keeping.** The first version measured depth against the
DEM, which is the obvious source and the wrong one: on the public Langis model
the terrain tile disagrees with the reported collar elevations by up to 16.6 m,
so 854 of 3,867 blocks came out "above ground" — 22% of the deposit — and the
page would have cried wolf about a fifth of it. Depth is a question in the
MODEL'S OWN vertical datum, and the holes are what define the ground in that
datum. Referenced to the collars instead: minimum −7.7 m, 1.5% above ground,
median 109 m, and it answers only where a collar sits within 40 m, declining
for the other 10% rather than guessing. A disclosure that guesses is worse than
no disclosure.

### Open pit or underground, at the cut-off on screen

"I don't know if it's suitable for underground or open pit mining." The split
already existed — `mining_method.split`, a geometric depth rule, rendered in
its own panel — but at its OWN two cut-offs (5 and 12.5 g/t against a 15 g/t
headline), totalling 8.6 Mt where the headline says 2.9 Mt. Two tonnages on
one page that never matched, so neither answered the question.

It now also appears in the by-shape panel at whatever cut-off the reader has
set, using the same `limit_m` the model already decided so the two can never
disagree. Public Langis at 15 g/t: 1.54 Mt @ 83.5 above 100 m depth, 2.78 Mt
@ 78.3 below it.

### One scary number was two different problems

"22% of the metal outside every modelled body" is a figure nobody can act on,
because it was two unrelated things added together. Measured on the client's
property, of the above-cut-off blocks no solid encloses, **65% of the metal
sits exactly ONE CELL out** — 10 m, on 10 x 10 x 6 m blocks. That is wall rock
against the vein, and it is also what the block model's own bound admits by
the nearest-composite rule. The rest is somewhere else entirely.

So `blocks.shape` gained a fourth class: 3 = within one cell of a solid. On
public Langis at 15 g/t the old 35.3% reads as

      Against the vein (within one block)  1.49 Mt @ 63.4 g/t   25.4%
      Outside every modelled body          321 kt @ 115 g/t      9.9%

and the second line is the one that matters: **115 g/t against a deposit
averaging 80**. The genuinely orphaned material is HIGH GRADE, which is
evidence it is real ore the body failed to enclose rather than weak
interpolation at the edges — consistent with the earlier measurement that
outside blocks above 60 g/t sit a median 8.8 m from a real assayed intercept,
closer than the inside blocks at 9.8 m.

Also worth recording because it refuted a theory mid-investigation: the blocks
are NOT mostly waste. Solid volume over the volume of the blocks flagged
inside it is **0.92** — the lattice tracks the body closely, so "the blocks are
five times the vein width" is not what is happening here.

### The deposit shape was switched off by default

Found by finally opening the client's own page and looking at it, after a day
of reporting numbers computed from its JSON. "Deposit shape" defaulted to OFF:
a reader opened a model and saw drill traces and a cloud of blocks, with the
body behind a toggle they had to find. That is most of what "this doesn't give
me a sense of what the actual model looks like" meant, and no amount of fixing
the geometry behind it would have helped.

Now on by default; the store still remembers anyone who turns it off.

**Look at the page.** Every other finding this session came from measuring the
model JSON, and all of them were real — and the single highest-impact fix was
a default visible in one screenshot.

### Tailings told apart from rock, because the owner said which holes

The owner answered the question nothing in the data could: **the LT-xx holes
are the tailings on surface**. On the client's property that is 101 holes,
0.0 to 4.6 m deep, against a 180 m median for the 501 LM holes. The PUBLIC
Langis model carries the same split — 43 LT holes of its 125.

`surface_holes` is a project parameter: a list of hole-id prefixes or exact
ids, matched case-insensitively. Holes that match STAY ON THE PAGE as drilling
— they were drilled, and hiding them would be its own lie — but their
composites never reach the estimator, so the in-situ model is in-situ. The
model records what it dropped in `integrity`.

Public Langis at a 15 g/t cut-off: **4.83 Mt @ 77.0 g/t -> 4.52 Mt @ 76.4
g/t**, 2,948 blocks down to 2,759.

Never guessed. Shallow depth and a shared prefix are a hint, not a finding, and
a tenth of someone's metal is not something to drop on a hint. The rule only
fires when a person names the holes.

Two gotchas it cost to find: `surface_holes` had to be added to `NAME_LISTS`
as well as `LISTS`, or the validator coerces it to floats and silently rejects
the whole key; and `_composite_el`'s `cent` is appended only for holes that
carried grade, so it is NOT indexed by hole — filtering it by hole index would
have misaligned the spacing silently. It is rebuilt from the surviving
composites instead.

## Sharing a private model with one named account (2026-11-18)

"I need to be able to share a private model with a different user." What
existed was `publish`, which is a different thing: it hands a model to anyone
holding the link. A client deliverable needs neither the whole internet nor a
second copy of the data — it needs ONE named account to open ONE project.

So access is a row, not a flag: `project_shares (project_id, user_id, can_edit)`.
Granted to a user id rather than an email string, so that changing an address
cannot silently move access to somebody else. `can_edit` defaults to false
because read is the grant that can be widened later without anything breaking,
and the reverse is not true.

All of it funnels through one existing chokepoint, `project_or_404(u, pid)`,
which now takes `write=` and `owner_only=`. Every route that CHANGES something
passes `write=True`; publish and delete pass `owner_only=True`, because an edit
share says "help me with this model", not "you may hand my client's data to the
internet, or destroy it". A viewer is refused writes with 403 rather than 404 —
pretending it does not exist would be a lie to someone who can see it in their
own list.

`get_project` reports `your_role` (owner / editor / viewer) so the page offers
only what the API will allow, instead of showing buttons that 403.

Dataset reimport and delete stay scoped to the dataset's owner: an editor may
change settings and rebuild, not destroy the data.

`scripts/test_sharing.py`, 34 checks, against a real Postgres — who can read,
who can write, who can do neither, that a viewer cannot widen the circle, that
removing a share removes access, and that a person can always drop their own.
This is access control; it does not ship on an argument.

To run the studio suites locally: `pg_ctlcluster 16 main start`, set `local`
and `127.0.0.1` to `trust` in `/etc/postgresql/16/main/pg_hba.conf`, then
`DATABASE_URL=postgresql://postgres@127.0.0.1:5432/mmptest`.

### Still open on this thread

- **Build time**: 23 minutes on 602 holes. `sheets()` at ~8 s per large
  component is the bulk of it. Cap or parallelise before it grows again.
- **The actual fix for the above**: the vein solid does not reach ore sitting
  9 m from an assayed intercept. First suspect is `out_m = reach * _extrap()`
  — 0.25 of the reach, about 15 m — capping how far a sheet runs past its
  outermost contact. Do NOT simply raise it: that knob is recorded as dangerous
  on its own (Blue Moon at 121x) and is only safe with the body bound.
- The undocumented `body_cells(..., dilate=1)` one-cell skin: 1,219 of the
  1,584 outside blocks measured earlier were exactly one cell out.
- Tailings on surface vs rock below; open-pit vs underground; the default
  zero cut-off headline.

## A composite did not know which hole it came from (2026-11-18)

The longest-standing bug in this file, found sideways. `_composite_el` runs
`for hi, ivs in per_hole.items()` — `hi` is the HOLE INDEX — and then, inside
the segment loop, reuses the same name for the last composite bin a segment
touches:

      lo = max(0, int(np.searchsorted(edges, a, "right") - 1))
      hi = min(len(mids), int(np.searchsorted(edges, b, "left")))

`comp_h` is appended AFTER that loop, so **every hole reaching it carried a bin
number as its hole id**. In the test fixture, hole 0's composites come back
tagged `32`.

`comp_h` becomes `hid`, and `hid` is what tells the estimator which samples are
from the same hole. So `max_per_hole` — the declustering that stops one densely
sampled hole supplying every one of a block's nearest neighbours, "the practical
form of the declustering the CIM guidelines ask for" in its own docstring — has
been grouping by composite bin rather than by hole. It has not been declustering
anything.

**It survived because nothing downstream checks that a hole id is a hole id.** A
wrong-but-plausible integer estimates perfectly well, just not the way the
parameters say it does. It surfaced only because a new filter keyed on hole ids
removed the wrong holes and moved a client's tonnage 47% — a number too large to
explain away, which is the only reason it got looked at.

Measured on three real projects, committed build against the fix:

      didipio-ogc        128.5 Mt @ 1.10  ->  91.5 Mt @ 1.12
      beatons-creek-nvo    8.88 Mt @ 1.10 ->   8.99 Mt @ 1.10
      mt-todd-vgz         56.4 Mt @ 98.2  ->  55.3 Mt @ 101.4

Tonnage down, grade up — the expected signature of declustering that has started
working: a block whose neighbours were eight samples from one hole now takes four
from that hole and must find the rest elsewhere or fall out.

### The A/B, now run: correct, and neutral

`MMP_HOLEID=bin` restores the bug so this is A/B-able like everything else here.
34 projects with a filed statement and >=60 assayed holes, both arms built from
identical code, scored with `scripts/validate.py`:

| | old (bin id) | new (hole id) |
|---|---|---|
| grade-matched median | 0.752 | 0.749 |
| grade-matched within 1.5x | 10 | 10 |
| grade-matched within 2x | 11 | 11 |
| comparable median (n=14) | 0.722 | 0.720 |
| comparable within 1.5x / 2x | 8 / 8 | 8 / 8 |

**31 of the 34 projects do not move at all** (under 1% of tonnage). Three do:

      avino-asm          131 kt -> 1.03 Mt   (+688%)
      copperstone-cert   843 kt -> 869 kt    (+3.1%)
      cape-ray-bex      10.17 Mt -> 10.36 Mt (+1.8%)

Avino is the case the declustering is for — a narrow-vein silver property where
one densely sampled hole really could supply every neighbour — and it is also
the only project that moves away from its filing (grade-matched 0.34 -> 0.268).

So: **correct on mechanism, neutral on accuracy, and it binds on almost
nothing.** The parameter was a no-op and now is not, which matters for anyone
who sets it deliberately, but no model's number should be re-read because of
this change. Earlier in the same session I warned a client that this invalidated
his tonnage; it does not, and the 29% swing I quoted as evidence came from
comparing against a CI build that predated the day's VEIN changes as well. **An
A/B against a build from another day measures every change made that day.**

**Shipped on the mechanism; the corpus A/B is above.** A hole id that
is a bin index is indefensible whatever it scores, and `max_per_hole` not working
means the parameter has been a no-op. But these are large moves and the filed
statements have not been scored against them — do that before trusting the new
absolute numbers, on the comparable population per the rule above.

`scripts/test_composite_hole_id.py`, 9 checks, verified to fail 5 of them with
the bug reintroduced. MODEL_VERSION 27.

**The general lesson:** an integer index that is correct-looking but wrong is
invisible to every test that only checks outputs are sane. Where a value means
"which X is this", assert it is a valid X.

## Adding someone was four fields and a code (2026-11-18)

Jordan, looking at the Accounts page: "this is messy. i just want to make a new
account for someone. why is it complicated."

It asked for four things — email (labelled **optional**, which is the one thing
it actually wants), validity in days, role, and a note — and then handed back a
bare invite CODE under a heading saying to send it to the client. The client
then had to find the sign-in page, notice the "I have an invite code" toggle,
switch it to sign-up, and type the code in by hand. Three chances to get it
wrong before anyone had an account.

**The link that skips all of that already existed on the page.** `index.html`
has taken `?invite=CODE` since it was written — it flips to sign-up and fills
the code in. `admin.html` even built that URL. It just printed it as plain text
under the four fields, below a sentence telling you to send a code.

So this was presentation, not plumbing:

- one visible field, **email**, now required — it locks the invite to that
  address, which is what bounds a single-use code on an invite-only platform,
  and it is what lets the link carry the address too;
- days / role / note moved into `<details>`, still there, defaulted;
- the button says **Create account**, because that is what the person is doing;
- the result is one read-only input with a **Copy** button, and the link now
  carries `&email=` so the client only chooses a password;
- invites default to **365 days**, not 30. These go to clients who may not get
  to it for weeks, and an expired invite is a support conversation for nothing:
  the code is single-use and address-locked, which is the real bound.

`scripts/test_invite_flow.py` drives it end to end as BOTH people against a
real Postgres — admin signs in, adds an address, gets a link; a clean browser
context opens that link and finds the code and the email already filled, sets
one password, and the account exists as a client. 13 checks, including that
exactly one field is visible and that no page throws.

### Invite and share in one action (2026-11-18)

"i need to be able to share a model as soon as i invite so that they can log in
and instantly see it."

The obstacle was real: a share attaches to a **user id** and there is no user
until the invite is accepted. So it was invite -> wait -> share, and the person
opened an empty account and had to be told to come back.

A share may now name an **email** instead. `project_shares.user_id` becomes
nullable with an `email` column beside it, and `auth/signup` claims every
pending row for that address at the moment it becomes an account.

**The safety property is structural, not careful.** Every access check matches
on `user_id`, and a pending row has none — so it grants nothing at all until it
is claimed. It cannot leak a model to an address that never signs up, and no
later edit to the checking code can make it, because there is no user id there
to match. That is why this is safe to hold indefinitely.

The invite carries the models: `POST /api/invites` takes `projects` and
`can_edit`, refuses any project the caller does not own (returning them in
`refused` rather than quietly skipping), and the Accounts page grows a
"Give them a model" picker listing only models that account owns — a model
shared WITH you is not yours to pass on. Sharing from the project page with an
unknown address no longer 404s either; it waits, and says so.

Two gotchas, both found by running the schema against a real Postgres:

- **Drop the primary key BEFORE dropping NOT NULL.** Postgres refuses with
  "column user_id is in a primary key", which names neither the cause nor the
  order. The key becomes two partial uniques: one share per account per project
  (`where user_id is not null`), one pending share per address
  (`where user_id is null`), and `on conflict ... where ...` infers them.
- **Two existing tests encoded the old contract** — that an unknown address is
  refused — and failed. They were asserting the behaviour the request was to
  change, so they were rewritten rather than worked around.

`test_sharing.py` is 48 checks and `test_invite_flow.py` 18, the latter driving
it in a browser as both people: the admin ticks a model while inviting, and the
invited account finds it in their project list on first sign-in, marked as
shared rather than owned.

**The thing worth remembering:** the capability was already built and the page
was hiding it behind the form that predated it. Before adding anything to fix a
workflow complaint, check whether the short path is already there and merely
unreachable.

## The probe interval was the rest of the 503 (2026-11-19)

Jordan, on seeing 503 again after being told it was fixed: "you told me i
wouldnt see this error again what the fuck." Fair, and the account is: the
event-loop 504s were genuinely fixed (loop lag reads 0.1-0.5 ms), but the
DEPLOYMENT window was only shortened, I then deployed five times in one working
day, and the shortening addressed the smaller of its two terms.

`initial_delay_seconds` is the floor before the FIRST probe. `period_seconds`
is the gap before the second one, and it was **20**. So the real window is 3 s,
or 23 s, or 43 s, in twenty-second steps, depending on whether the container is
accepting connections at the instant of the first probe. Measured on the
2026-11-19 deployment: 504 for at least 32 s — the second probe, not the first.

The app imports in **0.58 s** and serves degraded without a database, so it does
not need a leisurely probe; it needs a prompt one. Now `period_seconds: 2` with
`failure_threshold: 10` — the same ~20 s of grace for a genuinely slow start,
but a ready container is noticed within about two seconds.

**And the reconcile step had to grow with it, or the fix was a comment.** That
step synced exactly one field, `initial_delay_seconds`. Changing the period in
`.do/app.yaml` alone would have changed nothing on the live spec — the trap this
file already documents, sprung again by the very step written to prevent it. It
now copies the whole `health_check` block (and still nothing else, because
applying the file wholesale would resize the modeler and change the bill).
`scripts/test_do_deploy.py` is 28 checks, including that the period travels,
that `http_path` is not clobbered by the number parser, and that the committed
`app.yaml` actually asks for a prompt probe.

### What this does NOT fix

**One instance means every deployment is an outage.** The web service runs on
`apps-s-1vcpu-1gb-fixed`, and fixed sizes **cannot run a second instance at
all** — so rolling deploys are not a setting, they need a different size. The
honest options, with prices read off DigitalOcean's own page:

      now      apps-s-1vcpu-1gb-fixed   $10/mo   1 instance, every deploy is an outage
      zero     apps-s-1vcpu-1gb x2      $24/mo   rolling; the window disappears

So this change makes the window short, not absent. Batching deploys was the
other free option and Jordan ruled it out for a good reason — he needs each
change deployed to assess it, which is the whole point of shipping.

## A bonanza assay is a measurement; a sample number is not (2026-11-19)

Jordan, reading his own drill logs beside the model: "i just found a MAJOR problem
of assay data in our system not matching whats in the logs ... 89125 ppm was
translated to just 89.1 g/t which is entirely wrong."

Confirmed against his live data, and the model was the one that was wrong:

      stored at import, correct    172.10-172.75   89,125 g/t Ag
                                   172.75-173.25   54,652 g/t Ag
      model and viewer showed      172.1-172.8        89.1 g/t
                                   172.8-173.3        54.7 g/t

The value is real. 1 ppm is 1 g/t exactly, his column is `ag_ppm`, and the
laboratory's own `ag_ana` column escalates `ME-MS61` -> `Ag-OG62` -> `Ag-GRA21`
-> **`Ag-CON01`** (ALS concentrate-grade silver) on precisely the two rows in
question. 89,125 g/t is 8.9% silver, which is ordinary bonanza native silver for
the Cobalt camp, where Langis sits. MMP was destroying the three highest-grade
silver samples in the deposit and reporting "3 converted".

**The cause was one table read as the wrong kind of limit.** `MAX_PLAUSIBLE` is
documented as what a whole COLUMN, or a deposit's average, plausibly reaches —
"the point is to catch a factor of a thousand, not to second-guess a bonanza
sample", in its own words. `fix_values` then used it as a PER-SAMPLE ceiling:
every row above it was assumed to be a unit mistake and divided by a candidate
factor until it fit. For a precious metal the only candidate is ÷1,000 ("parts
per billion read as grams per tonne"), and 89,125/1,000 = 89.125 passes, so it
was accepted silently. Au sat at 1,500 g/t (0.15%) and was doing the same thing
to bonanza gold corpus-wide.

### The ÷1,000 explanation was never supported by the data

Measured before changing anything: across 2,163 reports with intervals, **every
one of the 536 flagged precious rows claims `g/t`**, in columns whose ordinary
population is also `g/t` with medians of 0.5 to 43 g/t. There is no
ppb-mixed-into-g-t column in the corpus to justify the conversion. A laboratory
does not switch units for one sample in a batch; an export DOES put a certificate
or sample number in the grade column.

      Eagle Rock      Pt   1030301, 1030302, 1030303, 1030304   consecutive
      Ferguson Lake   Pd   740627, 740512, 739961, 739531       descending by hole
      Rock And Roll   Au   2009 x 9                             a year
      Glencore Bucke  Ag   5,013,070  ->  the old rule published 5,013 g/t

So the row-level repair was turning identifiers into the best assays on the
property, which is worse than dropping them: a dropped sample is visible in the
flags and an invented one is not.

### What shipped

- **`impossible(el)`** is the per-sample ceiling, and it is set where the rock
  stops rather than where deposits usually stop. An assay averages half a metre
  or more of ROCK; native silver and visible gold occur as masses a centimetre
  across, so a sample can be a few per cent metal and occasionally more, but it
  cannot be mostly metal. Half of pure (500,000 g/t) is the line. For a per-cent
  column the two questions already had the same answer — 100% IS the rock — so
  **nothing about the per-cent columns changes**, and Murray Brook's measured
  ppm-row conversion is untouched.
- **A precious-metal row is kept, or dropped and named — never rescaled.**
- **`_numbering()`** catches the identifiers no ceiling can, because Gold Springs'
  68 integers between 41,436 and 41,678 sit squarely inside the range where
  Brucejack's real 41,582 g/t gold lives. Magnitude cannot separate those; the
  SHAPE of the group can. A numbering is five or more exact integers packed within
  a few parts in a hundred of each other and at least 100x above the surrounding
  rock. A real bonanza tail is continuous and spreads over orders of magnitude —
  Langis runs 190, 880, 3,270, 8,050, 54,652, 89,125 — and is refused.
- **The flag names the samples**: hole, depth, value. "3 converted" told a
  geologist that something had happened to his best assays and nothing about
  which ones, so he could not go and read the certificate. That is how this
  survived — the repair was reported honestly, in a form nobody could act on.

      Ag: 2 sample(s) assay above what a deposit of this metal usually reaches
      (30000); left exactly as measured, worth checking against the certificate
      — LM-26-377 at 172.1m 89,125; LM-26-377 at 172.75m 54,652

- `MAX_PLAUSIBLE` keeps its real jobs untouched: the column/median test, the
  back-calculated remainder cap in `model3d._segments`, and `grade_ceiling_ok` on
  a filed statement's AVERAGE grade. Raising it globally would have made that
  last check toothless — which is why the physical ceiling is its own function.
- `check_model`'s maximum test now answers to `impossible()` too: a maximum is
  one sample, so judging it against a deposit average flagged Langis as
  "not possible".

### Measured on the 13 affected gallery projects, same projects each arm

`MMP_ASSAY=old` restores the previous rule.

| project | el | max old | max new | contained old | contained new | ratio |
|---|---|---|---|---|---|---|
| jojay-wgf | Au | 159.7 | 33.8 | 384,674 | 80,277 | **0.209x** |
| huajoto-alt | Au | 474.0 | 2,456.0 | 1,088,179 | 1,196,087 | 1.099x |
| los-ricos-north-ggd | Au | 1,214.3 | 1,693.0 | 839,605 | 842,762 | 1.004x |
| los-ricos-south-ggd | Ag | 15,621.2 | 36,319.0 | 34,918,592 | 34,919,214 | 1.000x |
| the other 9 | | unchanged | | | | 1.000x |

**Tonnage is unchanged on 12 of 13, and that is the important reassurance.**
Restoring a bonanza sample barely moves a model because the top-cut already caps
composites at the 99.5th percentile — which is the standard treatment for an
extreme grade, and the right one. Los Ricos South's silver maximum goes from
15,621 to 36,319 g/t with its contained metal identical to four figures. What
moves materially is where garbage was being manufactured into ore: Jojay's
reported grade was inflated nearly five times by 42 sample numbers divided by a
thousand.

Also restored: **Castle, 40,944 to 70,380 g/t Ag** — the same Cobalt camp as
Langis, losing its bonanza silver the same way.

### Still ambiguous, and reported rather than guessed

292 samples across ~40 projects remain above `MAX_PLAUSIBLE` and below half of
pure. Most read as real bonanza (La Mina 1,800-3,000 g/t Au, Panuco 1,935-4,804,
Los Ricos South 31,747-36,319 g/t Ag). Two do not resolve from here: **Fremont**
(97 values, 3,430-44,574 g/t in a deposit with a 1.37 g/t median) and **Pitt**
(57 values, 1,546-12,170 against a 3.7 g/t median) are both distributionally
consistent with ppb contamination, and both claim `g/t` in every row. They are
kept, named in the flags, and bounded by the top-cut. Resolving them needs the
laboratory's method or unit column, which a PDF table parse does not carry — and
which a client upload DOES, as Langis proved.

`scripts/test_assay_ceiling.py` is 49 checks: LM-26-377's exact values survive,
Brucejack's 41,582 g/t survives beside a numbering's own range, Eagle Rock's
consecutive integers are refused, Murray Brook's per-cent conversion still fires,
and a ppb COLUMN is still repaired as a column.

**Two traps worth keeping.** `projects.assemble()` returns data `fix_values` has
already rewritten, so measuring the damage there can only ever report zero — the
raw committed report JSONs are the only honest instrument. And a fixture of
nothing but bonanza has a median of 8,050 g/t, trips the column-level median test
and gets divided by a thousand for a completely different and correct reason:
**build the fixture like the data, or it tests the wrong branch.** MODEL_VERSION 28.

## The cap was eating the orebody, silently (2026-11-21)

Jordan, after the assay fix restored his 89,125 g/t silver: "why did the update
to the grade not alter the contained ounces. those results CLEARLY signify that
an ultra high grade vein exists."

Both halves right. Three samples out of 144,817 cannot move a 2.70 Moz headline —
but the real reason is that **the estimator never sees that number**. `g =
np.minimum(g, top)` caps every composite at the 99.5th percentile before a single
block is estimated. Restoring the assay fixed what the LOGS report; it could not
reach the model.

**What the cap removes, measured on built models:**

      huajoto-alt          vein        keeps  62.8%   (6 composites of 1,048 carry 37%)
      los-ricos-north      vein        keeps  80.6%
      glencore-bucke       vein        keeps  93.6%   (Cobalt camp)
      doc-hans             vein        keeps  94.7%
      los-ricos-south      vein        keeps  94.9%
      la-mina              porphyry    keeps  98.6%
      adelita              skarn       keeps  98.8%
      fremont              orogenic    keeps  99.7%

Capping costs a porphyry nothing and a narrow vein system up to 37% of its metal,
and that is structural rather than a coincidence: in a bonanza vein the high grade
IS the deposit, so the tool that protects a disseminated estimate from outliers is
the tool that deletes a Cobalt-camp orebody. **Nothing said so.** The project page
reported the cap's VALUE in a parameter table and never what it cost.

- **The cap now reports its own cost** — composites held down and the share of
  assayed metal removed — as a `check` flag whenever it exceeds 2%.
- **`outlier_restrict_m`** is the alternative to flattening the peak: a composite
  above the cap informs a block at its FULL measured grade within that distance
  and at the cap beyond it, so the bonanza enriches its own vein instead of being
  smeared across the property or thrown away. Measured in the same space the
  search uses, so a shoot carries along its structure, not across it.

### Measured, and NOT made the default

26 comparable projects, same projects each arm:

| arm | median | med abs log err | within 1.5x | 2x | >10x |
|---|---|---|---|---|---|
| hard cap | 0.937 | 0.410 | 13 | 16 | 1 |
| restrict 15 m | 0.952 | 0.410 | 13 | 16 | 1 |
| restrict 30 m | 0.952 | 0.410 | 13 | 16 | 1 |

Only 9 of 26 move at all; closer on 6, further on 3. That is not evidence. **Hard
capping is standard practice and defensible, so it stays the default** — what was
indefensible was that nothing told a reader a third of the metal had gone, and
that is what got fixed. On Huajoto the option is worth +9.3% contained at 15 m and
+36.3% at 30 m, with **tonnage identical in all three arms**: it is a grade
treatment, not a geometry change.

## The tiers now say what they mean (2026-11-21)

The three confidence tiers were three names and three tonnages, which tells a
reader a classification exists and nothing about what it is or whether the
well-drilled rock is the good rock. The rule behind each tier was already measured
— a distance and a hole count — so it is simply stated, beside the grade in that
tier and the project's own drill spacing:

      Confidence by drill density · drill spacing 324 m
      well drilled        within 25 m of drilling, 3 holes · indicated in character
      moderately drilled  within 46 m of drilling, 2 holes · inferred to indicated
      thinly drilled      within 70 m of drilling, 1 hole  · inferred at best

`CIM_READING` maps each tier to the category it most resembles and `CIM_CAVEAT`
says, every time, that a CIM category is assigned by a qualified person on
continuity, QA/QC, density and metallurgy — not on drill spacing, the only input
MMP measures — so none of it is a mineral resource and none may be reported as
one. The reading is offered for context and must never become an assignment.

It also makes an existing answer legible: Huajoto puts every block in "thinly
drilled" because its drill spacing is 324 m and the top tier needs a block within
25 m of three holes. That was always true and never explicable from the page.

## What would actually be mined (2026-11-21)

`src/minemodelingpro/mining.py`, 19 checks in `scripts/test_mining.py`. Until now
the page answered "what would be mined" with the resource and a depth threshold —
"above 80 m is open pit" — which is not a pit and says nothing about whether the
rock below sits in pieces big enough to mine.

- **`stopes()`** — contiguous volumes above a mining cut-off, 26-connected, kept
  only if they reach `MIN_STOPE_M3` (750 m³) and span `MIN_STOPE_SPAN_M` in their
  two longest directions, so a single string of blocks down one hole is not a
  stope. **Waste trapped inside a stope is mined with it** (`binary_fill_holes`)
  and reported as dilution, because that is the whole point and the thing an
  optimiser would quietly remove.
- **`pit_shell()`** — the smallest pit at a given wall angle containing the ore
  above a cut-off, as a max-plus (grey) dilation of ore depth by a cone. **The pit
  is wider than the deposit**, so it is computed on a padded grid: truncating the
  cone at the orebody's own edge reports a fraction of the rock that has to move
  and a strip ratio near zero on every deposit. Waste is computed geometrically
  from the excavation, not from blocks, for the same reason.

Both are deliberately conservative READINGS and the page says so in as many words:
no mining method, level spacing, pillar, access, cost or recovery has been chosen,
and the pit is a geometric lower bound on the excavation, not an optimised shell.
A Lerchs-Grossmann pit needs prices, costs and recoveries MMP does not have, and a
number that looks like an engineering study and is not one is worse than none.

On Huajoto: 17 stopes, 6.22 Mt at 5.86 g/t with 0.4% dilution; pit 266 m deep,
strip ratio **29.67:1** — which is the honest signal that this vein is not an
open-pit deposit.

*The test that earned its keep:* the excavated volume of a 50 m pit at 45 degrees
is checked against the closed form for a cone, pi r^2 h / 3, to within 15%. The
first implementation passed every behavioural test and failed that one, because it
computed the shell only where blocks existed. MODEL_VERSION 29.

## The grade cap was measuring the wrong thing (2026-11-21)

Jordan: "We have countless 100+ g/t intervals and numerous 1,000+ at langis. What
are you capping it at. Your commentary suggests to me that we are nowhere near
accurate because of excessive capping on all the assays here."

He was right, and the fault is worse than "the default is too tight". The cap was
the **99.5th percentile of every assay in the file**. That sounds like a statement
about grade and is really a statement about **how much barren rock was assayed
beside it**. The same orebody, with the same bonanza samples present throughout:

      database                            p99.5 cap   metal lost
      reported intercepts only (public)     12,167       0.5%
      + 10x as much ordinary rock            7,216      19.2%
      + 100x (a full 1 m assay file)           270      80.5%
      + 1000x                                   15      51.6%

**A client who uploads their whole drill database is punished for it; one who
uploads only their press releases is flattered.** Langis Studio is 602 holes and
144,817 one-metre assay intervals — the third row — against the public Langis page
built from 10 news releases, which is the first. That is the entire explanation for
"nowhere near accurate".

`sanity.cap_grade` takes the SAME percentile over the samples that are **ore** —
at or above the reporting cut-off, else the metal's own `ore.floor` — because
adding barren rock does not change the shape of the mineralised population:

      ore-population cap   12,182 -> 12,107 -> 11,293     metal lost 0.4% - 1.2%
      all-assays cap       12,167 ->    270 ->     15     metal lost 0.5% - 80%

Falls back to the old population below `CAP_MIN_ORE_N` (20) mineralised samples,
because a percentile of nine samples is not a statistic. `MMP_TOPCUT=all` restores
the old rule.

### Why the corpus could not have caught this, and did not

Scored on the comparable projects: **8 of 9 paired results are identical**, the
ninth differs by 0.08%. That is not a weak result, it is the expected one — a
report publishes significant intercepts, so every report-built project IS a
mostly-ore database and the two rules see the same population. **The defect only
exists on a complete assay file, and there are none in the corpus.** This is the
ship-on-mechanism case in its purest form: no measurable harm where it can be
measured, and a proven, severe, one-directional fault where it cannot.

Six checks in `test_assay_ceiling.py` pin it, including the old rule's collapse,
so the defect cannot return unnoticed. 55 checks total. MODEL_VERSION 30.

### Also tried: capping by a sample's share of contained metal

`sanity.cap_by_influence` picks the cap at which no single composite carries more
than `CAP_SHARE` of the deposit's metal. It is principled — that IS what a cap is
for — and it moves the right way as a database grows. It is kept and not used,
because on a small database the arithmetic is brutal: with thirty samples, a 5%
share means no sample may exceed 1.5x the mean, which capped the public Langis at
265 g/t and removed 88% of its silver. A fixed share is the wrong shape for small
n, and making it scale with n reintroduces exactly the dependency on sample count
that this whole section is about removing.

## The stope code was killing the modeller (2026-11-28)

Jordan: "the model isnt loading." It had not loaded since v29 deployed, and the
cause was the stope work shipped in that version.

`stopes()` allocated **six dense arrays over the whole block lattice** — `ore`,
`gg`, `present`, `body`, `lab`, `out_lab`. At Langis's size that is 540 MB:

      lattice 200x120x 80 =  1,920,000 cells   +49 MB
      lattice 400x200x150 = 12,000,000 cells  +126 MB
      lattice 600x300x200 = 36,000,000 cells  +315 MB   (540 MB of arrays)

A client build already peaks near 880 MB on a **1,048 MB** modeler, so that is an
out-of-memory kill. The kernel stops the process without a message, the job dies,
and from the project page a killed build is indistinguishable from a model that
will not load. **It would have died on every rebuild since the version bump.**

Only the three arrays connected-component labelling genuinely needs are dense
now; the label, the extent, the dilution and the grades are all computed on the
**sparse block list** with `bincount` and `minimum.at`/`maximum.at`, which is the
same lesson as `_read_holes` and the data endpoint: *never build a dense
structure the size of the property when the blocks are a sparse list.*
`LATTICE_MAX_CELLS` (40 M) declines outright rather than being killed. Identical
output on Huajoto — 17 stopes, 6,248,812 t, dilution 0.0045 — at 840 MB peak for
the whole build. Four more checks in `test_mining.py` (23), including that a
12 M-cell lattice adds under 220 MB and that an over-size lattice is declined.

**The general rule, now paid for twice:** a feature that is cheap on a report-built
project with a few thousand blocks can be fatal on a client database, and the
modeller gives no error when it dies. Measure new per-block work at client scale
before shipping it, not on the gallery.

**And the pit was the same mistake in time rather than memory.** `grey_dilation`
with a cone footprint is O(cells x footprint), and the footprint IS the pit's
radius, so the cost grew with the square of depth over block size. A cone is a
distance, so it propagates instead: `_cone_dilate` does two raster passes, and
the one-dimensional scan inside each row is exact because the running maximum of
`P[k] + s*k` is the max-plus dilation along that row. O(cells), whatever the
depth:

      300x200x 80, 5 m block, 400 m pit     8.1 s  ->  0.04 s
      600x300x150, 5 m block, 600 m pit     (unusable)  ->  0.08 s

The cone-volume check against pi r^2 h / 3 still holds it honest. MODEL_VERSION 31.

## A cap may not quietly remove the deposit (2026-12-01)

Jordan: "this capping issue is going to be an issue on any project not just this
one. you need to find a proper way to correct things here. refer to how leapfrog
does things."

Right on all three counts. The ore-population fix (2026-11-21) corrected WHICH
samples the percentile is taken over; it did not address the deeper fault, which
is that **truncation is the wrong tool once the high grade is a second
population**. Langis's cap landed at 2,248 g/t and still removed 30% of the
silver at composite scale and 61% at assay scale, because the deposit IS its top
one per cent of samples:

      >= 15 g/t      1,489 samples (3.1%)   93.8% of the metal
      >= 100         470 (1.0%)             87.2%
      >= 1,000       112 (0.23%)            68.5%
      >= 2,248       43                     56.3%
      >= 20,000      6                      32.9%

Fitting a lognormal to the body (p50-p95) and extrapolating: p99 predicts 34 g/t
against 97 observed, p99.9 predicts 200 against 1,895. Two populations, and the
upper one is the orebody.

**`sanity.cap_metal_guard` is the general answer, and it is a budget rather than
a percentile: a cap may not remove more than `METAL_AT_RISK` (10%) of the
contained metal.** Above that it is lifted until it is within budget, and the
note says what it did. Where nothing short of the largest sample satisfies the
budget, capping is abandoned and the flag says to domain the high grade instead
— which is what Leapfrog is built around and what a qualified person does with a
second population. `model3d` then switches **outlier restriction** on
automatically (twice the style's halo, else 20 m) so an uncapped bonanza still
cannot smear across the property.

      Langis-like   p99.5 cap 2,334 removes 60%  ->  lifted to 67,776, removes 10%
      Huajoto Au    cap    113 removes 31%       ->  lifted to    699, removes 10%
      ordinary deposit, no sample dominating      ->  untouched

`sanity.population_break` is in beside it: the log-probability disintegration
point, which is where a second population separates. It is reported, not yet
driving the cap — a first version keyed off the fit window rather than the data
and found a "break" at the window's own edge, so it needs real-population
testing before it decides anything.

## The minimum mining width is a project's to set (2026-12-01)

Jordan: "even if this is high grade stuff, the wireframe needs to include a
mineable width. we cant mine at 1m. thats not how underground works. theres
always going to be some dilution."

`MINE_WIDTH_M` was a module constant at 2.0 m. It is now `mine_width_m`, a
registered parameter; `veins.build` scopes the constant for the duration of a
build and `_build` carries the body, so every vein in that project is opened to
the stated heading width. The geological solid keeps the thickness the core
measured — the two are different objects and the difference is the dilution:

      mine_width_m = 2.0   ore 244,881 m3   mined 255,897 m3    4.3% dilution
      mine_width_m = 4.0   ore 244,881 m3   mined 284,244 m3   13.8% dilution

*Caught while wiring it:* `_mine_width()` asked the module for the constant
AFTER the build had put it back, so the page reported 2 m while the shape had
been opened to 4. It takes the project settings now. The same class of quiet
disagreement between a number and a picture as the fill ratio and the zone
labels before it.

### Still open: the bodies that get no surface

Jordan: "there is still high grade blocks nowhere near a vein that you havent
properly included in a wireframe." On Langis that is 9 of 33 bodies — one or two
intercepts, which cannot be triangulated (`MIN_CONTACTS` 3) and are drawn as the
intercepts themselves. 136 kt at 45.6 g/t, 4.4% of the metal, sits outside every
shape as a result.

The fix is a LENS around such an intercept, and the design is constrained by the
attempt that failed before: drawing a disc **the width of the reach** put
forty-four circles on a 923-hole property and looked like spilled confetti. A
lens must instead be sized by the intercept's OWN measured width (opened to
`mine_width_m`) and bounded along strike and down dip by something modest — half
the drill spacing, which is as far as one hole credits continuity — oriented by
the structural trend. Small and honest rather than a disc. Not built yet.

**Also unresolved, and larger: the block model is 12x the volume of the
wireframe it is modelling.** Langis is 10 x 10 x 6 m blocks against a median 3 m
vein — 45.5 Mt of blocks over 1.39 M m3 (3.79 Mt) of actual vein. That inflates
tonnage, dilutes grade, and is why 17.5% of the metal renders "against the vein"
rather than in it: a 3 m sheet cannot be represented by a 600 m3 voxel. Finer
blocks do not fix it either — they lose metal instead, because rasterising a
surface thinner than the voxel makes the body's volume a property of the grid.
The answer is sub-blocking at the wireframe boundary, which is how every
commercial package handles a narrow vein, and it is the next real piece of work.
MODEL_VERSION 32.

## The answer depends on the grid it was computed on (2026-12-05)

The previous section asserted that the block model is 12x the volume of its own
wireframe and that finer blocks lose metal rather than fixing it. Both halves
are now MEASURED, and the size of the fault is larger than the assertion.

`scripts/blocksize_invariance.py` builds the same project at 12, 8, 5 and 3 m
blocks and reads the whole model's tonnes, grade and contained metal off row 0
of its own grade-tonnage curve. Nothing about the rock changes between the
columns; only the lattice does.

| project | 12 m | 8 m | 5 m | 3 m | span |
|---|---|---|---|---|---|
| langis (Ag) contained | 8.37 M oz | | | 2.50 M oz | **3.34x** |
| langis tonnage | | | | | 2.59x |
| avino-asm (Ag) contained | 9.01 M | 8.12 M | 7.39 M | 6.27 M | 1.44x |
| avino-asm tonnage | 3.13 Mt | 2.79 Mt | 2.52 Mt | 2.11 Mt | 1.48x |
| doc-hans (Au) contained | 56.8 k | 38.3 k | 34.1 k | 27.5 k | 2.07x |
| doc-hans tonnage | 1.38 Mt | 1.01 Mt | 922 kt | 832 kt | 1.66x |

**Median 2.07x, worst 3.34x.** And the diagnostic detail: the GRADE barely
moves (avino 89.4 -> 92.4 g/t across a 4x change in block edge) while the
TONNAGE carries the whole discrepancy. So this is not an estimation error at
all — the estimator is giving about the same grade to about the same ground
every time. It is purely volumetric: a whole block is either in the body or out
of it, so a 3 m vein inside a 12 m block is modelled four times too thick, and
the rasterised volume of a sheet thinner than the voxel is a property of the
voxel.

**The direction matters and it is the opposite of the intuition.** Coarser
blocks report MORE tonnage and MORE metal. Langis's headline is higher at 10 m
than it would be at 3 m, so the figure is inflated by the lattice rather than
suppressed by it. Any claim that a model is "coming in low" has to be made
against a block-size-invariant number, and MMP does not yet have one.

Note also that the 3 m column is not the truth either — the series has not
converged (12 -> 8 -> 5 -> 3 falls monotonically on all three projects), because
as blocks shrink they also start dropping out where the estimator has nothing to
work from. **Neither end of the series is the answer; the answer is the one that
does not move.**

### The fix, specified and not yet built

Partial (percent) block tonnage — report each block's ORE FRACTION instead of
counting it whole — which is how every commercial package handles a narrow vein.
The pieces are in place:

- The true body volume is computable exactly and cheaply from geometry MMP
  already builds: for a sheet it is the sum over the wireframe's triangles of
  area x local thickness. `veins.py` has the reference surface and the
  interpolated thickness; `params.domain` already reports `faces`, `points`,
  `mode` and `thickness_m`. **Capture the mesh before `_keep_mesh` pops it** —
  that mistake has already cost a silent no-op once (see the vein section).
- The fill points cannot supply the fraction by counting. `wireframe` is called
  with `step=max(block, 3.0)`, so the body is sampled AT the block size: a vein
  gets one sample across its thickness whatever that thickness is, which is
  precisely how the thickness information is lost. Re-sampling at a fixed fine
  step is not safe either — `max_points=600_000` would thin a large body and
  corrupt a count-based fraction silently.
- So the tractable first version is a single scale factor per body, not a
  per-block weight: `body_volume_m3 / (n_blocks x block_volume)`. Grade is a
  weighted average and a uniform scale does not touch it, so tonnage and metal
  scale together and the grade is left alone.

**The acceptance test is the table above, flat.** A correct volumetric treatment
gives the same tonnes, grade and contained metal at 12 m and at 3 m. Hold the
work to that and not to whether the headline moved in a welcome direction —
scoring it against the filed statements alone would reward whichever direction
happens to suit the corpus, and the whole point is that one of these columns is
arithmetic rather than geology.

Every tonnage in `model3d` is `n * bt` — a block count times one scalar — at
about ten call sites, plus `mining.py` and the viewer. That is the shape of the
refactor: a per-block weight `w` with every `n * bt` becoming `w.sum() * bt`.

## The wireframe now knows its own volume (2026-12-05)

The correction above needs one number MMP never computed: the volume of the body
it is modelling. `domain.mesh_volume` / `orient_volume` / `sheet_volume` supply
it, and the first thing they did was measure the fault:

| project | wireframe | block model | block / body |
|---|---|---|---|
| langis-brixton-metals | 56,899 m3 | 851,400 m3 | **15.0x** |
| avino-asm | 145,011 m3 | 685,803 m3 | 4.7x |
| doc-hans | 49,560 m3 | 642,796 m3 | 13.0x |
| beatons-creek-nvo | 461,231 m3 | 12,762,700 m3 | 27.7x |

So the "12x" this file asserted was the right order and the wrong number: it is
5x to 28x, and it decomposes into two causes, one of them deliberate. A thin
sheet rasterised onto coarse blocks is most of it; the rest is `body_cells(...,
dilate=1)`, which grows the kept set by one cell in every direction **on
purpose**, so a vein thinner than a block is not lost when its centre falls
outside. That dilation must stay. Which is precisely why the fix is a per-block
ore FRACTION and not a tighter block set: keep every block the vein touches, and
weight it by how much of it is ore.

`params.domain` now carries `volume_m3`, `block_volume_m3`, `block_over_body`,
`volume_from` and `bodies_without_a_solid`. **Reported, not applied** -- the
correction is a change to every figure on every page and belongs with the
invariance test passing, not with the measurement.

### Three ways to get a volume, and why all three are needed

- **`mesh_volume`** -- the divergence theorem, exact for a closed surface and
  meaningless for an open one, so closure AND consistent winding are checked
  (`_watertight`) rather than assumed.
- **`orient_volume`** -- the same integral after re-orienting the mesh by a
  flood fill over face adjacency (two faces agree when they traverse their
  shared edge in opposite directions). This is what the vein builder actually
  needs: its slabs are closed -- 8,836 faces over 4,440 vertices, no open edges
  -- with a few hundred faces inside out, and those subtract from the ones
  around them. **Langis came back as 32,979 m3 for a body of 56,899.** Each
  connected shell is filled and measured separately, because a deposit is many
  veins and a shell that came out globally inverted would otherwise subtract
  itself from its neighbours.
- **`sheet_volume`** -- the integral of thickness over area, for a surface that
  is genuinely open. Refuses rather than guesses when the thickness array does
  not describe those vertices: a wrong-length thickness paired with a mesh
  produces a plausible number out of unrelated data.

Volumes are integrated about the mesh's own centroid, not the origin. Same
answer for a closed surface, but a deposit sits hundreds of thousands of metres
from a projected origin and differencing numbers that large to recover a 3 m
vein loses most of the precision to cancellation. `test_mesh_volume.py` pins
that case (a 400 x 300 x 3 m slab at easting 498,000) along with cubes, a
sphere, a tapering sheet, and every refusal. 30 checks.

### A real bug, found by taking a volume over a mesh nobody had integrated

**`sheet_mesh` stitched its rim with the opposite winding to its own caps.** The
top is `faces` and the bottom is `faces` reversed, so both face outward; the rim
as `(a, b, b+n)` faces INWARD. The result is closed -- every edge used twice --
and inside out along its own edge, so the walls subtract what the caps add: a
400 x 300 x 3 m slab measured **100 m3 instead of 360,000**.

Nothing had noticed because the only consumer was a renderer that lights both
sides. It is fixed, and the old winding is rebuilt inside `test_mesh_volume.py`
and asserted to be caught, because "closed" and "correctly wound" are different
properties and only one of them was ever being checked.

**The lesson is the one this file keeps relearning in a new costume: a geometric
quantity needs an independent check of the same KIND.** Perpendicular against
horizontal residuals cost a day on the vein spine; closed against consistently
wound cost this one. Both times a working mechanism hid behind a confident
number.

## A cap inside its budget is still deleting an orebody (2026-12-05)

Jordan: "this capping issue is going to be an issue on any project not just this
one. you need to find a proper way to correct things here."

`cap_metal_guard` refuses a cap that would remove more than a tenth of a metal
and that guard works -- Langis caps at 6,593 g/t and removes **exactly 10%**.
But inside the budget is not the same as trimming outliers: a tenth of the
silver, taken off the samples that carry the vein, is the deposit being modelled
smaller than it was drilled. The build was already printing advice to a READER
to set `outlier_restrict_m`; there was no reason it could not act on it.

It now does, when the cap removes at least `RESTRICT_WHEN_CAP_TAKES` (0.05) of a
metal and the project has set neither knob. A cap the project's own 43-101
states is left alone -- that is a qualified person's decision, and the first
corpus run was all such projects (Goldboro's report states 80 g/t; the arms were
identical and correctly so). `MMP_RESTRICT=off` restores the old behaviour.
MODEL_VERSION 33.

Measured on Langis (132 holes in this container's bank, 1 restricted composite):

      grade 73.5 -> 78.3 g/t Ag, contained 5.50 -> 5.85 M oz
      blocks 1,419 -> 1,419

**The block count does not move**, which is the point: the metal came back and
stayed in its own vein rather than being smeared across the property. That is
the distinction between restriction and simply raising the cap.

**Shipped on the mechanism, and the population is why.** `scripts/restrict_ab.py`
screens the restricted arm first and only pairs projects the model itself says
can move -- no restriction distance in its params means no composite was ever
treated differently, so the two arms are the same build. Over the first 43
projects with >= 60 holes, **the cap takes >= 5% on about 13% of them and
restriction engages on about 2%**, and almost none of those also carry a filed
statement. So this is a narrow intervention that the corpus cannot score, not a
measured accuracy gain, and it should not be described as one.

## The gallery build cannot lose a night any more (2026-12-07)

Jordan: "if things are not being completed in the nightly runs we need to figure
out a solution to that or the backlog is going to get extremely long."

**Zero `site/` commits between 2026-10-25 and 2026-12-07.** The reuse-and-budget
change of 12-03 did not fix it, which ruled out the explanation this file had
settled on, so three separate causes were addressed rather than one.

**1. What gets built first.** 761 projects, a 35-minute night: a run that cannot
reach the end is the ordinary case, and in the order `assemble()` returned,
every project past the cut-off waited however long its new drilling had sat
there. A MODEL_VERSION bump makes all 761 stale at once, so that queue is the
whole corpus. `build_order` sorts by WHY each project is stale -- sources
changed, never built, behind this code (oldest page first), current -- and on
the live corpus that is **36 with new sources, 186 never built, 539 behind
v33**. The 36 carrying new drilling are now built in the first few minutes of
every night. Ordering the whole corpus costs 1.4 s. `test_build_order.py`.

**2. The budget has to leave room for the rest of the job.** The workflow runs
`closeology_sync`, a shard rebuild and `export` before `build_all`, all inside
one `timeout-minutes: 45`. A 2,100 s budget measured from the start of
`build_all` therefore overruns the job whenever those three take more than ten
minutes, and the runner kills the job before the commit step -- the exact
failure the budget exists to prevent. **1,500 s**, leaving 20 minutes for the
rest. Cheap now that the queue is ordered: the tail of the budget is only ever
version catch-up, which resumes the next night.

**3. And the one that best fits the evidence.** `card_of` and `_index_entry`
were called **unguarded in three places** -- the reuse path, the carry-forward
path after the budget, and the fresh build. One malformed page among 761
projects raised, `build_all` died, and the workflow's commit step never ran, so
pages already written to disk were thrown away on the way out. That is
consistent with runs that **FAILED at 33 to 44 minutes rather than being
cancelled at the 45-minute limit** -- a cancellation lands on the limit exactly;
a failure lands wherever the fault is, and the budget break fires at about 35
minutes and is immediately followed by a carry-forward pass over every page not
reached.

`_fold()` is now the single guarded place where a page becomes a gallery card
and an index entry, and **every step after the per-project loop is wrapped**:
the stale-page sweep, the gallery write, and the index dump (written whole via
`json.dumps` then one `write`, never truncated halfway through a 761-project
file, because Closeology's drill radar deep-links through it). A project that
cannot be folded is named in the log, keeps its page, and is tried again the
next night.

`test_build_order.py` is 27 checks: it drives `build_all` over a stub corpus with
`card_of`, `_index_entry` and `_write_gallery` each failing in turn, and asserts
the run returns AND the model pages are still on disk for the commit step to
pick up.

**Per-project cost, measured properly.** `build_project` is 1 to 15 s on a
sample of 40 (mean ~14 s including a 36 s outlier at 5 holes -- `prince`, worth
a look), so a full catch-up is about 3 hours of compute, roughly 5 nights at 25
minutes. New data no longer waits behind any of it. Earlier figures of 26 to
61 s per project were `build_all(only=[slug])` re-running `assemble()` (24 s)
on every call -- **time `build_project`, not `build_all`, or the measurement is
mostly the corpus load.**

### And then the actual cause, found without the run log

The three fixes above are all real and none of them was the cause. **One
project was killing the entire nightly build, every night, with a SIGKILL.**

`sudbury-area-wm` is 230 located collars scattered over **63 x 53 km** of the
Sudbury basin -- a regional compilation, not a deposit -- carrying a 6 x 5 x 5 m
block size lifted from a report. `mining.py` builds a dense lattice over that
footprint: about 32 million cells. Memory climbs from 1 GB past 5 GB and the
kernel kills the process.

**An OOM kill is uncatchable.** There is no exception, no traceback, no
`except` that can see it and no process left to run one. Every guard in
`build_all` -- the per-project try/except, `_fold`, the budget, the time cap --
is powerless, because the interpreter is gone. The workflow step fails, the
commit step never runs, and the night's pages are thrown away. **A run that
FAILS at 33 to 44 minutes instead of being cancelled at the 45-minute limit is
exactly this signature**, landing wherever that one project sits in the order,
and it is why the 12-03 reuse-and-budget change changed nothing.

How it was found, which is worth keeping: a `faulthandler` stack dump returned
nothing and the shell reported **exit 137**, which is SIGKILL. Setting
`RLIMIT_AS` to 3 GB then turned the kill into a `MemoryError` **with a
traceback** -- "Unable to allocate 488. MiB for an array with shape
(31979772, 2)" -- and the project BUILT, because the mining step is already
inside a try/except. The diagnostic was the fix.

**1. `model3d.cap_address_space()`**, called at the top of `build_all`. An
address-space ceiling at 72% of what the container reports, so a runaway
allocation raises `MemoryError` where the per-project guard can catch it. It is
**not a memory budget and must never behave like one** -- it is a backstop set
well above anything a legitimate build needs (the heaviest peaks near 1 GB) and
below the kernel's own trigger. `MMP_MEM_CAP=0` off, `MMP_MEM_CAP=<MB>` explicit.

**2. `mining.lattice_ok(dims)`**, asked by all three dense entry points.
`LATTICE_MAX_CELLS` was **40 million, which let the worst case straight
through** -- 32 million cells is under that cap and still fatal, because the
cell count was never the cost: a bool lattice is 32 MB, while
`binary_fill_holes` and `label` each want a typed copy and something on the way
out asks for a (31,979,772, 4) float64, 976 MB on its own. Now 8 million. And
`stopes` had been asking since the last OOM while **`pit_shell` and
`ground_from_collars` never had** -- `pit_shell` would have run a nested pass
over 135 million columns before allocating anything.

Measured, with both in place: `sudbury-area-wm` builds in **74 s** -- 202 holes,
261 intervals, 24,348 blocks, a page on disk -- with one line in the log saying
the mining scenario declined. Five projects including it build in 125 s.

**The lesson, and it is new to this file: a guard can only catch what raises.**
Every piece of defensive work in `build_all` assumed failure arrives as an
exception. The failure that actually mattered for six weeks arrived as a signal,
and the first job of any such guard is to make the failure catchable at all.

### How many other projects could do this, and a measurement I got wrong first

16 projects span more than 40 km of modelled collars and 68 more than 20 km;
the widest is maniitsoq-nexm at 42 x 68 km. Those are the rest of the risk set,
and they are now covered by the two guards above rather than by luck. The 40 km
outlier filter in `projects.py` is a RADIUS from the median collar, so a span up
to 80 km passes it legitimately -- which is correct for a property and wrong for
a block model at 5 m, and that gap is the real fault here. Modelling a 50 km
compilation as one deposit is the "a property is not a deposit" problem the zone
splitter exists for, taken past what it can absorb; **what would actually fix it
is a block size derived from the body rather than from the report's parent
block, or declining to model a footprint no deposit has.** Not built.

**Correct the record before it is believed.** My first pass at this measured
spans of 34 trillion metres and reported "corrupt coordinates" in 7 projects
with 302 impossible collars -- and it was measuring holes the pipeline had
already thrown away. `projects.py` sets `_ok` on a collar it placed and clears
it for anything over 40 km from the median, and `build_project` reads
`ds["holes"].values()` filtered on `_ok`. Measured on `_ok` collars only there
are **zero** non-finite coordinates and nothing beyond 68 km. **Any measurement
of a project's geometry has to filter on `_ok`, or it describes data no model
ever saw.** (The one genuine defect in that filter: `math.hypot` on a non-finite
coordinate is nan, and `nan > 40000` is False, so a non-finite collar would
survive it. None exists in the corpus today, so this is a latent hole rather
than a live fault -- worth closing with an explicit `isfinite` test when that
code is next touched.)

## Reasonable backlog / ideas

- Downhole surveys: supported end to end (drill_tables reads survey tables — hole/depth/azimuth/dip, plausibility-filtered; model3d desurveys by minimum curvature; the viewer draws curved paths). As of 2026-09-19 none of the 201 archived reports publish real survey tables, so holes are straight on collar az/dip until a report or feed supplies them.
- Coordinate systems: drill_tables searches every EPSG projected CRS for the report's stated location (UTM, MTM, US state plane in ft, national grids), confirmed by collar-elevation↔DEM fit. Reports in a pure mine grid (e.g. Goldboro, Island Gold) stay local-frame.
- Navigation (2026-10-13): Orbit/Pan buttons bottom-centre, hold space or right-drag to pan,
  grab-the-ground panning, arrow keys/WASD (Q/E up-down), +/- zoom, R reset, flick-to-glide.
- Names: automatic from report covers / release headlines; fix the rest in `data/keep/mmp_project_overrides.json` (`{slug: {name, company}}`, `_merge` to join projects).
- News holes with easting/northing but no zone (~1,900 in the bank) could be placed by borrowing the zone of a report/release for the same project.
- Optionally consume MiningNewsTerminal's pre-parsed intervals to fill releases where geolocation succeeds but assay extraction was thin.
