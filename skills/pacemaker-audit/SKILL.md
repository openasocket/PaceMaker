---
name: pacemaker-audit
description: "Armored 4-layer git telemetry extraction across 1 repo, multiple folders, or 100+ repos: repeatable --root/--roots, overlap deduplication, --all-authors team mode, --exclude, subsystem concurrency, strict programming-language LOC filtering, .neckbeard.json reuse, fail-closed private repo redaction, and canonical SHA-256 verification via engine/analyze_velocity.py."
---

# PaceMaker Audit (`/pacemaker-audit`)

Use this skill to extract clean, auditable, leak-free git telemetry from **1 git repository**, **multiple separate folders**, or **100+ repositories**.

## Step 0 — Mandatory Armored Intake (Ask Before Scanning!)

Never assume a single workspace root or scan `$HOME` unprompted. Confirm with the user first:
1. **Target path(s):** Single repo (`--root <repo>`), multiple folders (`--root <dirA> --root <dirB>` or `--roots <p1,p2>`), and optional `--exclude <csv>`.
2. **Contributor scope:** Solo (`--authors` / local `git config`) or Team (`--all-authors`).
3. **Privacy mode:** `auto` (default fail-closed), `strict`, or `open`.

## Command

```bash
python3 engine/analyze_velocity.py \
  --root <repo-or-folder-1> [--root <folder-2>] \
  [--roots <p1,p2,...>] \
  --out <output-dir>/data \
  [--authors "Dev Name,dev@example.com" | --all-authors] \
  [--exclude "sandbox,archive"] \
  [--privacy auto|strict|open] \
  [--cutoff 2026-12-31T23:59:59Z] \
  [--verify]
```

## Armored Multi-Root & Edge-Case Guarantees

- Accepts direct git repos (`<path>/.git`) AND parent directories containing 1..N repos interchangeably.
- Deduplicates overlapping roots (e.g., `~/dev` + `~/dev/my-app`) and identical git object stores (linked worktrees / clones) cleanly with zero double-counting.
- Handles single-repo, tiny history (`1–5` commits), empty repo (`0` commits / unborn `HEAD`), shallow clone, detached `HEAD`, zero remotes, zero AI trailers, zero tests, non-ASCII filenames (`core.quotePath=false`), symlink-escape protection, and corrupted/unreadable `.git` checkouts gracefully via structured warnings.
- Computes **Subsystem / Module Concurrency** (distinct top-level code directories e.g. `src/auth`, `crates/core`, `packages/api` active per week & per day) alongside repo concurrency.
- Automatically ingests existing `.neckbeard.json` and `rustygraphify-out/graph.json` artifacts read-only.

## Mandatory 4 Transparency Layers

1. **Layer 1 (`raw_all_repos`)**: Every commit across every deduplicated checkout discovered across supplied roots. Reported strictly for transparency — never as a solo claim.
2. **Layer 2 (`deduped_all_commits`)**: Globally deduplicated by exact commit SHA across canonical git stores.
3. **Layer 3 (`solo_and_agent_deduped`, Primary Lens)**: Solo developer + owned-repo agent commits (or all non-bot contributors in `--all-authors` team mode).
4. **Layer 4 (`solo_ownership_split`)**: Owned repositories vs. upstream OSS forks paired with the surviving owned live `HEAD` snapshot and structural code complexity.

## Strict vs. Broad LOC Filtering & Fail-Closed Privacy Gate

- Excludes lockfiles, binaries, minified bundles, vendored/build directories, and single-file data dumps (`>5,000` lines).
- Separates **strict `programming_code_lines` / `programming_code_insertions`** from **broad `code_lines` / `code_insertions`**.
- `assert_zero_privacy_leaks` checks **ALL supplied roots**, `Path.home()`, strict repo-identifying fields, and distinctive private repo names — failing closed before write on any leak.

## Self-Test

```bash
python3 engine/analyze_velocity.py --self-test
```
