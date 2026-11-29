"""Stream-JSON session driving, deadline interrupts, and ARW early-exit continuation for `claude_headless`."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
import uuid

from tools import guard_runs
from tools.strata.claude_accounting import error_kind, segment_end
from tools.strata.review_deadlines import LIMITS, REMINDER, reminder_message, save as save_atomic
from tools.strata.wsl_client import save

REMINDER_AFTER, HARD_LIMIT = LIMITS['initial']  # 3300 s, 3600 s
# ARW early-exit pause points (frozen ARW 760007c: lib/arw-common/config.mjs earlyExitNotificationThreshold 10,
# lib/background-agent/manager.mjs noteEarlyExit nextEarlyExitNotificationCount = count + 5).
EARLY_EXIT_PAUSE_AT, EARLY_EXIT_PAUSE_STEP = 10, 5
CONTINUE_MESSAGE = '继续'  # the user's answer at a pause, as the removed benchmark runner arw_measure.ARW_CONTINUE_MESSAGE
INTERRUPT_WAIT = 10  # seconds to wait for the interrupted turn's result before the reminder message is written
HARD_GRACE = 20  # seconds after the hard-limit interrupt before the process group is stopped
POLL = 0.1
ANTHROPIC_START_CAP = (60, 3600)   # Anthropic-backend process starts (a segment, a turn run) per hour; a script that restarts the run over and over stops here

# ARW's continuation instructions, verbatim from the frozen snapshot 760007c, lib/reviewer-runtime/reviewer-runtime.mjs
# (the early-exit branch of the completion check): which one depends on the bound report's state.
ARW_REPORT_EXISTS = ('The bound report exists, but complete successful delivery of this task has not been confirmed. An '
                     'incomplete final status is legal and does not by itself establish that further work is impossible. '
                     'Verify the complete review and deliver the required ready status. Preserve the existing report and '
                     'evidence; do not create another Agent.')
ARW_CONTINUE_BODY = ('Complete successful delivery of this review task has not been confirmed. An incomplete final status is '
                     'legal and does not by itself establish that further work is impossible. Continue this same task using '
                     'the existing input and evidence, correct recoverable errors, complete the necessary checks, personally '
                     'deliver its original bound report and return the required ready status. Do not create another Agent '
                     'or replace this task.')
ARW_PAUSE_TEXT = ('The Reviewer runtime paused this same task after {count} normally completed turns without full report '
                  'delivery. Ask the user whether to continue. After approval, send this task an ordinary work message; to '
                  'end it, interrupt the original task.')  # lib/background-agent/manager.mjs noteEarlyExit
# JavaScript String.prototype.trim's set (WhiteSpace and LineTerminator), which ARW applies to the report text.
JS_SPACE = '\t\n\v\f\r                  　﻿'


def file_hashes(work):
    return {str(p.relative_to(work)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(work.rglob('*')) if p.is_file() and not p.is_symlink()}


def reminder_time(limit):
    """ARW's lead before the hard limit (300 s of 3600); half the limit when the limit is shorter than two leads."""
    lead = HARD_LIMIT - REMINDER_AFTER
    return limit - lead if limit >= 2 * lead else limit / 2


class Deadline:
    """One run's reminder and hard stop, in review_deadlines.ReviewDeadline's record shape (`out/deadline-handoff.json`).

    `reminder_after` None: no reminder (hard stop only). `scenario` True: the Codex API path's text
    (review_deadlines.reminder_message, wall-clock basis: the lead rewritten when it is not 5 minutes and the remaining
    seconds when it is sent; parity review F10, 2026-10-20); otherwise the fixed text. Times count from the first
    segment's start (begin()), so continuation segments keep the instance's clock."""

    def __init__(self, out, limit, reminder_after=None, scenario=False, run_id=None):
        self.path = Path(out) / 'deadline-handoff.json'
        self.limit, self.after, self.scenario = limit, reminder_after, scenario
        self.value = {'runId': run_id or Path(out).name, 'messageId': 'handoff', 'phase': 'initial', 'started_at': None,
                      'start_source': 'claude_headless first segment start', 'reminder_at': None,
                      'hard_deadline_at': None, 'reminder': None, 'interrupt': None,
                      'time_basis': 'wall clock from the first segment start', 'reminder_after_seconds': reminder_after,
                      'interrupt_after_seconds': limit, 'delivery': 'claude stream-json priority now'}

    def begin(self, started):
        if self.value['started_at'] is None:
            self.value.update(started_at=started, hard_deadline_at=started + self.limit,
                              reminder_at=None if self.after is None else started + self.after)
            self.save()

    def save(self):
        save_atomic(self.path, self.value)

    def reminder_due(self, now):
        return self.after is not None and self.value['reminder'] is None and now >= self.value['reminder_at']

    def hard_due(self, now):
        return now >= self.value['hard_deadline_at']

    def text(self, now):
        if not self.scenario:
            return REMINDER
        hard_at = self.value['hard_deadline_at']
        return reminder_message(self.after, self.limit, max(0, int(hard_at - now)), hard_at)


