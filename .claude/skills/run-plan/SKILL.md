---
name: run-plan
description: Write a run plan and verify preconditions before starting any job that loads a Strata model (benchmark, tuning, smoke check, pilot run).
---

# Run Plan

Before starting, write the plan following the structure below into the job's progress file (`.tmp/<work>/`), post its path in the status page `now` item, and proceed directly. The plan fixes conditions and stopping points in advance for pre-run verification and post-run review; its purpose, scale (including extra-run target count), and stopping conditions are carried into the final report.

1. **Purpose**: what question this set of runs answers and where the conclusions will be used.
2. **Model**: quantization, Strata version, Codex / Claude Code version.
3. **Fixed conditions**: engine parameters, reasoning effort and budget, context window and compaction threshold, prompt file SHAs (Hard Constraint 3); verify actual loaded values item by item before starting.
4. **Candidates or dimensions**: what is being compared and each condition's values.
5. **Scale**: valid instance count (per measurement rules; also state the target count for idle extra runs here), expected request count, number of model loads.
6. **Estimated duration**: broken down into prep, execution, checks, and reporting, citing measured values from comparable historical reports.
7. **Preconditions**: required safety evidence, tool preparation, and status of zero-model preflight checks.
8. **Stopping conditions**: when the job is complete, and when to stop extra runs or change direction; record any deviations from the plan and explain them in the report.
