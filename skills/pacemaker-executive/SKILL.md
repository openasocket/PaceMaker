---
name: pacemaker-executive
description: "C-suite and boardroom narrative translation for social and corporate styles: replace git jargon above the fold with clear business outcomes (delivery pace, QoQ/YoY deltas, product concurrency, quality rigor, risk/debt posture, workflow leverage) while preserving full CTO verification in the Technical Appendix and First Comment A."
---

# PaceMaker Executive (`/pacemaker-executive`)

Use this skill when packaging PaceMaker telemetry for CEOs, board members, investors, VPs, or LinkedIn/X audiences across **`--style social`** (external awareness) and **`--style corporate`** (internal QBR / KPI boardroom packs).

## Translation Table (Above the Fold vs. Technical Appendix)

| Raw Git Term | Executive Framing (Above the Fold) | Technical Appendix / First Comment A |
|---|---|---|
| `git commits` (Layer 3) | Verified software updates / shipped increments | All-refs SHA-deduplicated commits (owned + fork breakdown) |
| `programming_code_lines` | Production source code | Strict programming-language LOC (excluding lockfiles/docs/HTML) |
| `Co-Authored-By:` % | Verified AI-assisted share (lower bound) | Explicit `Co-Authored-By:` trailer lower bound |
| `active_repos_count` / subsystems | Parallel products (or subsystems) advancing simultaneously | Unique canonical git repositories / active subsystems in window |
| `commits/active_day` multiplier & QoQ/YoY delta | Sustained delivery pace multiplier (`1.0×` baseline) & period-over-period delta | Pre-vs-post inflection & QoQ/YoY/SoS commits/active-day & LOC/active-day |
| `test_touching_pct`, `revert_rate`, `risk_register` | Engineering rigor, stability guardrails & tech-debt exposure | Test-file commit %, median diff LOC, vertical slices %, revert %, oversized files & missing CI repos |

## Style-Specific Executive Packaging Rules

### A. External Awareness (`--style social`)
1. **Lead With the Paradox, Not Vanity Volume**:
   - Contrast flat chatbot adoption (`~0.9×–1.1×`) against custom workflow / orchestration inflections (`N×`), proving that **workflow architecture — not chat prompting — unlocks real leverage**.
2. **Never Hide Quality Behind Speed**:
   - Always pair the headline velocity multiplier with test-touching %, median diff discipline, and revert rate.
3. **Hash-Free Visual Slides + Two-Tier LinkedIn Packaging**:
   - **Main Post + `1080×1350` Slideshow PDF (`exports/linkedin-slideshow.pdf`) + `1200×628` Hero Cards**: Plain-English executive story with zero commit SHAs or hashes on slides.
   - **First Comment A (CTO Receipt)**: Exact 4-layer counts, strict vs. broad LOC split, `telemetry_sha256` / `metrics_story_sha256`, and link to the Technical Appendix.
4. **Proof-Backed Attribution**:
   - Keep **`Built with Crew · PaceMaker`** — or **`Built with Crew · PaceMaker + Maestro`** linking to `https://runmaestro.ai` ONLY when Maestro orchestration is detected in telemetry (`--no-branding` removes footer attribution).
5. **Fail-Closed Zero Private Leaks**:
   - Double-check every draft post, slide caption, and executive summary against `repo_manifest.json` private aliases before sharing.

### B. Internal KPI / QBR Boardroom (`--style corporate`)
1. **Lead With Period-over-Period Outcomes & Risk**:
   - Open `corporate-report.pdf` and the widescreen `16:9` (`1920×1080`) `corporate-deck.pdf` with **QoQ / YoY / SoS deltas**, **Complexity & Quality Radar status**, and the **Risk & Technical Debt Register** (oversized files, missing CI repos).
2. **Board-Safe Privacy Switch**:
   - Use internal repo names for internal engineering/leadership QBRs; switch to `--privacy strict` when sharing with external boards or investors.
3. **Spreadsheet-Ready KPI Ledger**:
   - Attach `exports/kpi_summary.csv` alongside `.pacemaker.json` so Finance/Ops and `MeasureUp`/`HeadHoncho` can ingest raw period metrics without re-parsing PDFs.
4. **Zero Unqualified Headcount Claims**:
   - Frame the `10–20` IC commits/week FTE throughput range explicitly as a *delivery cadence benchmark*, never as "one person replaced N engineers."
