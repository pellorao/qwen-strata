"""Run the window tuning workload (v2, benchmarks/window-load-v1) through native Codex.

The consecutive instances of one condition share one lease, one load and one unscored warm-up conversation
(`run_window_block`); each scored instance is the whole conversation in a fresh Codex thread (`run_window`).  The
staged decision (tools.tuning.staged_decision) decides whether another round of +2 instances per condition is needed.
Every tool command runs in a native Codex permission profile that only reads the session's workspace (`isolation`,
verified without a model by tools.tuning.sandbox_probe, which `check` runs).  `claude-window` is the pilot's Claude
Code mechanism check.

    python3 -m tools.tuning.codex_workload check --plan PLAN
    python3 -m tools.tuning.codex_workload run --plan PLAN --out DIR [--limit N]
    python3 -m tools.tuning.codex_workload decide --out DIR
    python3 -m tools.tuning.codex_workload claude-window --plan PLAN --out DIR --condition NAME
"""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time

from tools.tuning import staged_decision, window_bank
from tools.tuning.codex_overrides import CATALOG, ROOT, codex_overrides, isolation, toml_value
from tools.tuning.codex_rollout import ack_problems, analyse_session, message_text, rollout, turn_label, window_effect
from tools.strata.native_cli_binding import CODEX

STARTUP = ROOT / 'config/prompts/startup-instructions.txt'
TIERS = {156584: 100000, 206584: 150000}
KILL_GRACE_SECONDS = 5          # SIGTERM to the session's process group, then SIGKILL
ENGINE_IDLE_LIMIT_SECONDS = 120  # a cancelled request must leave Strata idle within this


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def load_plan(path):
    """Plan with its frozen input; refuse anything that changed since it was frozen."""
    plan = json.loads(Path(path).read_text())
    if plan.get('schema') != 'codex-workload-v1' or plan.get('workload') != 'window':
        raise ValueError('Not a Codex window workload plan')
    raw = (ROOT / plan['input']['path']).read_bytes()
    if sha(raw) != plan['input']['sha256']:
        raise ValueError('Frozen workload input changed')
    names = set(plan['conditions'])
    data = json.loads(raw)
    if plan.get('pilot'):
        if sorted(plan['first_round']) != sorted(names):
            raise ValueError('A window pilot runs each condition once')
    elif len(names) not in staged_decision.FINAL_BOUNDS or set(plan['first_round']) != names or \
            any(plan['first_round'].count(n) != staged_decision.SIZES[0] for n in names):
        raise ValueError('First round must run each of the 2-6 conditions three times')
    if any(not isinstance(plan.get(k), (int, float)) or plan[k] <= 0 for k in (
            'instance_seconds_limit', 'warmup_batches', 'warmup_seconds_limit', 'verified_prompt_tokens')):
        raise ValueError('A window plan sets instance_seconds_limit, warmup_batches, warmup_seconds_limit and '
                         'verified_prompt_tokens')
    if data.get('schema') != window_bank.SCHEMA:
        raise ValueError('A window plan runs the window workload v2 (one conversation with five checkpoints)')
    for name, spec in plan['conditions'].items():
        window = spec['context_window']
        if window not in TIERS or spec['threshold'] != TIERS[window]:
            raise ValueError(name + ': context tier and threshold disagree')
        if spec.get('deployment_condition'):
            raise ValueError('Window conditions change only the tier, never the deployment')
    return plan, data


def next_round(sampled, round_number, conditions=None):
    """+2 instances for each candidate still sampled (design v2 U13): the same condition back to back (one load per
    condition and round), the condition order reversed every round: round 1 a a a b b b, round 2 b b a a, round 3
    a a b b.  `round_number` is the number of decisions taken; `conditions` fixes the base order (the plan's)."""
    base = [c for c in (conditions or sampled) if c in sampled]
    order = base if round_number % 2 == 0 else base[::-1]
    return [c for c in order for _ in range(2)]


def run_limited(command, prompt, out, cwd, env, timeout):
    """Run in its own process group; at the hard limit kill the whole group (Codex and every shell it started).
    Returns the exit code, or 'timeout'.  Killing Codex drops its HTTP stream, which makes the frontend and then
    Strata cancel the generation (`wait_engine_idle` confirms it)."""
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT, text=True,
                               cwd=cwd, env=env, start_new_session=True)
    try:
        process.communicate(prompt, timeout=max(timeout, 0.1))
        return process.returncode
    except subprocess.TimeoutExpired:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                break
            try:
                process.wait(timeout=KILL_GRACE_SECONDS)
                break
            except subprocess.TimeoutExpired:
                continue
        process.wait()
        return 'timeout'


