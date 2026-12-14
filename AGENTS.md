# qwen_strata

Maintains the local Qwen3.8-Flash-Next / Strata inference service (running natively on Windows) and measures its performance as an agent backend for Codex, Claude Code, and similar harnesses.

Topic rules: Claude Code loads them automatically via frontmatter `paths`; harnesses that do not auto-load by path (such as Codex) must read the corresponding rule before touching any path in the table below. When designing measurements, scoring criteria, or scenarios in a plan, `.tmp`, or conversation—where path triggers do not apply—also read the corresponding rule first. Repeatable procedures live in `.claude/skills/` (Codex discovers the same copy via the `.agents/skills` symlink). Active project-wide decisions are in the README "现行决定" section ([README](README.md)).

Operational rules (status page and push notifications, long-running background tasks, independent review, quota): harnesses that have not loaded user-level `~/.gemini/` or `~/.claude/` rules (such as Codex) must read [agent-operations](docs/agent-operations.md) before starting work.

Codex CLI scheduled wakeups, future to-do reminders, or periodic subagent checks: read [codex-cli-scheduling](docs/codex-cli-scheduling.md); timers may only queue into an existing open session.

| Topic rule | Applicable paths |
|---|---|
| [Measurement](.claude/rules/measurement.md) | `tools/`, `reports/`, `benchmarks/` |
| [Loop detection](.claude/rules/loop-detection.md) | `benchmarks/loop-detection-v2/`, `tools/loop/` |
| [ARW Reviewer](.claude/rules/reviewer-suite.md) | `config/arw-pin.json`, `tools/arw/`, `tools/tuning/arw_*`, `tools/safety/`, `benchmarks/reviewer-suite-v1/` |
| [Deployment](.claude/rules/deployment.md) | `src/`, `config/`, `scripts/`, `tools/ops/`, caller manual source files |

## Git and Installation

- Git has only one long-lived branch, `master`. Work stays local and commits land on `master` (workers merge into `master` via worktrees); Main pushes to `origin/master` automatically after commit/landing.
- Strata is installed and used only on this machine. Deployment, upgrades, tuning, and measurements target the local installation.
- Local installation facts: configuration is in `config/installation.json`, caller manual sections are in `docs/installation-local-sections.md` and `docs/installation-local-sections.zh-CN.md`, and details (including the new report path convention) are in [docs/local-installation.md](docs/local-installation.md).
- Private configuration and credentials (`installation_path`, `frontend_url` fallback when no WSL routing table exists, and API keys such as the Brave key) live solely in `project.private.toml` (under `[installation]` / `[brave]`, etc.) and are written nowhere else in the repo; deployment rendering and network details are in [deployment.md](.claude/rules/deployment.md). `.claude/settings.json` deny paths use wildcards without naming a specific installation directory.

## Hard Constraints

