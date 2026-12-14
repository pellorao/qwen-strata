# Agent Operational Rules

Rules that this project's runtime depends on—originally written only in local user-level `~/.claude/`—expressed in harness-agnostic form for harnesses lacking those user-level rules (such as Codex). Claude Code on this machine continues reading user-level rules; if the two overlap or diverge, user-level rules govern Claude Code.

This file contains rules only; personal preferences (conversation language, reply length, etc.) belong in each harness's user-level instructions.

## Status Page

One page per project, rendered from the hub's `.status/status.txt` (outside this repo). Modify solely via `~/.claude/status/status.py` (`set`/`done`/`rm`/`order`/`list`; see script header for usage—it timestamps each item and re-renders); never edit data files by hand.

- Sections: `decide` (awaiting user decision), `know` (user must know), `now` (in progress), `queue` (all pending items, prioritized via `order`), `done`. Keep current state only; do not accumulate history.
- IDs are unique across all sections: running `set` on an existing ID moves it to the new section, so `decide` and `now` for the same task must use different IDs.
- Each item should clearly state what belongs in a chat report: conclusions, significance, key data, deviations, remaining items, and file/report paths. Multi-line markdown (lists, `|` tables, bold, `code`) is supported.
- Each `decide` item is self-contained: background, options, recommendation—never "see doc X". Delete after the user replies; delete a `know` item after the user confirms reading it.
- Put work status, decisions, and must-know items on the status page; chat replies only answer the user's question or note what changed on the status page.

## Push Notifications

Command: `~/.claude/hooks/stop-notify/push.sh "<one-line message>"`, run before the turn's final reply. If no title is passed, the script uses the session title, falling back to the directory name; under Codex or Antigravity where no session title exists, it uses the directory name.

- When to push: a `decide` item was added or updated this turn; the user is asked to perform a manual step this turn; or a non-user-triggered turn (background check, task completion) ends with results, failure, or a new `know` item.
- State which task and what the user needs to do, e.g., `"Code Spec Q3×5 complete, 1 item for your decision"`. Use `"for your awareness"` (`待你知悉`) for `know`; use `"for your decision"` (`待你决定`) only for `decide`.
- Pushes go through the public `ntfy.sh` server: never include credentials, private configs, file contents, or measurement data in messages.

## User Manual Steps

When a step requires the user's hands-on action (opening or editing a file, approving UAC, entering a value), explain clearly what the user must do and obtain explicit agreement before starting. A wait the user never noticed will never end.

## Long-Running Background Tasks

Handle model runs, deployments, long tests, and polling as long-running background tasks rather than relying on session liveness:

1. Launch detached via `setsid nohup <command> > <log> 2>&1 &` and record the PID of every persistent process.
2. Tasks write progress into a progress file under `.tmp/<work>/`; the run plan (`run-plan` skill) goes here too, and the status page `now` item gives its path.
3. While the task is alive, inspect the process and progress file at least every 20 minutes to catch stalls early. Use the harness's timer mechanism if available; otherwise poll at intervals within the current turn. Session interruption does not affect the task; the next session resumes from the progress file.
4. Stop any process needed for a step by PID once that step ends (success or failure); before reporting, list any still-running processes and confirm none remain.
5. If the user calls a halt, stop the task immediately and confirm leases, locks, and processes are all released.

Clean up unneeded background processes and temporary files promptly; before deleting, list and verify per AGENTS.md Hard Constraint 1 "Verify before deleting".

## Codex CLI Scheduled Tasks

When Codex CLI needs future to-do reminders, timed wakeups, or idle periodic checks, read [Codex CLI scheduled wakeups](codex-cli-scheduling.md). Timers may only call `codex queue` to deliver into an existing open session, never `codex exec` or `codex resume` to start a new session; on clean CLI exit, that session's timers must be cleaned up.

## Independent Review

Important decisions under AGENTS.md Hard Constraint 1 (freezing, changing default parameter values, deployment, changing measurement design) require an independent opinion first:

- Open a separate read-only session with a model and reasoning effort no lower than Main's. Under Codex use `codex exec --sandbox read-only` with model and `model_reasoning_effort` at least equal to the current session; under Claude Code use the Agent tool to launch a new agent; under Antigravity use `invoke_subagent` (`TypeName: "research"`, running in a read-only sandbox).
- Hand the reviewer only the code, data, and problem itself, without Main's conclusion, to avoid anchoring.
- The review session only gives its opinion and does not edit files; Main synthesizes both views and executes, recording both views and the outcome in the task's report.
- When a change involves user-set measurement targets or design rules (AGENTS.md Hard Constraint 1), post a `decide` item on the status page (pushed per Push Notifications above) while advancing other unblocked work; if unanswered within 30 minutes, follow the independent review steps above, execute, and mark as pending user review.

## Quota

- Quota is governed by the hub-level plan (`~/.claude/docs/agents.md` Quota check); this project does not make quota decisions locally.