def wait_engine_idle(model_base, key, limit=ENGINE_IDLE_LIMIT_SECONDS):
    """After a forced stop: poll Strata's /v1/status (through the frontend) until no request runs or waits.
    Returns the seconds waited; raises if the engine is still busy at the limit."""
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    started = time.monotonic()
    while True:
        request = urllib.request.Request(model_base + '/v1/status', headers={'Authorization': 'Bearer ' + key})
        with opener.open(request, timeout=30) as reply:
            # /v1/status reports activity.in_flight = the running request plus those queued behind it.
            in_flight = (json.load(reply).get('activity') or {}).get('in_flight')
        if in_flight == 0:
            return time.monotonic() - started
        if time.monotonic() - started > limit:
            raise RuntimeError(f'Engine still has {in_flight} requests in flight {limit} s after the forced stop')
        time.sleep(2)


def codex_exec(args, workspace, home, key, prompt, log, timeout, resume=None):
    """One `codex exec` turn under a hard limit; returns (exit code or 'timeout', thread id, seconds)."""
    command = [str(CODEX), 'exec', *(['resume', resume] if resume else []), '--json', '--skip-git-repo-check',
               *args, '-']
    # Codex runs inside the workspace, so a relative CODEX_HOME would not resolve there.
    env = dict(os.environ, CODEX_HOME=str(Path(home).resolve()), STRATA_API_KEY=key)
    log_path = Path(log)
    offset = log_path.stat().st_size if log_path.exists() else 0
    started = time.monotonic()
    with open(log_path, 'a') as out:
        code = run_limited(command, prompt, out, workspace, env, timeout)
    thread = None
    if resume is None:
        with open(log_path, 'rb') as stream:
            stream.seek(offset)
            added = stream.read().decode('utf-8', errors='replace')
        for line in added.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get('type') == 'thread.started':
                thread = event.get('thread_id')
    return code, thread, time.monotonic() - started


def run_conversation(plan, sequence, folder, args_for, key, settle, seconds_limit, mark=None, in_text=None):
    """One Codex thread over `sequence` (opening, batches, question turns), one `codex exec` (resume) per turn.
    The limit covers the whole conversation and each turn gets what is left; at the limit the turn is killed,
    `settle()` waits for Strata to go idle, and no further turn is sent (unanswered questions score zero)."""
    workspace, home = folder / 'workspace', folder / 'codex-home'
    workspace.mkdir(parents=True)
    home.mkdir()
    subprocess.run(['git', 'init', '-q'], cwd=workspace, check=True)
    log, thread, turns, timed_out = folder / 'codex.jsonl', None, [], False
    args = args_for(folder)
    deadline = time.monotonic() + seconds_limit
    log_start = mark() if mark else None
    for item in sequence:
        left = deadline - time.monotonic()
        if left <= 0:
            timed_out = True
            break
        code, started, seconds = codex_exec(args, workspace, home, key, item['text'], log, left,
                                            resume=thread)
        thread = thread or started
        turns.append({'turn': item['label'], 'exit': code, 'seconds': seconds})
        if code == 'timeout':
            timed_out = True
            turns[-1]['engine_idle_after_seconds'] = settle()
        if code != 0:
            break
    log_end = mark() if mark else None
    path = rollout(home, timed_out)
    analysis = analyse_session(path, in_text)
    save(folder / 'session-analysis.json', analysis)
    return {'thread': thread, 'turns': turns, 'turns_planned': len(sequence), 'timed_out': timed_out,
            'work_seconds': sum(t['seconds'] for t in turns), 'log_bytes': [log_start, log_end],
            'rollout': str(path) if path else None}, analysis


