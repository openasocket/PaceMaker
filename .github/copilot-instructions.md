# Copilot Instructions — PaceMaker (`Cadence Carl / Cadence Clara`)

Follow `AGENTS.md` in the repository root for every task.

## Step 0 — Mandatory 4-Question Armored Intake

Never assume a single workspace root or blindly scan `$HOME`. Before scanning, ALWAYS ask for:
1. **Q1 — Repo / Folder Location(s):** 1 repo, explicit repos, multiple folders, or full workspace (`--root` repeatable / `--roots`, `--exclude`).
2. **Q2 — Review Timeline & Comparison Baseline:** `--window all-time | annual | quarterly | monthly | sprint | custom`, `--year`, `--quarter`, `--since`/`--until`, automatic prior-period QoQ/YoY/SoS comparison vs. explicit `1.0×` baseline.
3. **Q3 — Output Style (`--style social | corporate | personal`):**
   - `social`: dark editorial magazine, `1080×1350` `linkedin-slideshow.pdf`, `1200×628` hero cards, Wrapped, hash-free strict privacy, `Built with Crew · PaceMaker` (or `+ Maestro` linking to `https://runmaestro.ai` when Maestro orchestration is detected).
   - `corporate`: light-first boardroom dashboard, `corporate-report.pdf`, `16:9` (`1920×1080`) `corporate-deck.pdf`, `kpi_summary.csv`, `.pacemaker.json` pulse, QoQ/YoY deltas, Complexity & Quality Radar, Risk & Technical Debt Register (oversized files, missing CI repos), internal repo names (or `--privacy strict` for external boards).
   - `personal`: warm craft journal (`index.html`), Window Wrapped (`wrapped.html`), Obsidian/Notion-ready `personal_retrospective.md`, chronotype & sustainability/burnout gauge, craft evolution vs. past-self, personal bests, private self-coaching tidy list, marked *"Local Personal Copy — Switch to `--style social` Before Sharing"*.
4. **Q4 — Scope & Privacy:** Solo (`--authors`) vs. Team (`--all-authors`), with style-driven privacy default explicitly confirmed.

## 4 Core Gates & Guardrails

- **`Reproducible-Receipt`:** Extract 4 transparent git layers + weekly/daily Subsystem Concurrency + Risk/Tech-Debt probes via `engine/analyze_velocity.py` (armored for 1 repo, multiple folders, or 100+ repos), deduplicate overlapping roots/worktrees/clones by exact SHA, exclude lockfiles/binaries/minified/vendored/oversized dumps, separate strict programming LOC from broad LOC, and emit canonical SHA-256 digests.
- **`Inflection-Verified`:** Anchor multipliers to the developer's own `1.0×` baseline (or honest `baseline_only` on short histories `<10` commits / `<4` active days) and window-isolated QoQ/YoY/SoS comparisons, avoid pre-break time-window contamination, and separate `Pure Orchestrator` vs. `Crew + Orchestrator` eras.
- **`Privacy-Closed`:** Fail closed on private/unverified repositories in `social` / `--privacy strict` / `--privacy auto` modes (zero private repo names, supplied roots, personal home paths, emails, secrets, or hashes on social slides); label `personal` outputs clearly as local-only.
- **`Quality-Guarded`:** Evaluate all 6 Crew Quality Radar signals + Risk & Technical Debt Register (oversized files, missing CI repos), update `.pacemaker.json`, and emit `[PACEMAKER-PULSE]` handoffs to `HeadHoncho`, `NeckBeard`, `MeasureUp`, `PropellerHead`, and `EdgeLord`.

## 6 Skills in `skills/`

- `pacemaker` — Master workflow: 4-Question Armored Intake -> 4-layer windowed audit -> Quality Radar & inflection -> 3-style (`social` / `corporate` / `personal`) deliverables -> red-team verification.
- `pacemaker-pulse` — Crew's internal Quality & Velocity Health Radar (`[PACEMAKER-PULSE]` + `.pacemaker.json` + Risk/Debt hotspots + Crew persona alerts).
- `pacemaker-audit` — Armored multi-root/single-repo 4-layer git telemetry, 6 window presets, subsystem concurrency, `--all-authors`, `.neckbeard.json` reuse, Maestro detection, fail-closed privacy, and SHA-256 receipts.
- `pacemaker-inflection` — Adaptive `single-repo`/`few-repos`/`multi-repo-portfolio` analytics, QoQ/YoY/SoS & `1.0×` baseline or `baseline_only`, Quality Radar, Risk Register, Personal craft/burnout metrics, and 10-chapter Wrapped payload.
- `pacemaker-report` — 3-style report & export builder (`social` `1080×1350` Slideshow PDF + `1200×628` cards, `corporate` report + `16:9` deck + CSV, `personal` craft journal + `personal_retrospective.md`).
- `pacemaker-executive` — C-suite & boardroom narrative translation for `social` (LinkedIn/X + First Comment A CTO receipt) and `corporate` (QBR/KPI packs).