def user_message(text, priority=None):
    """One stream-json input line: a user message with its own uuid (replayed back as the delivery receipt)."""
    message = {'type': 'user', 'message': {'role': 'user', 'content': text}, 'parent_tool_use_id': None,
               'session_id': '', 'uuid': str(uuid.uuid4())}
    if priority:
        message['priority'] = priority
    return message


class Session:
    """A running `claude -p --input-format stream-json` process: stdout teed to the stream file and followed (tools
    in flight, results, replayed message uuids, control responses), stdin kept open until the last message's turn has
    ended."""

    def __init__(self, process, stream_file, clock=time.time):
        self.process, self.clock = process, clock
        self.lock, self.lines, self.tools, self.results = threading.Lock(), 0, set(), []
        self.replayed, self.responses, self.written, self.closed = {}, {}, [], False
        self.reader = threading.Thread(target=self.read, args=(stream_file,), daemon=True)
        self.reader.start()

    def read(self, stream_file):
        for raw in self.process.stdout:
            with self.lock:
                stream_file.write(raw)
                stream_file.flush()
                line = self.lines
                self.lines += 1
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                kind, message = event.get('type'), event.get('message')
                blocks = message.get('content') if isinstance(message, dict) else None
                blocks = blocks if isinstance(blocks, list) else []
                if kind == 'assistant' and not event.get('parent_tool_use_id'):
                    self.tools |= {b.get('id') for b in blocks if isinstance(b, dict) and b.get('type') == 'tool_use'}
                elif kind == 'user':
                    self.tools -= {b.get('tool_use_id') for b in blocks if isinstance(b, dict)
                                   and b.get('type') == 'tool_result'}
                    if event.get('isReplay') and event.get('uuid'):
                        self.replayed.setdefault(event['uuid'], (line, self.clock()))
                elif kind == 'result':
                    self.results.append((line, event))
                elif kind == 'control_response':
                    response = event.get('response') or {}
                    self.responses.setdefault(response.get('request_id'), (line, self.clock(), response))

    def send(self, value):
        """Write one input line; returns the stream line count at that moment (the in-flight position)."""
        with self.lock:
            at = self.lines
            self.process.stdin.write((json.dumps(value, ensure_ascii=False) + '\n').encode())
            self.process.stdin.flush()
        return at

    def say(self, text, priority=None):
        message = user_message(text, priority)
        at = self.send(message)
        self.written.append(message['uuid'])
        return message['uuid'], at

    def interrupt(self):
        request = 'req_' + uuid.uuid4().hex[:12]
        return request, self.send({'type': 'control_request', 'request_id': request, 'request': {'subtype': 'interrupt'}})

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.process.stdin.close()
            except OSError:
                pass

    def turn_over(self):
        """The last written message replayed and a result after that replay: nothing more will run. Only the last
        one counts: a message that arrives before the one ahead of it was dequeued is merged into the same request, and
        the earlier message is then never replayed (mock gate 2026-10-23, reminder at 0 s)."""
        with self.lock:
            if not self.written or self.written[-1] not in self.replayed:
                return False
            last = self.replayed[self.written[-1]][0]
            return any(line > last for line, _ in self.results)

    def tool_running(self):
        with self.lock:
            return bool(self.tools)

    def wait_for(self, condition, seconds):
        end = time.time() + seconds
        while time.time() < end and self.process.poll() is None:
            with self.lock:
                if condition():
                    return True
            time.sleep(POLL / 2)
        with self.lock:
            return condition()