def run_window(plan, data, spec, folder, args_for, key, mark, settle):
    """One scored instance: the whole v2 conversation; scored with its own measured timeline (window_bank.score)."""
    session, analysis = run_conversation(plan, data['sequence'], folder, args_for, key, settle,
                                         plan['instance_seconds_limit'], mark, window_bank.finder(data))
    replies = [r['text'] for r in analysis['replies'] if r['turn'].startswith('questions ')]
    timeline = complete_timeline(analysis['timeline'], len(data['checkpoint_positions']))
    scored = window_bank.score(data, replies, timeline)
    acks = ack_problems(analysis)
    return {**session, 'score': scored['score'], 'raw_score': scored['raw_score'], 'scoring': scored,
            'compactions': analysis['compactions'], 'tool_calls': analysis['tool_calls'], 'loop': analysis['loop'],
            'ack_problems': len(acks), 'ack_examples': acks[:5],
            'summary_retention': retention(data, analysis['compactions']),
            'effect_problems': window_effect(spec, analysis) + (
                [] if session['timed_out'] or len(replies) == len(data['checkpoint_positions'])
                else [f'{len(replies)} question turns answered of {len(data["checkpoint_positions"])}'])}


def complete_timeline(points, checkpoints):
    """Checkpoints never reached (hard limit) still score zero; they count as not in raw text, context unknown."""
    points = list(points)
    for n in range(len(points) + 1, checkpoints + 1):
        points.append({'label': f'questions {n}', 'raw': [], 'compactions_after': [], 'context_tokens': None,
                       'answered': False, 'reached': False})
    return points


def loaded_startup_sha():
    """The engine loads the startup prompt without the deprecated loop prevention block."""
    import sys
    sys.path.append(str(Path(__file__).resolve().parents[2] / 'src'))
    from startup_instructions import startup_prompt_bytes
    return sha(startup_prompt_bytes(STARTUP.read_bytes(), False))


def engine_effect(log, health, spec, configuration, service_log=''):
    """Engine window and startup prompt as the engine actually ran them."""
    from tools.metrics.prompt_policy import verify_loaded_startup
    from tools.tuning.arw_dimension import verify_effect
    problems = []
    try:
        verify_loaded_startup(health.get('startup_instructions'), loaded_startup_sha())
    except ValueError as error:
        problems.append(str(error))
    if health.get('max_context') not in (None, spec['context_window']):
        problems.append(f'native health reports max_context {health.get("max_context")}')
    checks = {'context_window': spec['context_window'], **spec.get('checks', {})}
    effect = verify_effect(log, [], {}, configuration, checks, service_log)
    return problems + effect['problems'], effect


def session_records(log, sessions, offset):
    """Engine token records per session window.  The log is parsed whole, then each record goes to the one whose byte
    window holds the start of its line: an offset taken while a line was being written must not split the record."""
    from tools.metrics.strata_tokens import parse_engine_log
    starts, position = [], 0
    for line in log.splitlines(keepends=True):  # the same line split as parse_engine_log, measured in bytes
        starts.append(position + offset)
        position += len(line.encode())
    windows = [s['log_bytes'] for s in sessions]
    grouped = [[] for _ in sessions]
    for r in parse_engine_log(log):
        byte = starts[r['log_line'] - 1]
        for i, (start, end) in enumerate(windows):
            if start <= byte < end:
                grouped[i].append(r)
                break
    return grouped


def verify_pinned_codex(plan):
    from tools.strata.native_cli_binding import pinned_codex
    bound = pinned_codex()
    expected = (plan.get('fixed_conditions') or {}).get('native_cli_sha256')
    if expected and bound['sha256'] != expected:
        raise ValueError('Native Codex binary differs from the frozen plan')
    return bound


