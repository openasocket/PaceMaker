---
name: pacemaker-executive
description: "C-suite and non-technical executive narrative translation: replace git jargon above the fold with clear business outcomes (delivery pace, product concurrency, quality rigor, workflow leverage) while preserving full CTO verification in the Technical Appendix and First Comment A."
---

# PaceMaker Executive (`/pacemaker-executive`)

Use this skill when packaging PaceMaker telemetry for CEOs, board members, investors, VPs, or LinkedIn audiences who care about **engineering leverage and delivery reliability** rather than raw git internals.

## Translation Table (Above the Fold vs. Technical Appendix)

| Raw Git Term | Executive Framing (Above the Fold) | Technical Appendix / First Comment A |
|---|---|---|
| `git commits` (Layer 3) | Verified software updates / shipped increments | All-refs SHA-deduplicated commits (owned + fork breakdown) |
| `programming_code_lines` | Production source code | Strict programming-language LOC (excluding lockfiles/docs/HTML) |
| `Co-Authored-By:` % | Verified AI-assisted share (lower bound) | Explicit `Co-Authored-By:` trailer lower bound |
| `active_repos_count` | Parallel products advancing simultaneously | Unique canonical git repositories active in window |
| `commits/active_day` multiplier | Sustained delivery pace multiplier (`1.0x` baseline) | Pre-vs-post inflection commits/active-day & LOC/active-day |
| `test_touching_pct`, `revert_rate` | Engineering rigor & stability guardrails | Exact test-file commit %, median diff LOC, deletion ratio, revert % |

## Editorial & Social Draft Rules

1. **Lead With the Paradox, Not Vanity Volume**:
   - Contrast flat chatbot adoption (`~0.9x–1.1x`) against custom workflow / orchestration inflections (`Nx`), proving that **workflow architecture — not chat prompting — unlocks real leverage**.
2. **Never Hide Quality Behind Speed**:
   - Always pair the headline velocity multiplier with test-touching %, median diff discipline, and revert rate.
3. **Zero Unqualified Headcount Claims**:
   - Frame the `10–20` IC commits/week FTE throughput range explicitly as a *delivery cadence benchmark*, never as "one person replaced N engineers."
4. **Two-Tier LinkedIn Packaging**:
   - **Main Post + Carousel**: Plain-English executive story + `2x` DPR visual plates.
   - **First Comment A (CTO Receipt)**: Exact 4-layer counts, strict vs. broad LOC split, `telemetry_sha256` / `metrics_story_sha256`, and link to the Technical Appendix.
5. **Zero Private Leaks**:
   - Double-check every draft post, carousel caption, and executive summary against `repo_manifest.json` private aliases before sharing.
