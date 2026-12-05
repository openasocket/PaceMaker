---
name: pacemaker-executive
description: "Executive and boardroom translation for social/corporate styles: 7-slide LinkedIn carousels, post drafts, QBR packs, and CTO receipts."
disable-model-invocation: true
---

# PaceMaker Executive (`/pacemaker-executive`)

Use this skill when packaging PaceMaker telemetry for CEOs, board members, investors, VPs, or LinkedIn/X audiences across **`--style social`** (external awareness) and **`--style corporate`** (internal QBR / KPI boardroom packs).

## Translation Table (Above the Fold vs. Technical Appendix)

| Raw Git / Internal Term | Plain Executive English (Above the Fold) | Technical Appendix / First Comment A |
|---|---|---|
| `git commits` / `non-merge` (Layer 3) | Verified software updates / shipped increments | All-refs SHA-deduplicated non-merge commits (owned + fork breakdown) |
| `programming_code_lines` | Production source code / strict code added | Strict programming-language LOC (excluding lockfiles/docs/HTML) |
| `Co-Authored-By:` % / `(LB)` | **AI-Assisted Commits** (explicitly attested share) | Explicit `Co-Authored-By:` trailer lower bound (`LB`) |
| `active_repos_count` / subsystems | Parallel products & active subsystems advancing simultaneously | Unique canonical git repositories / active subsystems in window |
| `commits/active_day` multiplier & QoQ/YoY/MoM/SoS delta | Sustained delivery pace multiplier (`1.0×` baseline) & YoY / period delta | Pre-vs-post inflection & QoQ/YoY/MoM/SoS commits/active-day & LOC/active-day |
| `test_touching_pct` | **Automated Tests** / Test Coverage (`+X pts`) | Test-file commit share & vertical-slice co-commit % |
| `median_diff_loc` / `p90` / `LOC/fn` | **Tighter Diffs** (`-Y%` smaller reviewable changes) | Median/p90 diff LOC & function-size structural complexity |
| `revert_rate` | **Rollbacks** (`N× safer` stability) | Revert commit rate across window |
| `WATCH` / `ALERT` / `HEALTHY` / `GREEN` / `AMBER` | *(Internal radar only — NEVER a social hero stat)* | Crew Quality Radar status & Risk/Technical Debt Register |

## 7-Slide Executive LinkedIn Carousel Architecture (`1080×1350`)

Every `--style social` carousel (`exports/linkedin-slideshow.pdf`) MUST follow this exact 7-slide narrative arc and bespoke visual contract — high stat density, distinct visual rhythm on every slide, and zero empty filler:

| Slide | Slide ID | Narrative Role | Required Bespoke Visual & Key Data |
|---|---|---|---|
| **1** | `hook_inflection` | **Executive Hook + Monthly Trajectory Sparkline** | Big YoY or inflection lift (e.g., `12.7× YoY`) + before/after pace + monthly shipping bar/sparkline visual + 4 crisp KPIs. |
| **2** | `yoy_comparison` | **Apples-to-Apples Before vs. After Bars** | 4 horizontal proportional comparison bars (`Prior Period` vs. `Current Window`: Daily Pace, Weekly Output, Active Products/Subsystems, Strict Code Added) with delta badges. |
| **3** | `quality_proof` | **Speed Without Rot — 2×2 Proof Grid** | 4 high-contrast before -> after quality delta proof cards: **Test Coverage** (`+X pts`), **Median/p90 Diff Tightness** (`-Y%`), **Rollback/Revert Rate** (`N× safer`), and **Vertical Slices** (Code + Tests Together). |
| **4** | `parallel_concurrency` | **Wins Showcase** | `wins_showcase` visual: 4 personal+scale milestone win tiles (**Peak Shipping Day**, **Longest Shipping Streak**, **Parallel Delivery Peak**, **Biggest Refactor/Cleanup**) + highlight strip *(horizontal `concurrency_bars` is used on Corporate Slide 5 `corp_portfolio_bandwidth`)*. |
| **5** | `workflow_leverage` | **Workflow Inflection & AI Leverage** | `stage_bars` multi-stage acceleration bars (`Prior Baseline 1.0×` -> `Pre-Inflection` -> `Post-Inflection Peak`) + **Builder Rhythm / Peak 4h Flow** + **AI-Assisted Craft** proof cards. |
| **6** | `stack_and_cadence` | **Production Stack & Cadence** | `language_stack` proportional stacked language composition bar (e.g., Rust / TypeScript / JavaScript) + **Typed Share**, **Code Retention/Survival**, and **Upstream OSS** (or **Longest Streak**) callouts. |
| **7** | `takeaway_cta` | **Executive Synthesis & Takeaway CTA** | 4-row summary scorecard + punchy leadership takeaway + clickable `https://thecrewis.here` attribution banner (adding **`Built with Crew · PaceMaker + Maestro · runmaestro.ai`** linking `https://runmaestro.ai` when Maestro is detected or `--brand-maestro` is passed; `--no-branding` scrubs both). |

