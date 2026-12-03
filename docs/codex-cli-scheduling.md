# Codex CLI Scheduled Wakeups

This rule applies only to Codex CLI. The CLI has no Scheduled management UI and cannot be restarted by a timer after exiting; therefore timers may only queue messages into an **existing open session**, never invoke `codex exec` or `codex resume`.

## Rules

- The user keeps Codex CLI/TUI open. After the CLI closes, sessions are not resumed and missed ticks are not backfilled.
- Obtain the session UUID from `$CODEX_THREAD_ID`. Always use the full UUID, never a session name that could collide.
- Timers only execute `codex queue --thread <UUID> --message <text>`. Queued messages become the next turn after the current turn finishes, never steering or interrupting a busy Main.
- Scheduled checks are handled only when Main is idle. On wakeup, inspect the target task or subagent: if still running, schedule the next check and end the turn; if finished, summarize and stop; if the task no longer exists, do not recreate the timer.
- A systemd timer triggers messages via an external clock; the Codex session remains owned by the original CLI process. The timer is not a new Codex session.
- The helper fixes timer `AccuracySec` to 1 second so systemd's default 1-minute accuracy does not delay short reminders.
- Creating a timer simultaneously starts a systemd watchdog bound to the CLI process PID and start time. After the CLI exits, the watchdog removes all timers for that UUID within ~2 seconds; clean exit, `SIGKILL`, or crash does not depend on whether `SessionEnd` runs. Transient timers and watchdogs also do not persist across power loss/reboot.
- The `SessionEnd` hook serves as immediate supplemental cleanup on normal exit, mainly preventing leftovers if the timer/watchdog is not yet established or has errored.

## Installing the Cleanup Hook

[.codex/hooks.json](../.codex/hooks.json) in the repo is the sole hook source. On a new machine, run `/hooks` in Codex CLI to review and trust that hook; trust state is stored per machine. The project `.codex/` layer must be trusted or the cleanup hook will not run.

`SessionEnd` has a 3-second timeout, so the cleanup command stops `codex-timer-<session-tag>-*.timer` and the corresponding watchdog service. systemd transient units unload automatically once stopped and need no file deletion.

## Scheduling Tasks

Run from the repository root:

```bash
session_id="${CODEX_THREAD_ID:?CODEX_THREAD_ID is required}"
```

Check once in 20 minutes:

```bash
scripts/wsl/codex-timers schedule \
  --session-id "$session_id" \
  --seconds 1200 \
  --message "Scheduled check: read-only check of status page and target task; if subagent is still running, schedule next check and end turn; if done, summarize and stop."
```

Check once at a specific time:

```bash
scripts/wsl/codex-timers schedule \
  --session-id "$session_id" \
  --at "2026-10-30 11:13:00" \
  --message "Scheduled check: run daily check for 2026-10-30."
```

Recurring check every 20 minutes:

```bash
scripts/wsl/codex-timers schedule \
  --session-id "$session_id" \
  --every "*-*-* *:00/20:00" \
  --message "Scheduled check: read-only check of status page and target task; if subagent is still running, wait for next check; if done, summarize and stop."
```

List and manually clean up:

```bash
scripts/wsl/codex-timers list --session-id "$session_id"
scripts/wsl/codex-timers cleanup --session-id "$session_id"
```

## First-Time Acceptance

Run a short test after installing the hook rather than relying on an unverified wakeup:

1. Schedule a no-op check with `--seconds 60`.
2. Return to the idle CLI; when due, confirm a new Codex turn arrives without interrupting an active turn.
3. Close the CLI, and ~2 seconds later run `list` for the same UUID in a separate shell; output should be empty. This check does not rely on `SessionEnd` firing.
4. If anything remains, check whether `/hooks` trusts the current hook version and run `cleanup` manually while preserving evidence.

## Boundaries

- Official docs state Codex CLI has no Scheduled management UI: [Scheduled tasks](https://learn.chatgpt.com/docs/automations).
- `queue` targets an existing session: [Codex CLI reference](https://learn.chatgpt.com/docs/cli/reference).
- `SessionEnd` runs on normal CLI exit, archive/delete, or after 30 minutes idle with no connected client; `SIGKILL` is not guaranteed: [Hooks](https://learn.chatgpt.com/docs/hooks).