def run_window_block(plan, data, name, slots, out):
    """The window instances of one condition back to back under one lease and one load (measurement rule 预热与连跑):
    start the model on the condition's tier -> verify it -> an unscored warm-up conversation (the opening and the
    first `warmup_batches` batches of the same workload, its own thread) -> each scored instance in a fresh thread ->
    stop the model and capture the engine log, split into per-instance windows.  Returns the instance records."""
    verify_pinned_codex(plan)
    from tools.ops.measurement_host import MeasurementHost
    from tools.strata.engine_log import stop_and_capture_engine_log
    from tools.metrics.strata_tokens import engine_rates, sum_engine_tokens, task_rates
    spec = plan['conditions'][name]
    folder = out / ('block-' + '-'.join(f'{s:02d}' for s in slots) + '-' + name)
    folder.mkdir(parents=True)
    host = MeasurementHost()
    save(folder / 'sources.json', host.verify_sources())
    owner = host.controller(folder / 'controller')
    records, block = [], {'condition': name, 'slots': slots, 'started': datetime.now().isoformat(timespec='seconds')}
    with owner:
        offset, service_offset = host.log_offset(plan['model']), host.log_offset()
        save(folder / 'log-offsets.json', {'engine_log': offset, 'service_log': service_offset})
        try:
            state, load = owner.start(model=plan['model'], context_window=spec['context_window'])
            health = state.get('native_health') or {}
            block.update(status=state.get('status'), load_seconds=load, native_health=health)
            save(folder / 'start.json', block)
            args_for = lambda here: codex_overrides(plan, spec, here, owner.model_base + '/v1')
            mark = lambda: host.log_offset(plan['model'])
            settle = lambda: wait_engine_idle(owner.model_base, owner.key)
            warm = data['sequence'][:1 + plan['warmup_batches']]
            block['warmup'], _ = run_conversation(plan, warm, folder / 'warmup', args_for, owner.key, settle,
                                                  plan['warmup_seconds_limit'], mark)
            cleanup_instance(folder / 'warmup')
            save(folder / 'start.json', block)
            for slot in slots:
                here = folder / f'{slot:02d}-{name}'
                record = {'slot': slot, 'condition': name, 'block': folder.name,
                          'started': datetime.now().isoformat(timespec='seconds')}
                record.update(run_window(plan, data, spec, here, args_for, owner.key, mark, settle))
                save(here / 'instance.json', record)  # on disk at once; tokens are added after the block
                records.append(record)
                cleanup_instance(here)
        finally:
            stopped, requests, tokens = stop_and_capture_engine_log(owner, host.installation, plan['model'], offset,
                                                                    folder, host)
            block.update(stop=stopped.get('status'), tokens=tokens,
                         max_request_input=max((r['input'] for r in requests), default=None))
            save(folder / 'start.json', block)
    log = (folder / 'engine-request-log.txt').read_text()
    service_log = host.log_bytes_since(None, service_offset).decode(errors='replace')
    (folder / 'service-log-since-start.txt').write_text(service_log)
    sessions = [block['warmup'], *records]
    for session, own in zip(sessions, session_records(log, sessions, offset)):
        session.update(tokens=sum_engine_tokens(own), requests=len(own), **engine_rates(own),
                       max_request_input=max((r['input'] for r in own), default=None))
        if session is not block['warmup']:
            session.update(over_verified_record(own, plan['verified_prompt_tokens'], session['scoring']))
        if session is not block['warmup']:
            session.update(task_rates(session['tokens'], session['work_seconds']),
                           reused_share=(session['tokens']['cached_input'] / (session['tokens']['cached_input']
                                         + session['tokens']['uncached_input'])) if session['tokens'] else None)
    engine_problems, effect = engine_effect(log, block.get('native_health') or {}, spec,
                                            host.configuration(plan['model']), service_log)
    block['engine_effect'] = {'problems': engine_problems, 'engine': effect}
    save(folder / 'start.json', block)
    for record in records:
        problems = engine_problems + record['effect_problems']
        record['effect'] = {'ok': not problems, 'problems': problems}
        save(folder / f'{record["slot"]:02d}-{name}' / 'instance.json', record)
    return records


def run_claude_window(plan, data, name, out, seconds_limit=None, mock_base=None):
    """Claude Code mechanism check of the window workload (design §2.4: pilot only, one per tier, not judged):
    the same conversation through tools.strata.claude_headless.run_conversation on this condition's tier, then
    compaction positions, ACK compliance, parsed answers and the model-dependent split, as for Codex."""
    from tools.strata import claude_headless
    from src.model_process import model_slug
    spec = plan['conditions'][name]
    folder = out / f'claude-{name}'
    result = claude_headless.run_conversation(
        folder, [s['text'] for s in data['sequence']], model_slug(plan['model']),
        plan['fixed_conditions']['effort'], spec['context_window'],
        seconds_limit or plan['instance_seconds_limit'], label=f'window-{name}', mock_base=mock_base)
    analysis = claude_headless.conversation_analysis(folder / 'stream.jsonl', turn_label,
                                                     window_bank.finder(data))
    replies = [r['text'] for r in analysis['replies'] if r['turn'].startswith('questions ')]
    points = [{'label': r['turn'], 'raw': r['raw'], 'compactions_after': r['compactions_after'],
               'context_tokens': r['context_tokens'], 'answered': r['result'] is not None,
               'in_text_ids': r.get('in_text_ids')}
              for r in analysis['replies'] if r['turn'].startswith('questions ')]
    scored = window_bank.score(data, replies, complete_timeline(points, len(data['checkpoint_positions'])))
    acks = ack_problems(analysis)
    record = {'condition': name, 'harness': 'claude-code', 'score': scored['score'], 'raw_score': scored['raw_score'],
              'scoring': scored, 'compactions': analysis['compactions'], 'tool_calls': analysis['tool_calls'],
              'ack_problems': len(acks), 'ack_examples': acks[:5], 'work_seconds': result.get('work_seconds'),
              'summary_retention': retention(data, analysis['compactions']),
              'turns_done': len(result.get('turns', [])), 'turns_planned': len(data['sequence']),
              'hard_interrupt': result.get('hard_interrupt'), 'engine_tokens': result.get('engine_tokens'),
              'effect_problems': window_effect(spec, analysis)}
    log = folder / 'engine-request-log.txt'
    if log.exists():
        record.update(over_verified_requests(log.read_text(), plan.get('verified_prompt_tokens')))
    save(folder / 'window-result.json', record)
    return record