def deliver_reminder(session, deadline, stream_name):
    """priority "now"; with a tool executing, `control_request interrupt` first and the message after the cut turn's
    result (cc-priority-1022 scheme 1). Intent is recorded before sending, the receipt when the message is replayed."""
    now = session.clock()
    text = deadline.text(now)
    record = deadline.value['reminder'] = {'attempted_at': now, 'operation': 'send_message', 'status': 'unknown',
                                           'message': text, 'stream': stream_name}
    deadline.save()
    if session.tool_running():
        request, at = session.interrupt()
        record.update(method='interrupt+now', stream_line=at, interrupt_request={'request_id': request})
        deadline.save()
        got = session.wait_for(lambda: request in session.responses and any(
            line >= at for line, _ in session.results), INTERRUPT_WAIT)
        line, when, response = session.responses.get(request, (None, None, {}))
        record['interrupt_request'].update(response_subtype=response.get('subtype'), response_at=when,
                                           turn_result_seen=got)
        if response.get('subtype') == 'success':
            record['status'] = 'interrupt accepted'  # the cut turn is ours already; the message follows
        message, _ = session.say(text, 'now')
    else:
        message, at = session.say(text, 'now')
        record.update(method='now', stream_line=at)
    record['receipt'] = {'messageId': message, 'deliveryStatus': None}
    deadline.save()


def note_receipt(session, deadline):
    record = deadline.value['reminder']
    if record and record.get('receipt') and record['receipt']['deliveryStatus'] is None:
        with session.lock:
            replay = session.replayed.get(record['receipt']['messageId'])
        if replay:
            record['receipt'].update(deliveryStatus='accepted', replayed_at=replay[1])
            record['status'] = 'accepted'
            deadline.save()


def hard_stop(session, deadline, stream_name):
    """ARW's interrupt at the hard limit: control_request interrupt, stdin closed, the group stopped after HARD_GRACE."""
    now = session.clock()
    record = deadline.value['interrupt'] = {'attempted_at': now, 'operation': 'interrupt_agent', 'status': 'unknown',
                                            'stream': stream_name}
    deadline.save()
    try:
        request, at = session.interrupt()
        record.update(stream_line=at, receipt={'request_id': request})
    except OSError as error:
        record['error'] = str(error)
        request = None
    session.close()
    deadline.save()
    try:
        session.process.wait(timeout=HARD_GRACE)
    except subprocess.TimeoutExpired:
        record['group_stopped'] = True
    stop_group(session.process)  # also any leftover command of the session (a hard stop leaves nothing running)
    session.reader.join(timeout=5)
    line, when, response = session.responses.get(request, (None, None, {}))
    if response.get('subtype') == 'success':
        record.update(status='accepted')
        record['receipt'].update(accepted=True, response_at=when)
    deadline.save()


def drive(process, stream_file, stream_name, first_message, deadline, clock=time.time):
    """Write the segment's message and follow the session to its end: the reminder when due while a turn runs, stdin
    closed once the last message's turn is over, the hard stop at the limit. Returns (exit code, hard-stopped)."""
    session = Session(process, stream_file, clock)
    try:
        session.say(first_message)
    except OSError:
        session.close()
    while True:
        if process.poll() is not None:
            break
        now = clock()
        note_receipt(session, deadline)
        if deadline.hard_due(now):
            hard_stop(session, deadline, stream_name)
            break
        if not session.closed:
            if session.turn_over():
                session.close()
            elif deadline.reminder_due(now):
                try:
                    deliver_reminder(session, deadline, stream_name)
                except OSError as error:
                    deadline.value['reminder']['error'] = str(error)
                    deadline.save()
        time.sleep(POLL)
    session.reader.join(timeout=10)
    note_receipt(session, deadline)
    session.close()
    return process.wait(), deadline.value['interrupt'] is not None and deadline.value['interrupt'].get(
        'stream') == stream_name


def drive_turns(process, stream_file, stream_name, messages, deadline, clock=time.time):
    """Multi-turn conversation in one `claude -p` stream-json process: each message is written once the previous
    one's turn is over (its replay followed by a result); stdin closes after the last turn; the hard stop at the limit
    ends it (no further message is sent).  Returns (exit code, hard-stopped, per-turn send and end times)."""
    session = Session(process, stream_file, clock)
    turns, pending = [], list(messages)

    def send():
        text = pending.pop(0)
        session.say(text)
        turns.append({'sent_at': clock(), 'ended_at': None})

    try:
        send()
    except OSError:
        session.close()
    while True:
        if process.poll() is not None:
            break
        if deadline.hard_due(clock()):
            hard_stop(session, deadline, stream_name)
            break
        if not session.closed and session.turn_over():
            turns[-1]['ended_at'] = clock()
            if pending:
                try:
                    send()
                except OSError:
                    session.close()
            else:
                session.close()
        time.sleep(POLL)
    session.reader.join(timeout=10)
    session.close()
    hard = deadline.value['interrupt'] is not None
    return process.wait(), hard, turns


