---
name: pacemaker-audit
description: "Reproducible 4-layer git telemetry extraction, strict programming-language LOC filtering, AI trailer & orchestration marker detection, fail-closed private repo redaction, and canonical SHA-256 verification via engine/analyze_velocity.py."
---

# PaceMaker Audit (`/pacemaker-audit`)

Use this skill to extract clean, auditable, leak-free git telemetry from any local directory of repositories.

## Command

```bash
python3 engine/analyze_velocity.py \
  --root <workspace-dir> \
  --out <output-dir>/data \
  [--authors "Dev Name,dev@example.com"] \
  [--privacy auto|strict|open] \
  [--cutoff 2026-12-31T23:59:59Z] \
  [--verify]
```

## Mandatory 4 Transparency Layers

1. **Layer 1 (`raw_all_repos`)**: Every commit across every discovered checkout (including worktrees, duplicate clones, and upstream OSS repos). Reported strictly for transparency — never as a solo claim.
2. **Layer 2 (`deduped_all_commits`)**: Globally deduplicated by exact commit SHA across canonical repos, removing worktree and clone double-counting.
3. **Layer 3 (`solo_and_agent_deduped`, Primary Lens)**: Deduplicated commits authored by the local developer (`--authors` or `git config`) plus explicitly attributed local agent commits inside owned repos.
4. **Layer 4 (`solo_ownership_split`)**: Splits Layer 3 into owned repositories vs. upstream OSS forks, paired with the surviving owned live `HEAD` snapshot.

## Strict vs. Broad LOC Filtering

- Exclude lockfiles (`package-lock.json`, `Cargo.lock`, `pnpm-lock.yaml`, `yarn.lock`, `uv.lock`, `go.sum`, etc.), binaries, minified bundles (`*.min.js`, `*.map`), vendored/build directories (`node_modules`, `dist`, `target`, `vendor`, etc.), and single-file data dumps (`>5,000` lines on `.json`/`.csv`/`.svg`/etc.).
- Always separate **strict `programming_code_lines` / `programming_code_insertions`** (Rust, TypeScript, JavaScript, Python, Go, C/C++, Swift, Kotlin, Java, SQL, Shell, etc.) from **broad `code_lines` / `code_insertions`** (which include Markdown, JSON, YAML, TOML, HTML, XML).

## Fail-Closed Privacy Gate (`--privacy auto|strict|open`)

- `strict`: Aliases every non-upstream repo as `Private Project NN (<Primary Language>)` regardless of remote.
- `auto` (default): Marks repos public only when verified via `gh` CLI or explicit OSS remote + `LICENSE`; fails closed and aliases everything else.
- `open`: Preserves repo names for explicitly public/internal-only workspaces (still strips personal home paths and secrets).
- Before writing `raw_telemetry.json`, run the built-in leak verifier asserting zero private repo real names appear in the serialized output.

## Self-Test

```bash
python3 engine/analyze_velocity.py --self-test
```