def request_kind(output_tokens):
    """Rough kind of a window-workload request by its output: an ACK (a few tokens), a checkpoint's answers
    (hundreds) or a compaction summary (thousands)."""
    return 'ack' if output_tokens < 200 else 'questions' if output_tokens < 2000 else 'compaction'


def retention(data, compactions):
    """summary_retention for every compaction with a summary.  A Claude Code compaction that ran before a turn's
    request (`during_turn`) summarised the turns before it; a Codex one, the turn it followed."""
    labels = [x['label'] for x in data['sequence']]
    rows = []
    for c in compactions:
        after = c['after_user_turn']
        if c.get('during_turn') and after in labels:
            after = labels[labels.index(after) - 1]
        if after in labels and c.get('summary'):
            row = window_bank.summary_retention(data, after, c['summary'])
            row.pop('rows')
            rows.append(row)
    return rows


def over_verified_record(records, verified, scoring):
    """Requests above the verified prompt length, recorded only (design §3, decision A 2026-10-24): the largest
    input, how many, of which kind, and which scored outputs depend on them: compaction summaries made from an
    over-length request, and answers given at >=150K."""
    over = [{'input': r['input'], 'output': r['output'], 'kind': request_kind(r['output'])}
            for r in records if r['input'] > verified]
    return {'over_verified': over, 'over_verified_count': len(over),
            'over_verified_summaries': sum(r['kind'] == 'compaction' for r in over),
            'answers_at_150k_or_more': sum(1 for r in scoring.get('rows', []) if r.get('bin') == '>=150K')}


def over_verified_requests(log, verified):
    """Largest request input of an engine log and the requests above the verified prompt length (recorded only;
    the Claude Code mechanism check never fails on it)."""
    from tools.metrics.strata_tokens import parse_engine_log
    requests = parse_engine_log(log)
    over = [{'input': r['input'], 'output': r['output'], 'kind': request_kind(r['output'])}
            for r in requests if verified and r['input'] > verified]
    return {'max_request_input': max((r['input'] for r in requests), default=None), 'requests': len(requests),
            'over_verified': over}


def cleanup_instance(here):
    """Measurement rule 存放: drop the empty recall workspace and the scratch CODEX_HOME material that is not the
    session record (the rollout and session analysis stay)."""
    import shutil
    shutil.rmtree(here / 'workspace', ignore_errors=True)
    for child in (here / 'codex-home').iterdir() if (here / 'codex-home').exists() else []:
        if child.name != 'sessions':
            shutil.rmtree(child, ignore_errors=True) if child.is_dir() else child.unlink(missing_ok=True)


def run(plan_path, out, limit=None):
    """Run the scheduled instances not yet done; stop at the end of the round so the staged decision can be taken."""
    plan, data = load_plan(plan_path)
    verify_pinned_codex(plan)
    if (plan.get('authorization') or {}).get('approved') is not True:
        raise ValueError('This plan is not approved for model runs')
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    progress_path = out / 'progress.json'
    progress = json.loads(progress_path.read_text()) if progress_path.exists() else \
        {'order': list(plan['first_round']), 'instances': [], 'decisions': [], 'tied': []}
    order, done = progress['order'], progress['instances']
    if [r['condition'] for r in done] != order[:len(done)]:
        raise ValueError('Recorded instances differ from the recorded schedule')
    if done and not done[-1]['effect_ok']:
        raise RuntimeError('The last instance failed its effect check; assess the impact before continuing')
    return run_window_blocks(plan, data, out, progress, progress_path, limit)


