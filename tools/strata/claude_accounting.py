"""Token/usage accounting, stream summary, and session file cleanup for `claude_headless`."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from tools.strata import reminder_interrupt

ESTIMATE = Path.home() / '.claude/statusline/estimate.sh'

# F4 (2026-10-20): an is_error result caused by the model itself (its context or output exceeding the limits, mock
# 2026-10-20 with Claude Code 2.1.303: terminal_reason 'prompt_too_long'; "API Error: Claude's response exceeded the N
# output token maximum" with terminal_reason 'api_error') ends the run as ARW's incomplete on Codex would: scored on what
# was written, no continuation. Every other is_error (API status, transport, auth) stays a harness fault: invalid, rerun.
MODEL_ERROR_TEXT = re.compile(r'exceeded the \d+ output token maximum|^Prompt is too long')
MODEL_ERROR_SUBTYPES = {'error_max_turns'}
SANDBOX_FAILURE = re.compile(r'(Error: )?(Sandbox profile has \d+ bwrap arguments|.*bwrap accepts at most|bwrap: )')


def error_kind(result):
    """None for a result without is_error, 'model' for a model-side failure, 'api' for any other."""
    if not isinstance(result, dict) or not result.get('is_error'):
        return None
    if (result.get('terminal_reason') == 'prompt_too_long' or result.get('subtype') in MODEL_ERROR_SUBTYPES
            or MODEL_ERROR_TEXT.search(str(result.get('result') or ''))):
        return 'model'
    return 'api'


def tool_result_text(content):
    if isinstance(content, list):
        return '\n'.join(c.get('text', '') for c in content if isinstance(c, dict))
    return content if isinstance(content, str) else ''


def add_usage(total, usage):
    """Per-result usage summed field by field (numbers only; nested server_tool_use counts too)."""
    for key, value in (usage or {}).items():
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            total[key] = total.get(key, 0) + value
        elif isinstance(value, dict) and key in ('server_tool_use', 'output_tokens_details', 'cache_creation'):
            add_usage(total.setdefault(key, {}), value)
    return total


def stream_summary(stream):
    """All result events of one or more stream-json files (a continued run's segments, in order). Claude Code 2.1.303
    reports `usage`, `num_turns` and `duration_ms` per result, while `modelUsage`, `total_cost_usd` and
    `duration_api_ms` run on across the session, also over --resume (mock 2026-10-20; duration_api_ms in the benchmark
    streams, 2026-10-22): the former are summed, the latter taken from the last result.
    (Before 2026-10-20 only the last result was read, which undercounts any stream with more than one.)
    A segment without a result event (killed at the hard limit) leaves its usage and time out: the sums are then lower
    bounds (`segments_without_result`, `usage_bound`). A total_cost_usd that falls between segments is not cumulative,
    so it is summed instead. The result of a turn that a delivered reminder or interrupt cut short (user 2026-10-20 /
    2026-10-23, reminder_interrupt.stream_exempt) never counts as an error (`reminder_interrupts`); an aborted turn's
    streaming result carries no usage, so its tokens make the sums lower bounds too."""
    streams = [stream] if isinstance(stream, (str, Path)) else list(stream)
    lines, per_stream = [], [0] * len(streams)
    for index, one in enumerate(streams):
        try:
            lines += [(index, number, line) for number, line in enumerate(Path(one).read_text(errors='replace').splitlines())]
        except OSError:
            pass
    results, numbered = [], [[] for _ in streams]
    sandbox_failures = 0
    init = None
    tiers, seen = {}, set()
    for index, number, line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        message = event.get('message') if event.get('type') == 'assistant' else None
        usage = message.get('usage') if isinstance(message, dict) else None
        if isinstance(usage, dict) and message.get('id') not in seen:
            # D14: the tier the API returned for each assistant message (stream-json repeats a message once per
            # content block, so it counts once by id); the absence is counted, not filled in.
            seen.add(message.get('id'))
            tier = usage.get('service_tier') or 'not-returned'
            tiers[tier] = tiers.get(tier, 0) + 1
        if event.get('type') == 'user' and isinstance(event.get('message'), dict):
            for block in event['message'].get('content') or []:
                if (isinstance(block, dict) and block.get('type') == 'tool_result' and block.get('is_error')
                        and SANDBOX_FAILURE.match(tool_result_text(block.get('content')))):
                    sandbox_failures += 1
        if event.get('type') == 'system' and event.get('subtype') == 'init' and init is None:
            init = {k: event.get(k) for k in ('model', 'tools', 'mcp_servers', 'permissionMode', 'claude_code_version')}
        if event.get('type') == 'result':
            results.append(event)
            numbered[index].append((number, event))
            per_stream[index] += 1
    without = sum(1 for n in per_stream if n == 0)
    # The turn a delivered reminder / interrupt cut short is ours, not a fault (reminder_interrupt.stream_exempt).
    cut = []
    for index, one in enumerate(streams):
        exempt = reminder_interrupt.stream_exempt(one, numbered[index]) if numbered[index] else {}
        cut += [event for line, event in numbered[index] if line in exempt]
    cut_ids = {id(e) for e in cut}
    if not results:
        return {'result_event': False, 'init': init, 'service_tiers': tiers, 'sandbox_failures': sandbox_failures,
                'segments': len(streams), 'segments_without_result': without}
    last = results[-1]
    costs = [r.get('total_cost_usd') for r in results]
    if any(c is None for c in costs):
        cost = last.get('total_cost_usd')
    elif all(b >= a for a, b in zip(costs, costs[1:])):
        cost = costs[-1]  # cumulative across --resume, as 2.1.303 reports it
    else:
        cost = sum(costs)
    usage = {}
    for one in results:
        add_usage(usage, one.get('usage'))
    for key in ('service_tier', 'speed', 'inference_geo'):  # descriptive fields as the last result gives them
        if key in (last.get('usage') or {}):
            usage[key] = last['usage'][key]

    def total(key):
        values = [r.get(key) for r in results]
        return None if any(v is None for v in values) else sum(values)

    def session_total(key):
        # duration_api_ms runs on across --resume like total_cost_usd (2.1.303: strata-1019 haiku-low-a7, 46
        # segments, each value the previous plus the segment's API time), so a non-decreasing series is cumulative
        values = [r.get(key) for r in results]
        if any(v is None for v in values):
            return None
        return values[-1] if all(b >= a for a, b in zip(values, values[1:])) else sum(values)
    server_tools = usage.get('server_tool_use') or {}
    searches = (server_tools.get('web_search_requests') or 0) + (server_tools.get('web_fetch_requests') or 0)
    judged = [r for r in results if id(r) not in cut_ids]
    # A turn whose stream was aborted reports zero usage (cc-priority-1022, mock and Strata d1): the tokens of its
    # requests are missing from the sums. aborted_tools keeps the usage of its completed requests (nothing in flight).
    aborted = sum(1 for r in results if r.get('terminal_reason') == 'aborted_streaming')
    return {'result_event': True, 'init': init, 'subtype': last.get('subtype'),
            'is_error': any(bool(r.get('is_error')) for r in judged),
            'error_kind': error_kind(last) if id(last) not in cut_ids else None,
            'reminder_interrupts': [{'subtype': r.get('subtype'), 'is_error': r.get('is_error'),
                                     'terminal_reason': r.get('terminal_reason')} for r in cut],
            'aborted_results': aborted,
            'duration_ms': total('duration_ms'),
            'duration_api_ms': session_total('duration_api_ms'), 'num_turns': total('num_turns'),
            'total_cost_usd': cost, 'usage': usage, 'modelUsage': last.get('modelUsage'),
            'result_events': len(results), 'segments': len(streams), 'segments_without_result': without,
            'usage_bound': 'lower' if without or aborted else 'complete', 'service_tiers': tiers,
            'server_web_requests': searches, 'sandbox_failures': sandbox_failures,
            'token_source': 'Claude Code stream-json result usage (API usage; engine log for the Strata arm)'}


def segment_end(stream):
    """The session id and the last result event of one segment's stream."""
    session, result = None, None
    try:
        lines = Path(stream).read_text(errors='replace').splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get('type') == 'system' and event.get('subtype') == 'init':
            session = session or event.get('session_id')
        if event.get('type') == 'result':
            result = event
            session = event.get('session_id') or session
    return session, result


def segment_streams(out):
    """A run's streams in segment order: stream.jsonl, then stream-1.jsonl, stream-2.jsonl, ..."""
    out = Path(out)
    more = sorted(out.glob('stream-*.jsonl'), key=lambda p: int(p.stem.split('-')[1]))
    return [out / 'stream.jsonl', *more]


def accounting_stream(streams):
    """The last stream with a result event: estimate.sh --add-stream reads one result per session id, and a last
    segment killed at the hard limit has none, so the one before it carries the cost so far (a lower bound then)."""
    with_result = [s for s in streams if segment_end(s)[1] is not None]
    return with_result[-1] if with_result else streams[-1]


def project_slug(work):
    """Claude Code's projects/<slug> name for a working directory (every character but a letter or digit is '-')."""
    return re.sub(r'[^A-Za-z0-9]', '-', str(work))


def config_root(backend, work):
    """The run's Claude Code configuration directory: the real ~/.claude for the Anthropic arm (anthropic_home links
    it), the run's fresh one otherwise."""
    return Path.home() / '.claude' if backend == 'anthropic' else Path(work).parent / 'claude-config'


def keep_session_files(work, config, out):
    """Move this run's projects/<slug> (the session transcript when persisted, and tool-results) into out/session-files,
    so the history stays with the run and no usage scan of ~/.claude/projects counts it as a main session. Nothing is
    read; only this run's own slug moves."""
    source = Path(config) / 'projects' / project_slug(work)
    if not source.is_dir() or source.is_symlink():
        return None
    target = Path(out) / 'session-files' / source.name
    target.parent.mkdir(exist_ok=True)
    shutil.move(str(source), str(target))
    return str(target.relative_to(out))


def remove_run_tmp(work):
    """Delete this run's own TMPDIR (`<run root>/tmp`, run_tmp) once the run is recorded (measurement rule: clean
    each instance's leftovers, user 2026-10-20). Only that directory, never through a link; the bytes freed or None."""
    tmp = Path(work).parent / 'tmp'
    if not tmp.is_dir() or tmp.is_symlink():
        return None
    size = sum(p.lstat().st_size for p in tmp.rglob('*') if not p.is_symlink() and p.is_file())

    def writable(function, path, _):
        os.chmod(os.path.dirname(path), 0o700)  # sandboxed commands may leave read-only directories
        function(path)
    shutil.rmtree(tmp, onexc=writable)
    return size


def account(stream, label, effort, out, estimate=ESTIMATE):
    """Add this run to the owner's optional quota ledger script (the script itself ignores models that are not
    Anthropic's). Never raises: the result says what happened, `estimate_exit` the script's exit code (None when it
    did not run) and `estimate_note` why it did not run or how it failed."""
    estimate = Path(estimate)
    if not estimate.is_file():
        return {'estimate_exit': None, 'estimate_note': 'skipped: the accounting script is absent on this machine'}
    try:
        done = subprocess.run([str(estimate), '--add-stream', str(stream), label, '--effort', effort],
                              capture_output=True, text=True)
        (out / 'add-stream.out').write_text(done.stdout + done.stderr)
    except OSError as error:
        return {'estimate_exit': None, 'estimate_note': f'failed: {error}'}
    return {'estimate_exit': done.returncode, 'estimate_note': None}


def output_limits(service_log):
    """The thinking budgets and output limits the native service applied to this run's requests, from its progress
    lines ("thinking: n of budget B (max M) tokens", "... of max M tokens"): plan §14 checks them per instance."""
    return {'thinking_budgets': sorted({int(b) for b in re.findall(r'of budget (\d+) \(max \d+\)', service_log)}),
            'max_tokens': sorted({int(m) for m in re.findall(r'\(?max (\d+)\)? tokens', service_log)})}