def start_process(argv, env, work, stdin, stderr, out):
    """Popen of one Claude Code process, plus its guard: Anthropic-backend starts are rate capped (a loop that keeps restarting the run
    spends the subscription), and the run is registered for the status page (local backends as claude-local, not a plan run).
    Returns (process, registration); leave the registration's `with` when the process has ended. A failed registration kills the process group and raises."""
    local = 'ANTHROPIC_BASE_URL' in env
    if not local:
        guard_runs.rate('qwen-strata:claude_headless', *ANTHROPIC_START_CAP)
    process = subprocess.Popen(argv, cwd=work, env=env, stdin=stdin, stdout=subprocess.PIPE, stderr=stderr, start_new_session=True)
    flag = lambda name: argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else ''   # noqa: E731
    registration = contextlib.ExitStack()
    try:   # registered here, not left to the caller's `with`: a registry that fails must not leave the process running unattended
        registration.enter_context(guard_runs.registered(
            f'qwen-strata:{Path(out).parent.name}/{Path(out).name}', 'claude-local' if local else 'claude',
            model=flag('--model'), effort=flag('--effort'), source='' if local else 'claude-sub', pid=process.pid))
    except BaseException:
        os.killpg(process.pid, signal.SIGKILL)   # the process leads its own session and group (start_new_session)
        with process:
            pass
        raise
    return process, registration


def run_turns(out, messages, argv, env, work, deadline, clock=time.time):
    """One process, the messages one turn after another (window workload v2 on Claude Code); the clock starts with
    the first message."""
    stream, errors = out / 'stream.jsonl', out / 'stream.err'
    with stream.open('wb') as stdout, errors.open('wb') as stderr:
        begun = clock()
        deadline.begin(begun)
        process, registered = start_process(argv, env, work, subprocess.PIPE, stderr, out)
        with registered, process:
            code, timed_out, turns = drive_turns(process, stdout, stream.name, messages, deadline, clock)
        ended = clock()
    return {'exit': code, 'hard_interrupt': timed_out, 'started_at': begun, 'ended_at': ended,
            'wall_seconds': ended - begun, 'pid': process.pid, 'turns': turns, 'turns_planned': len(messages),
            'work_seconds': sum((t['ended_at'] or ended) - t['sent_at'] for t in turns)}


def conversation_analysis(stream, label=lambda text: text, in_text=None):
    """Per user turn of a run_turns stream: its label (`label(text)`, None to skip), the assistant's text, the
    context its last request carried (input + cache read + cache creation of the turn's result usage) and, for the
    window timeline, which turns were raw context when it was answered.  A compact_boundary drops everything before
    it except the turn in flight (Claude Code keeps no raw messages, only the summary)."""
    replies, compactions, raw, current, calls, texts = [], [], [], None, 0, {}

    def mark(point):
        point['raw'] = list(raw)
        if in_text:  # which facts are really in the raw text (`in_text(label, texts)`, window_bank.finder)
            point['in_text_ids'] = in_text(point['turn'], [texts[k] for k in raw if k in texts])
    for line in Path(stream).read_text(errors='replace').splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind, message = event.get('type'), event.get('message')
        if kind == 'system' and event.get('subtype') == 'compact_boundary':
            pending = current['turn'] if current is not None and current['result'] is None else None
            compactions.append({'after_user_turn': raw[-1] if raw else None, 'during_turn': pending,
                                'metadata': event.get('compact_metadata'), 'summary': None})
            raw = [pending] if pending else []
            texts = {k: v for k, v in texts.items() if k in raw}
            if current is not None:
                current['compactions_after'] = [c['after_user_turn'] for c in compactions]
        elif kind == 'user' and not event.get('isReplay') and isinstance(message, dict) and compactions \
                and compactions[-1].get('summary') is None:
            content = message.get('content')
            text = content if isinstance(content, str) else ''.join(
                b.get('text', '') for b in content or [] if isinstance(b, dict))
            if text.startswith('This session is being continued'):
                compactions[-1]['summary'] = text
        elif kind == 'user' and event.get('isReplay') and isinstance(message, dict):
            content = message.get('content')
            text = content if isinstance(content, str) else ''.join(
                b.get('text', '') for b in content or [] if isinstance(b, dict))
            name = label(text)
            if name is None:
                continue
            raw.append(name)
            texts[name] = text
            current = {'turn': name, 'text': '', 'result': None, 'context_tokens': None,
                       'compactions_after': [c['after_user_turn'] for c in compactions]}
            mark(current)
            replies.append(current)
        elif kind == 'assistant' and isinstance(message, dict) and current is not None \
                and not event.get('parent_tool_use_id'):
            for block in message.get('content') or []:
                if isinstance(block, dict) and block.get('type') == 'text':
                    current['text'] += block.get('text', '')
                elif isinstance(block, dict) and block.get('type') == 'tool_use':
                    calls += 1
        elif kind == 'result' and current is not None and current['result'] is None:
            usage = event.get('usage') or {}
            current['result'] = event.get('subtype')
            current['context_tokens'] = sum(usage.get(k) or 0 for k in (
                'input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')) or None
            mark(current)
    return {'replies': replies, 'compactions': compactions, 'tool_calls': calls}


