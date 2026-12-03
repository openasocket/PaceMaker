# Copilot Instructions — PaceMaker (`Cadence Carl / Cadence Clara`)

Follow `AGENTS.md` in the repository root for every task.

## Core Gates & Guardrails

- **`Reproducible-Telemetry`:** Extract 4 transparent git layers (`raw_all_repos`, `deduped_all_commits`, `solo_and_agent_deduped`, `solo_ownership_split` owned vs. upstream forks), deduplicate worktrees/clones by exact commit SHA, exclude lockfiles/binaries/minified/vendored/oversized dumps, separate strict programming-language LOC from broad LOC, and emit canonical SHA-256 digests (`telemetry_sha256`, `manifest_sha256`, `metrics_story_sha256`).
- **`Inflection-Verified`:** Anchor every productivity multiplier against the developer's own `1.0x` pre-AI baseline (never raw commit volume alone), detect era changepoints statistically, avoid pre-break time-window contamination in flywheel/ROI calculations, and measure before-vs-after quality alongside velocity (test-touching %, median diff size, doc %, deletion/refactor ratio, revert rate).
- **`Privacy-Closed`:** Fail closed on private or unverified repositories (`--privacy auto|strict`), alias every private repo before serialization, run an automated leak check before writing public telemetry or HTML reports, and never emit raw personal paths, emails, secrets, or private repo names.
- **Single-Owner Store & Wire Envelope:** `.pacemaker.json` is PaceMaker's sole-owner store. Emit canonical `[PACEMAKER-AUDIT]` envelopes and hand off read-only verification to `pacemaker-auditor`.

## Skills in `skills/`

- `pacemaker` — Master workflow: audit git workspace -> detect tool/harness inflections -> build Executive or Technical interactive HTML report + 10-chapter Wrapped deck + 2x DPR LinkedIn visual cards + independent red-team verification.
- `pacemaker-audit` — 4-layer git telemetry extraction, strict programming LOC filtering, fail-closed privacy redaction, and SHA-256 receipts.
- `pacemaker-inflection` — `1.0x` baseline anchoring, changepoint detection, and before-vs-after tool/orchestrator impact on volume, velocity, and quality.
- `pacemaker-report` — Dark/Light editorial HTML report, 10-chapter Spotify-Wrapped Year-in-Review, and `2x` DPR Chrome CDP LinkedIn stat card export.
- `pacemaker-executive` — C-suite / non-technical executive narrative translation (zero git jargon above the fold, full CTO verification in Technical Appendix / First Comment A).
