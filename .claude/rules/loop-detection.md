---
paths:
  - "benchmarks/loop-detection-v2/**"
  - "tools/loop/**"
---

# Loop Detection Rules

**Deprecated (user 2026-10-11)**: server-side reminders are off by default (enabled only with `X-Loop-Reminder: on`), base prompts omit the loop-detection section by default, and neither is recommended. Detector improvements have stopped; known limitations (false positives from long workdir paths, `MIN_TERMS` dropping low-diversity degenerate loops) are documented only and not fixed. After an observation period with no obvious repetition, the user will trigger removal of reminders, detector, loop-detection prompt section, old guard tools, and their tests together. The notes below are for offline review only; iteration is stopped and resuming it requires separate agreement.

Offline review follows `benchmarks/loop-detection-v2/protocol.md` (detector constraints, corpus) and `scoring-contract.md` (v7 scoring contract). The dev/val split is in `split.json` (all re-randomized, seed 33688: dev 165 sessions / 117 groups, val 70 sessions / 39 groups; sessions sharing the same initial task stay on the same side); the validation set is never read or replayed. Mechanical rules only issue reminders and never reject calls or interrupt tasks (user 2026-10-10); the CPU small-model and Strata-judge routes are closed, see [closure report](../../reports/v0.1.41/loop-strata-judge/summary.md).