def stop_group(process, grace=20):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def run_segment(out, k, message, argv, env, work, deadline, on_start=None, clock=time.time):
    """One `claude -p` process (segment k: stream.jsonl and prompt-sent.md, else stream-k.jsonl and prompt-sent-k.md)
    driven to its end. `on_start(process, message)` may rewrite the message once the process exists."""
    suffix = '' if k == 0 else f'-{k}'
    stream, errors = out / f'stream{suffix}.jsonl', out / f'stream{suffix}.err'
    with stream.open('wb') as stdout, errors.open('wb') as stderr:
        begun = clock()
        deadline.begin(begun)
        process, registered = start_process(argv, env, work, subprocess.PIPE, stderr, out)
        with registered, process:
            if on_start:
                message = on_start(process, message)
            (out / f'prompt-sent{suffix}.md').write_text(message)
            code, timed_out = drive(process, stdout, stream.name, message, deadline, clock)
        ended = clock()
    return {'exit': code, 'hard_interrupt': timed_out, 'started_at': begun, 'ended_at': ended,
            'wall_seconds': ended - begun, 'pid': process.pid}


def execute(out, prompt_text, argv, env, work, limit=HARD_LIMIT, started_file=None, on_start=None, deadline=None,
            clock=time.time):
    """Run once with the prompt as the first stream-json message; the reminder and the hard stop as `deadline` says
    (hard stop only without one)."""
    deadline = deadline or Deadline(out, limit)
    before = file_hashes(work)
    save(out / 'files-before.json', before)
    started = clock()
    if started_file:
        Path(started_file).write_text(repr(started))
    deadline.begin(started)
    result = run_segment(out, 0, prompt_text, argv, env, work, deadline, on_start, clock)
    after = file_hashes(work)
    save(out / 'files-after.json', after)
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    return {**result, 'started_at': started, 'wall_seconds': result['ended_at'] - started, 'changed_files': changed}


def final_status(text):
    """ARW's reviewerFinalStatus: 'ready' only for exactly {"status":"ready"}, 'incomplete' for that status with one
    non-blank reason, otherwise None (not the status-only contract)."""
    try:
        value = json.loads(text) if isinstance(text, str) and not text.startswith('﻿') else None
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    if value == {'status': 'ready'}:
        return 'ready'
    if (value.get('status') == 'incomplete' and len(value) == 2 and isinstance(value.get('reason'), str)
            and value['reason'].strip(JS_SPACE)):
        return 'incomplete'
    return None


def report_state(path):
    """The bound report as ARW reads it (strict UTF-8, no lossy decoding): (state, text or decoding error)."""
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return 'missing', None
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink > 1:
        return 'unreadable', None  # ARW's scoped read refuses links and other kinds: no continuation
    try:
        data = path.read_bytes()
    except OSError:
        return 'unreadable', None
    try:
        return 'text', data.decode('utf-8')
    except UnicodeDecodeError:
        return 'undecodable', 'The encoded data was not valid for encoding utf-8'  # Node's TextDecoder message