## Hard LinkedIn Anti-Slop & Jargon Ban Rules (Non-Negotiable)

Every `--style social` slide deck, hero card, and post draft MUST enforce all five gates without exception:

1. **NEVER render internal operational status labels as a hero stat**: Status flags such as `WATCH`, `ALERT`, `HEALTHY`, `GREEN`, or `AMBER` belong strictly to internal Crew Radar / corporate QBR views — NEVER display them as a giant headline stat on LinkedIn slides.
2. **NEVER leak unexplained shorthand or git plumbing jargon**: Ban `(LB)`, `LOC/fn`, `non-merge`, and raw git plumbing terms on social slides. Always translate to plain executive English: **`AI-Assisted Commits`**, **`Tighter Diffs`**, **`Automated Tests`**, **`Rollbacks`**.
3. **NEVER ship blank/empty-middle slides**: Slides with only a title + 1 sentence floating over a repeated background photo are forbidden. Every slide MUST contain a bespoke data visualization (monthly sparkline/bar chart, proportional horizontal comparison bars, 2×2 delta proof grid, stacked composition bar, or 4-row executive summary table).
4. **NEVER stamp SHA-256 hashes on LinkedIn slides**: Keep all `telemetry_sha256`, `metrics_story_sha256`, and cryptographic receipt stamps strictly in the **Technical Appendix** and **First Comment A** — never on visual slides.
5. **Consistent Denominator Discipline**: Label YoY comparison metrics and post-inflection metrics clearly and consistently so Slide 1 never contradicts Slide 3 (or any other slide). Keep FTE claims conservative — let verifiable YoY multipliers, shipping cadence, and active-product counts lead the headline.

## Companion LinkedIn Post Draft (`--social-copy-out`)

Generate the paired, 100% public-safe LinkedIn post copy directly in Stage 2:

```bash
python3 engine/compute_metrics.py \
  --telemetry <output-dir>/data/raw_telemetry.json \
  --manifest <output-dir>/data/repo_manifest.json \
  --out <output-dir>/data/metrics_story.json \
  --methodology <output-dir>/data/methodology.md \
  --pulse-out <output-dir>/data/crew_pulse.json \
  --store-out .pacemaker.json \
  --style social \
  --social-copy-out <output-dir>/linkedin_post_draft.md \
  [--audience executive]
```

