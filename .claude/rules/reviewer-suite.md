---
paths:
  - "config/arw-pin.json"
  - "tools/arw/**"
  - "tools/tuning/arw_*"
  - "tools/safety/**"
  - "benchmarks/reviewer-suite-v1/**"
---

# ARW Reviewer Measurement Rules

## Current Practice (since 2026-11-22)
- Historical record (2026-11-23): `benchmarks/reviewer-suite-v1/spec-readiness-v2-*/v2.1-key.*` and `spec-readiness-v3-*/v3.1-key.*` (`.md` and `.patch`) are legacy answer-key patches from earlier tuning, kept only so old reports (`reports/v0.1.42/spec-readiness-v3/summary.md`, etc.) remain valid links; do not delete them. Current prompts and answer keys live solely in ARW, and these files are no longer updated.
- ARW is the sole source of Reviewer scenarios, answer keys, execution, and scoring code (user 2026-11-18). This project does not copy or modify ARW source; it references ARW via `config/arw-pin.json` (ARW commit plus fixture tree SHA): `tools/arw/pin.py` checks out that commit (from the local ARW clone, or shallow-fetches if absent) into `.tmp/arw/<commit>/` (detached HEAD; `run` needs a git checkout, so `git archive` is not used) and verifies commit SHA, fixture tree SHA, and a clean working tree; `tools/arw/run.py` runs a single instance (ARW's own `reviewer-capability run` with Strata as provider); `tools/arw/measure.py` runs one cell and saves compact results.
- Scoring goes solely through the ARW entry point (`reviewer-capability score`); this project no longer maintains scoring-upgrade, format-penalty, or blind-judgment pool code. Changing the ARW commit counts as changing measurement design: record it in the pin's `note` first and run a new baseline; old scores are not directly comparable.
- Base prompts follow AGENTS.md Hard Constraint 3: startup prompts are appended server-side by Strata, and `/health` reports the loaded SHA only after model load, so during an instance run `StartupWatch` verifies it on the first reading that sees a loaded model, aborting the instance immediately on mismatch and saving the binding in `binding.json`; scenario prompts may only be appended.
- Tuning tools `tools/tuning/arw_dimension` and `arw_blocks` likewise run against the pinned ARW.
- General measurement rules (warm-up back-to-back runs, staged decision-making, timing) are in [measurement.md](measurement.md).

## v1 Archive
The 4 Reviewer v1 benchmarks (frozen ARW `760007c` snapshot and patches, suite materials, answer-key judgments, format-penalty baseline, scoring r8 rules, v1/v2 runners and plans, multi-model benchmark stats/export code, and full old rule text) were removed from `HEAD` and preserved verbatim in tag `reviewer-bench-v1` (`a0fab1f`; this repo has no remote and is backed up via `kaze-sync`):

    git show reviewer-bench-v1:.claude/rules/reviewer-suite.md
    git show reviewer-bench-v1:benchmarks/multi-model-v1/plan.md
    git checkout reviewer-bench-v1 -- <path>     # restore a specific file to the worktree

Links to these paths in historical reports, `docs/work-history*.md`, and `README.md` resolve against that tag. `benchmarks/reviewer-suite-v1/` keeps only per-scenario-version tuning results and `*-plan.json` (measurement results, not suite materials). In multi-model benchmarks, the two base prompts are attached only to Strata and not to other models (see `benchmarks/multi-model-v1/plan.md` section 3 in tag `reviewer-bench-v1`). The Codex native sandbox gate (`safety_gate`) was archived with frozen ARW; `tools/safety/` retains the Claude Code sandbox gate, Codex compaction gate, and sandbox verification.
