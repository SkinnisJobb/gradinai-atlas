# tools/site: the website's tools

The product website is `site/` ([ADR 0006](../../docs/oss/adr/0006-website-apart.md)). It is static
files with relative paths: open it with `python -m http.server -d site`. A merge to the default
branch that touches it publishes it (`.github/workflows/site.yml`).

| File | What it does |
|---|---|
| `../../backend/verify_landing_v2.py --site-only` | The rules the page keeps: loads nothing from elsewhere, no inline script or style, its Content-Security-Policy, the sentences that must stay. Run it before a pull request |
| `draw_map.py` | Draws the terrain (`site/img/map/terrain.svg`). `--check` says if the file is current. Needs numpy |

## The screenshots

The screenshots on the website (`site/`) are taken from a fresh, disposable demo
install, never from a real instance. This folder and the
`site-shots` workflow make them again on demand.

| File | What it does |
|---|---|
| `demo_work.py` | `accounts`: the demo person `alex` (owner, shown as "Alex") and the agent `alex-claude` linked to Alex, made by `atlas-admin` in the container. `work`: the demo work, written through the API on top of the seed. `--dry-run` prints the plan and checks it, with no stack |
| `capture.py` | Playwright. Signs in as Alex and captures each slug. `--dry-run` prints every shot's URL, preferences, region and wait conditions, with no browser |
| `../../.github/workflows/site-shots.yml` | Boots the OSS stack from `deploy/oss/.env.example` with `ATLAS_SEED=self`, runs the two scripts, compresses the PNGs, scrubs, and uploads the shots |

## Trigger it

The workflow is manual only (`workflow_dispatch`):

```sh
gh workflow run site-shots.yml --ref master
gh run watch "$(gh run list --workflow site-shots.yml --limit 1 --json databaseId --jq '.[0].databaseId')"
gh run download --name site-shots --dir shots/      # once it is green
```

`--ref <branch>` runs a branch's version of the scripts and the workflow, but GitHub accepts a
dispatch only for a workflow file that already exists on the default branch. So the first run is
a dispatch after this file is merged to `master`; from then on any branch can be run with
`--ref`.

It runs on the stack runner (`<CI_RUNNER>-stack`), the same one as `install-smoke`, one job at a
time: the OSS stack has fixed host ports. Allow about 15 minutes, mostly the image build.

## What it produces

The `site-shots` artifact (kept 14 days), only from a run where every step passed, the scrub
included:

| Slug | Phase | Region | Shows |
|---|---|---|---|
| `fresh-seed-graph` | seed, before any work | graph pane | the Atlas system node and its six parts |
| `backlog-view` | work | work board pane | Backlog view narrowed to the "Hybrid search" epic |
| `history-tab` | work | node panel, 520 px | History of a task: rows by Alex and by alex-claude "on behalf of Alex" |
| `proposal-overview` | work | node panel, 520 px | Overview of a story with alex-claude's pending acceptance proposal |
| `decision-item` | work | node panel, 690 px | Overview of an open decision that waits for Alex: the question, three options with one recommended and why, and the answer box |
| `board-whole` | work | whole window | graph with `atlas-backend` selected, Board view with three epic lanes, node panel collapsed to its bar |
| `my-tasks` | work | dashboard pane, default width | My tasks with seven rows, one in progress at the top |
| `docs-tab` | work | node panel, 640 px | a seed node's document with a rendered Mermaid diagram |

Each slug gives two crops of its region, in the light and in the dark theme (`THEMES`), captured
at 2x in a 1440 x 900 CSS px window unless the shot names its own (`viewport` in `SHOTS`), and
sized to the landing page's fixed frames:

| Crop | Frame | Size |
|---|---|---|
| `<slug>.png`, wide shots (`backlog-view`, `board-whole`, `my-tasks`, `fresh-seed-graph`) | 16:10 | the largest 16:10 rectangle in the region; `board-whole` is the whole 1760 x 1100 window, at 1.5x |
| `<slug>.png`, panel shots (`history-tab`, `proposal-overview`, `decision-item`, `docs-tab`) | 4:5 | as wide as the panel, or as the window's height allows |
| `<slug>-390.png`, every slug | 3:4 | 390 x 520 CSS px |
| `<slug>-dark.png`, `<slug>-390-dark.png` | as above | the same two frames, dark theme |

A wide crop is centred on the shot's focal element (`focal` in `SHOTS`) and never leaves the
region. The phone crop shows either one element of the wide page, scaled down, or the board's own
phone layout (`phone` in `SHOTS`), so it can show less than the wide one: `board-whole-390` is two
columns of two lanes, and `decision-item-390` starts at the options, below the question. The
frames are `WIDE`, `PANEL` and `PHONE` at the top of `capture.py`.
`dom-text/<file>.txt` is the page's visible text at capture time; it is what the scrub step
scanned, and it is there for the reviewer.

The board uses the viewer's system font. The workflow installs Inter and makes it the runner's
system font, because the runner's own (DejaVu) is much wider than what people see. The PNGs are
reduced to 256 colours by `pngquant` with a quality floor.

The demo data, in short (`python tools/site/demo_work.py --dry-run` prints all of it):
three epics, five stories and twenty tasks bound to seed nodes under `atlas-backend`, with statuses
in every column the API can set (to do, in progress, blocked, done); seven open tasks assigned to
Alex, one in progress; one open decision that alex-claude files for Alex, and a blocked task that
waits on it; one pending acceptance proposal by alex-claude; comments by both; status changes and an edit by the agent, so its
history rows name Alex. Every credential is generated in the job and lives only in the job's
0700 directory.

## Refresh the pictures on the site

1. Run the workflow and download the artifact, as above.
2. Look at every PNG at full size. Nothing but demo data may show: no real name, host or count.
3. Copy the PNGs, not `dom-text/`, into `site/img/shots/` under the same names,
   and commit them in a pull request. The page references the slugs, so a new name breaks it.

To change what a shot shows, edit `SHOTS` in `capture.py` (preferences, region, waits) or the
plan in `demo_work.py`, and check the result with each script's `--dry-run` before dispatching.
A wait names the condition the shot shows (rows, the diagram, the selected node); keep it that
way rather than adding delays.

## Run it against your own disposable install

On a machine with Docker, from the repository root, with an install made the same way
(`.env.example`, `ATLAS_SEED=self`, `atlas.example.com` resolving to it, and Chromium trusting
`deploy/oss/secrets/tls/ca.crt`):

```sh
pip install -r mcp/requirements.txt -r tests/requirements.txt
python -m playwright install chromium
export SMOKE_URL=https://atlas.example.com SMOKE_CA=deploy/oss/secrets/tls/ca.crt
export SMOKE_DIR="$(mktemp -d)"
python tools/site/demo_work.py accounts --compose-dir deploy/oss
python tools/site/capture.py --phase seed
python tools/site/demo_work.py work
python tools/site/capture.py --phase work --ids "$SMOKE_DIR/demo-ids.json"
```

Run `demo_work.py work` once per fresh install: task ids are minted, so a second run files the
tasks again. Never point either script at a real instance.
