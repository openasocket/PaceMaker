---
name: pacemaker-audit
description: "Armored 4-layer git telemetry extraction across 1 repo, multiple folders, or 100+ repos with 6 review windows (all-time|annual|quarterly|monthly|sprint|custom): repeatable --root/--roots, overlap deduplication, --all-authors team mode, --exclude, subsystem concurrency, Risk & Technical Debt probes (oversized files, missing CI repos), .neckbeard.json reuse, Maestro detection, fail-closed privacy, and canonical SHA-256 verification via engine/analyze_velocity.py."
---

# PaceMaker Audit (`/pacemaker-audit`)

Use this skill to extract clean, auditable, leak-free git telemetry from **1 git repository**, **a few explicit repos**, **multiple separate folders**, or **100+ repositories** across any review window.

## Step 0 — Mandatory Armored Intake (Ask All 4 Questions Before Scanning!)

Never assume a single workspace root or scan `$HOME` unprompted. Confirm with the user first:

1. **Q1 — Repo / Folder Location(s):** Single repo (`--root <repo>`), explicit repos, multiple folders (`--root <dirA> --root <dirB>` or `--roots <p1,p2>`), or full workspace, plus optional `--exclude <csv>`.
2. **Q2 — Review Timeline & Comparison Baseline:** `--window all-time | annual | quarterly | monthly | sprint | custom`, optional `--year <YYYY>`, `--quarter 2026-Q1` (shorthand `--quarter Q1 --year 2026` also accepted), or `--since <YYYY-MM-DD> --until <YYYY-MM-DD>`, and whether to pair with automatic prior-period QoQ/YoY/SoS comparison or explicit baseline (`--baseline-since`/`--baseline-until`).
3. **Q3 — Output Style:** `--style social | corporate | personal` (determines default privacy posture and downstream artifacts).
4. **Q4 — Scope & Privacy:** Solo (`--authors` / local `git config`) vs. Team (`--all-authors`), and explicit confirmation of `--privacy auto | strict | internal | local` (`social` defaults to fail-closed `strict`; `corporate` uses `internal` for internal repo names or `--privacy strict` for external boards; `personal` uses `local` for local-only fidelity).

## Command

```bash
python3 engine/analyze_velocity.py \
  --root <repo-or-folder-1> [--root <folder-2>] \
  [--roots <p1,p2,...>] \
  --out <output-dir>/data \
  [--window all-time|annual|quarterly|monthly|sprint|custom] \
  [--year 2026] [--quarter 2026-Q1] \
  [--since 2026-01-01 --until 2026-03-31] \
  [--baseline-since 2025-10-01 --baseline-until 2025-12-31] \
  [--authors "Dev Name,dev@example.com" | --all-authors] \
  [--exclude "sandbox,archive"] \
  [--privacy auto|strict|internal|local] \
  [--cutoff 2026-12-31T23:59:59Z] \
  [--verify]
```
*(Canonical quarterly format is `--window quarterly --quarter 2026-Q1`; shorthand `--quarter Q1 --year 2026` is also accepted.)*

## Armored Multi-Root, Window & Edge-Case Guarantees

- Accepts direct git repos (`<path>/.git`) AND parent directories containing 1..N repos interchangeably.
- Deduplicates overlapping roots (e.g., `~/dev` + `~/dev/my-app`) and identical git object stores (linked worktrees / clones) cleanly with zero double-counting.
- Handles single-repo, tiny history (`1–5` commits), empty repo (`0` commits / unborn `HEAD`), shallow clone, detached `HEAD`, zero remotes, zero AI trailers, zero tests, non-ASCII filenames (`core.quotePath=false`), symlink-escape protection, and corrupted/unreadable `.git` checkouts gracefully via structured warnings.
- Computes **Subsystem / Module Concurrency** (distinct top-level code directories e.g. `src/auth`, `crates/core`, `packages/api` active per week & per day) alongside repo concurrency.
- Probes **Risk & Technical Debt** signals (oversized source files and repositories missing CI configuration) for corporate QBRs and personal tidy lists.
- Detects **Maestro** orchestration signals for proof-backed `Built with Crew · PaceMaker + Maestro` (`https://runmaestro.ai`) attribution.
- Automatically ingests existing `.neckbeard.json` and `rustygraphify-out/graph.json` artifacts read-only.

## Mandatory 4 Transparency Layers

1. **Layer 1 (`raw_all_repos`)**: Every commit across every deduplicated checkout discovered across supplied roots. Reported strictly for transparency — never as a solo claim.
2. **Layer 2 (`deduped_all_commits`)**: Globally deduplicated by exact commit SHA across canonical git stores.
3. **Layer 3 (`solo_and_agent_deduped`, Primary Lens)**: Solo developer + owned-repo agent commits (or all non-bot contributors in `--all-authors` team mode).
4. **Layer 4 (`solo_ownership_split`)**: Owned repositories vs. upstream OSS forks paired with the surviving owned live `HEAD` snapshot and structural code complexity.

## Strict vs. Broad LOC Filtering & Fail-Closed Privacy Gate

- Excludes lockfiles, binaries, minified bundles, vendored/build directories, and single-file data dumps (`>5,000` lines).
- Separates **strict `programming_code_lines` / `programming_code_insertions`** from **broad `code_lines` / `code_insertions`**.
- `assert_zero_privacy_leaks` checks **ALL supplied roots**, `Path.home()`, strict repo-identifying fields, and distinctive private repo names — failing closed before write on any leak in `auto` / `strict` modes.

## Self-Test

```bash
python3 engine/analyze_velocity.py --self-test
```