def run_window_blocks(plan, data, out, progress, progress_path, limit=None):
    """Pending window slots in blocks of consecutive same-condition slots (one lease and load per block)."""
    order, done = progress['order'], progress['instances']
    pending = list(range(len(done), len(order)))[:limit]
    while pending:
        name = order[pending[0]]
        slots = []
        while pending and order[pending[0]] == name:
            slots.append(pending.pop(0) + 1)
        records = run_window_block(plan, data, name, slots, out)
        for record in records:
            done.append({'slot': record['slot'], 'condition': name, 'score': record['score'],
                         'raw_score': record['raw_score'], 'work_seconds': record['work_seconds'],
                         'effect_ok': record['effect']['ok'],
                         'folder': f'{record["block"]}/{record["slot"]:02d}-{name}'})
        save(progress_path, progress)
        failed = [r for r in records if not r['effect']['ok']]
        if failed:
            raise RuntimeError(f'Instances {[r["slot"] for r in failed]} failed their effect check: '
                               f'{[r["effect"]["problems"] for r in failed]}')
    return progress


def decide(out, plan_path):
    """Staged decision over the candidates still sampled; on 'continue' the next round (+2 each) is scheduled."""
    plan, _ = load_plan(plan_path)
    if plan.get('pilot'):
        raise ValueError('A pilot checks the mechanism, it takes no decision')
    progress_path = Path(out) / 'progress.json'
    progress = json.loads(progress_path.read_text())
    if len(progress['instances']) != len(progress['order']):
        raise ValueError('The current round is not complete')
    sampled = progress['decisions'][-1]['sampled_next'] if progress['decisions'] else list(plan['conditions'])
    scores = {n: [r['score'] for r in progress['instances'] if r['condition'] == n] for n in sampled}
    result = staged_decision.judge_many(scores, len(plan['conditions']))
    progress['tied'] += result['tied']
    result['tie_group'] = [result['leader'], *progress['tied']] if result['decision'] == 'equivalent' else None
    progress['decisions'].append(result)
    if result['decision'] == 'continue':
        progress['order'] += next_round(result['sampled_next'], len(progress['decisions']), list(plan['conditions']))
    save(progress_path, progress)
    return result


def check(plan_path):
    """No-model review of a plan: frozen input, conditions, schedule, Codex binary, workload self check, sandbox."""
    plan, data = load_plan(plan_path)
    codex = CODEX.read_bytes()
    if sha(codex) != plan['fixed_conditions']['native_cli_sha256']:
        raise ValueError('Native Codex binary differs from the frozen plan')
    own = window_bank.self_check(data)
    from tools.tuning.sandbox_probe import probe
    folder = ROOT / '.tmp/sandbox-probe' / datetime.now().strftime('%Y%m%d-%H%M%S')
    isolated = probe(folder)
    return {'workload': plan['workload'], 'input_sha256': plan['input']['sha256'], 'self_check': own,
            'sandbox_probe': {'ok': isolated['ok'], 'problems': isolated['problems'], 'folder': str(folder)},
            'first_round': plan['first_round'],
            'second_round_if_all_open': next_round(list(plan['conditions']), 1, list(plan['conditions'])),
            'conditions': {n: {'context_window': plan['conditions'][n]['context_window']} for n in plan['conditions']}}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    for command in ('check', 'run', 'decide', 'claude-window'):
        p = sub.add_parser(command)
        p.add_argument('--plan', type=Path, required=True)
        if command != 'check':
            p.add_argument('--out', type=Path, required=True)
        if command == 'claude-window':
            p.add_argument('--condition', required=True)
        if command == 'run':
            p.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.command == 'check':
        result = check(args.plan)
    elif args.command == 'claude-window':
        plan, data = load_plan(args.plan)
        if (plan.get('authorization') or {}).get('approved') is not True:
            raise ValueError('This plan is not approved for model runs')
        from tools.strata.claude_headless import pinned_binary
        pinned_binary()
        result = run_claude_window(plan, data, args.condition, Path(args.out).resolve())
        result = {k: v for k, v in result.items() if k != 'scoring'} | {
            'C1': result['scoring'].get('C1'), 'C2': result['scoring'].get('C2')}
    elif args.command == 'run':
        result = run(args.plan, args.out, args.limit)
    else:
        result = decide(args.out, args.plan)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