- Produces `<output-dir>/linkedin_post_draft.md` containing:
  1. **3 Style-Matched Hook Options** (zero AI-slop clichés):
     - **`social`**: Option 1 (**Headline Milestones Celebration**), Option 2 (**Personal Rhythm × Orchestration**), Option 3 (**Speed + Craft Legacy**).
     - **`corporate`**: Option 1 (**Audited Velocity & IP Value**), Option 2 (**Boardroom Capacity & Governance**), Option 3 (**Empirical Toolchain ROI**).
     - **`personal`**: Option 1 (**How I Actually Work**), Option 2 (**Personal Wins + Honest Blind Spots**), Option 3 (**Focus vs. Fragmentation**).
  2. **Scannable Executive Body** aligned with the 7-slide carousel denominators and plain-English translations.
  3. **First Comment A (Methodology Note & CTO Receipt)** with exact 4-layer counts, strict vs. broad LOC split, `telemetry_sha256` / `manifest_sha256` / `metrics_story_sha256`, and Technical Appendix pointer.
- **100% Public-Safe**: Honors fail-closed privacy (`--privacy strict`) so zero private repo names, local paths, or unredacted aliases ever enter the draft.

## Style-Specific Executive Packaging Rules

### A. External Awareness (`--style social`)
1. **Lead With Verified Milestones & Workflow Leverage, Not Vanity Volume**:
   - Pair Option 1 (**Headline Milestones Celebration**), Option 2 (**Personal Rhythm × Orchestration**), or Option 3 (**Speed + Craft Legacy**) with flat baseline contrast vs. orchestrated delivery (`N×`), proving that **workflow architecture and builder rhythm — not raw prompt volume — unlock durable leverage**.
2. **Never Hide Quality Behind Speed**:
   - Always pair the headline YoY / velocity multiplier with **Automated Tests** (`+X pts`), **Tighter Diffs** (`-Y%`), **Rollbacks** (`N× safer`), and vertical slices on Slide 3 (`quality_proof`).
3. **Hash-Free 7-Slide Visuals + Two-Tier LinkedIn Packaging**:
   - **Main Post (`linkedin_post_draft.md`) + 7-Slide `1080×1350` Carousel (`exports/linkedin-slideshow.pdf`) + `1200×628` Hero Cards**: Plain-English executive story, bespoke data visual per slide, zero commit SHAs or hashes on slides.
   - **First Comment A (CTO Receipt)**: Exact 4-layer counts, strict vs. broad LOC split, `telemetry_sha256` / `manifest_sha256` / `metrics_story_sha256`, and link to the Technical Appendix.
4. **Proof-Backed Attribution**:
   - Keep clickable **`Built with Crew · PaceMaker`** linking to `https://thecrewis.here` — plus clickable **`Built with Crew · PaceMaker + Maestro · runmaestro.ai`** linking to `https://runmaestro.ai` ONLY when Maestro orchestration is detected in telemetry or `--brand-maestro` is explicitly passed (`--no-branding` scrubs both).
5. **Fail-Closed Zero Private Leaks**:
   - Double-check `linkedin_post_draft.md`, slide captions, and executive summaries against `repo_manifest.json` private aliases before sharing.

### B. Internal KPI / QBR Boardroom (`--style corporate`)
1. **Lead With Period-over-Period Outcomes & Risk**:
   - Open `corporate-report.pdf` and the widescreen `16:9` (`1920×1080`) `corporate-deck.pdf` with **QoQ / YoY / MoM / SoS deltas**, **Complexity & Quality Radar status**, and the **Risk & Technical Debt Register** (oversized files, missing CI repos, `doc_to_code_sprawl_repos` `>=20` `.md` > prod files, `shell_true_calls`).
2. **Board-Safe Privacy Switch**:
   - Use internal repo names (`--privacy internal`) for internal engineering/leadership QBRs; switch to `--privacy strict` when sharing with external boards or investors.
3. **Spreadsheet-Ready KPI Ledger**:
   - Attach `exports/kpi_summary.csv` alongside `.pacemaker.json` so Finance/Ops and `MeasureUp`/`HeadHoncho` can ingest raw period metrics without re-parsing PDFs.
4. **Zero Unqualified Headcount Claims**:
   - Frame the `10–20` IC commits/week FTE throughput range explicitly as a *delivery cadence benchmark*, never as "one person replaced N engineers."