def early_exit(final_text, report_path):
    """ARW's completion check after a normally ended turn: delivered, or the continuation it sends.
    `counted` says whether the turn counts towards the pause points (a recoverable read failure does not)."""
    state, text = report_state(report_path)
    delivered = final_status(final_text) == 'ready' and state == 'text' and bool(text.strip(JS_SPACE))
    if delivered:
        return {'delivered': True, 'report': state, 'continuable': False, 'counted': False, 'instruction': None}
    if state == 'unreadable':
        return {'delivered': False, 'report': state, 'continuable': False, 'counted': False, 'instruction': None}
    if state == 'text' and text.strip(JS_SPACE):
        instruction = ARW_REPORT_EXISTS
    elif state == 'undecodable':
        instruction = (f'The original bound report could not be read: filesystem-text-decoding-failed: {text}. Correct '
                       'this recoverable error and preserve the original report, judgments and evidence.\n\n'
                       + ARW_CONTINUE_BODY)
    else:
        instruction = ('The bound report is missing. ' if state == 'missing' else 'The bound report is empty. ') + ARW_CONTINUE_BODY
    return {'delivered': False, 'report': state, 'continuable': True, 'counted': state != 'undecodable',
            'instruction': instruction}


def execute_continued(out, prompt_text, argv, env, work, report, limit=HARD_LIMIT, started_file=None, on_start=None,
                      clock=time.time, deadline=None):
    """execute(), then ARW's continuation in the same session until full delivery, a run that cannot continue, or the
    hard limit counted from the first segment's start. Segment 0 is exactly execute(); segment i writes stream-i.jsonl,
    stream-i.err and prompt-sent-i.md. One `deadline` spans all segments: the reminder comes on the instance's elapsed
    time in whichever segment is running, the hard stop at the limit."""
    deadline = deadline or Deadline(out, limit)
    first = execute(out, prompt_text, argv, env, work, limit, started_file, on_start, deadline)
    started, before = first['started_at'], json.loads((out / 'files-before.json').read_text())
    segments = [{'index': 0, 'stream': 'stream.jsonl', 'message': 'handoff', **{k: first[k] for k in (
        'exit', 'hard_interrupt', 'started_at', 'ended_at', 'wall_seconds', 'pid')}}]
    early_exits, continue_count, next_pause, pauses = 0, 0, EARLY_EXIT_PAUSE_AT, []
    stop, last = None, first
    while stop is None:
        segment = segments[-1]
        session, result = segment_end(out / segment['stream'])
        if last['hard_interrupt']:
            stop = 'hard_limit'
            break
        if result is not None and error_kind(result) == 'model':
            stop = 'model_error'  # F4: scored on what was written, as ARW's incomplete; no continuation
            break
        if last['exit'] != 0 or result is None or result.get('is_error'):
            stop = 'abnormal_end'  # an API or transport error: the run is invalid as before, no continuation
            break
        check = early_exit(result.get('result'), Path(work) / report)
        segment.update(final_status=final_status(result.get('result')), report=check['report'],
                       delivered=check['delivered'])
        if check['delivered']:
            stop = 'delivered'
            break
        if not check['continuable']:
            stop = 'not_continuable'
            break
        if not session:
            stop = 'no_session'
            break
        message, kind = check['instruction'], 'arw_continuation'
        if check['counted']:
            early_exits += 1
            segment['early_exit_count'] = early_exits
            if early_exits >= next_pause:
                pauses.append({'at': clock(), 'segment': segment['index'], 'early_exit_count': early_exits,
                               'text': ARW_PAUSE_TEXT.format(count=early_exits), 'continue_count': continue_count})
                next_pause = early_exits + EARLY_EXIT_PAUSE_STEP
                message, kind = CONTINUE_MESSAGE, 'user_continue'
                pauses[-1]['continued'] = {'at': clock(), 'message': CONTINUE_MESSAGE}
                continue_count += 1
        remaining = limit - (clock() - started)
        if remaining <= 0:
            stop = 'deadline_between_segments'
            break
        k = len(segments)
        last = run_segment(out, k, message, [*argv, '--resume', session], env, work, deadline, clock=clock)
        segments.append({'index': k, 'stream': f'stream-{k}.jsonl', 'message': kind, 'session': session, **last})
    after = file_hashes(work)
    save(out / 'files-after.json', after)
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    ended = segments[-1]['ended_at']
    return {'exit': last['exit'], 'hard_interrupt': last['hard_interrupt'], 'started_at': started, 'ended_at': ended,
            'wall_seconds': ended - started, 'pid': first['pid'], 'changed_files': changed,
            'continuation': {'stop': stop, 'delivered': stop == 'delivered', 'early_exit_count': early_exits,
                             'continue_count': continue_count, 'arw_pause_events': pauses, 'segments': segments,
                             'session_id': segment_end(out / 'stream.jsonl')[0]}}
