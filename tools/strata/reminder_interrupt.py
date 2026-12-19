"""Reminder interrupts in relay rows (benchmark plan §14 M2; reviewer rule 执行, user 2026-10-20, rule simplified 2026-10-23).

A reminder or hard-stop interrupt is a high-priority message we send: the harness abandoning the stream it is receiving
to deliver it (Codex drops the in-flight /responses stream and resends with the message) is expected and never fails or
voids a review. Rule (user 2026-10-23): when a reminder / interrupt is delivered (status accepted), the error row of any
request in flight at that moment (started_at < attempted_at <= ended_at) is the interrupt's, not a relay error. The
abandoned request's outcome never reaches the model, so nothing else about it is checked. The relay notices the dropped
client only at its next write, so the row's ended_at may lag the resend by seconds (CStd luna-max-a4: 3.7 s).
The abandoned request's tokens are not in the relay usage, so cost goes by the account's balance delta.

`errors` counts error rows as the archived api_relay.tier_summary does (a transport error or status >= 400; the WebSocket refusal is
not an error), so `relay_errors = len(errors) - len(reminder_interrupts)`.

The Claude Code path (tools.strata.claude_headless, priority "now" messages and control_request interrupt) applies the
same one rule to its stream: the result event of the turn in flight when a reminder / interrupt was delivered (the first
result after the stream position at which it was written) is the interrupt's, whatever its subtype (`aborted_streaming`
/ `aborted_tools`, often `error_during_execution`); every other result is judged as before (stream_exempt)."""
import json
from pathlib import Path

def delivered(event):
    """A Claude Code deadline event that reached the session: the reminder replayed back (status accepted), or the
    interrupt sent before it or at the hard stop answered with a successful control response."""
    return (event.get('status') == 'accepted'
            or ((event.get('interrupt_request') or {}).get('response_subtype') == 'success'))


def stream_exempt(stream, results):
    """{line: event kind} of the `results` ((line number, result event) of one stream-json file) that a delivered
    reminder / interrupt cut short: per event, the first result at or after the line count when it was written. The
    events are the claude_headless deadline records (deadline-*.json) beside the stream that name this stream."""
    stream = Path(stream)
    exempt = {}
    for path in sorted(stream.parent.glob('deadline-*.json')):
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        for kind in ('reminder', 'interrupt'):
            event = record.get(kind) if isinstance(record, dict) else None
            if (not isinstance(event, dict) or event.get('stream') != stream.name or event.get('stream_line') is None
                    or not delivered(event)):
                continue
            cut = next((line for line, _ in sorted(results, key=lambda r: r[0]) if line >= event['stream_line']), None)
            if cut is not None:
                exempt.setdefault(cut, kind)
    return exempt