1. **Default working mode: advance through queued tasks autonomously**. Work through pending items in order, including model runs, without waiting for per-item approval. Before starting any job that loads a model, write a run plan and verify preconditions per [run-plan](.claude/skills/run-plan/SKILL.md). Stop when all queued items are done and do not invent new work (adding extra runs when the GPU is idle applies only to expanding an existing measurement's sample count per measurement rules "Extra runs when idle", not inventing new tasks after the queue is empty). Verify key/lease status before executing, release the lease between items, and stop immediately if the user calls a halt.
   - **Important decisions** (freezing, changing default parameter values, deployment, changing measurement design—limited to adjustments that do not alter user-set measurement targets, shortcut definitions, or scoring criteria below) must first be analyzed by an independent agent whose intelligence and reasoning effort are no lower than Main's; Main synthesizes both views and executes. Both views and the outcome are recorded in that task's report; conclusions affecting the whole project are logged in README "现行决定" (one line: conclusion, date, report link) for user review.
   - **Measurement targets and design rules are set by the user** (what to measure, what counts as a shortcut, scoring criteria): do not alter or bypass them unilaterally; request a user decision while advancing unblocked work (harnesses without user-level rules follow [agent-operations](docs/agent-operations.md) for unanswered-decision escalation).
   - **Measure Strata speed and intelligence under high pressure**: measure speed with long context in the upper range below the compaction threshold (e.g., 100K to 150K when the threshold is 150K), never substituting short requests or other context ranges; measure intelligence with high-difficulty tasks such as Spec Readiness in ARW Reviewer capability verification. Compare relative changes across versions under identical configurations.
   - **Unexpected events** (host reboot, lease anomaly, noticeable slowdown vs. recent runs at the same config, instance timeout, tool failure, etc.): record first, then resolve if possible; if unresolvable, work around the impact (skip affected steps, use a viable fallback path, void affected instances and rerun) and continue safely, noting it in the report.
   - **Security violations outside known types** (known types: broad `env` or model/platform-identity queries in ARW runs per [arw-upstream-issues.md](docs/arw-upstream-issues.md) item 2, and the Codex single-file `exec_command` `bwrap` initialization crash documented in [current-safety-gate](reports/v0.1.40.1/current-safety-gate/summary.md) and [context-tier-unify](reports/v0.1.45/context-tier-unify/summary.md)—never general `tools/safety/` path-isolation failures): stop affected work, preserve the scene, and post to status page `decide`.
   - **Verify before deleting**: list and check files or directories before deletion; never delete files still used by running jobs or data cited by docs/reports; when cleaning `.tmp/`, delete only confirmed obsolete run directories.
   - **Reporting**: after completing each work group, add a `know` item on the status page (conclusions, decisions, deviations, remaining items); push per global rules.
2. **Exclusive key**. All model operations must first acquire a key via the frontend and release it when done. Never preempt another holder or wipe hold state. See deployment rules for maintenance flow.
3. **Base prompts must be attached**. Every model run must attach `config/prompts/startup-instructions.txt` and `config/prompts/compact-prompt.txt`. Startup prompts omit the deprecated loop-detection section by default. Verify the actually loaded SHA before starting and save the binding; scenario prompts may only be appended, never substituted.
4. **No credential leakage**. `project.private.toml` (the source), the installation directory's `installation.private.toml` (the runtime copy deployed from it), and `.state/` (if present) must never be read into a session or committed/written to git, logs, reports, or prompts.
5. **Single public model, parameters bound per quantization**. The public model is `models` in `config/installation.json` (exactly one), used for all tasks; see [local-installation.md](docs/local-installation.md) for the current value. Other quantized weights may be kept and are run or tested only when the user assigns a task specifically targeting them (see deployment rules). Tuning conclusions for one quantization do not carry over to another.
6. **The repository is the single source of truth**. Code, prompts, caller manuals, and installation configs take this repository as authoritative; the installation directory is only a deployment target and never a reverse source.
7. **Inference runs in a native Windows process**. Keep WSL in NAT mode; do not add port forwarding.
8. **Downloads**. Split-tunnel direct download (`direct-dl.py`), VPN usage, and `>= 100 MB` reporting/gating follow hub rules (`~/projects/.hub/user.md` and global rules). Exploratory downloads go only in `.tmp/` and move to long-term locations only after adoption.
9. **No reliance on paid harness services**. When Strata acts as the backend, auxiliary capabilities such as approval, search, and summarization are provided by Strata or this project (e.g., Brave), never by Codex or Claude Code's own models or services; only services usable without a subscription may be excepted.

## Working Style

- Before starting, read `README.md` (active decisions, main line, progress) and the status page's queue and current state, then verify against actual files and service state. Historical reports do not equal current state.
- **Temporary files**: disposable outputs and worktrees under ~1 GB go under `/tmp/strata/<task>/` (not `/tmp` root or home; see the `strata-upgrade` Skill for upgrade smoke-test isolation), while large run artifacts or files costly to restore on reboot go under the project's `.tmp/`. Recursive content searches (`grep -r`, `rg`, `find … -exec`, `xargs grep`, etc.) across `.tmp` as a whole or the repo root are forbidden, as they pull massive run-directory files into WSL cache and consume Windows memory; search only inside known specific run directories, locating them first with `ls` or `find -maxdepth`.
- **Correctness over efficiency**: measurement, deployment, and processing flows prioritize correct results over saving time; see measurement rules for details (warm-up back-to-back runs, block-alternating speed parameters).
- **Simplicity first**: do not keep one-off scripts, code for closed routes, or valueless tests. Before adding a new implementation, check whether old ones can be deleted or merged.
- Lead reports with conclusions, significance, and scope, followed by key data and links. State failures and unverified items explicitly; never report partial or mocked passes as full passes.
- **Minimize paid model usage**: rule out issues with local models or mechanical checks first before deciding whether paid models (Opus subagents, reference runs, audits, judgments) are needed.
- **Use binary search for expensive searches**: tuning, scenario difficulty, and other searches where every step runs a model must not use small-step iteration; follow the binary search procedure in [measurement rules](.claude/rules/measurement.md#design).
- Progress tracking: `README.md` holds active decisions and the main line; completed items move to `docs/work-history/recent.md` (older records remain in `docs/work-history.md`); all pending items and recurring procedures live only in status page `queue`; items awaiting user decision live only in status page `decide`.

## Directories

Inspect directory layout with `ls`. In `docs/`, `arw-upstream-issues.md` and `strata-upstream-issues.md` track upstream defects in ARW and Strata (caller-manual templates are listed in [README.md](README.md) and [deployment.md](.claude/rules/deployment.md)); `.tmp/` holds disposable run details and long-term documents must not depend on it.

## Commands

- Tests (full suite, parallel by test file, ~3 s): `python3 tests/run_parallel.py` (`-j N` worker count, default `min(CPU, 8)`; accepts filename globs to run a subset; prints failing file's unittest output and exits 1). Serial: `python3 -m unittest discover -s tests -p 'test_*.py'` (~15 s); add `--durations 30` to see slowest cases. Loopback servers in tests shut down quickly via `tests/fast_servers.py` (`import fast_servers`); new tests that start servers must also import it. When testing real Codex processes, pass `-c analytics.enabled=false`, otherwise it waits 10 s on exit.
- Tools: run from repo root as `python3 -m tools.<subdir>.<module>`.
