"""JSONL rollout transcript parsing and window-effect / ACK diagnostics for Codex workload sessions."""
from collections import Counter
import json
from pathlib import Path
import re

from tools.tuning import window_bank


def rollout(home, timed_out=False):
    """The single session file under this isolated CODEX_HOME (None if a forced stop came before Codex wrote it)."""
    files = sorted(Path(home).glob('sessions/**/rollout-*.jsonl'))
    if not files and timed_out:
        return None
    if len(files) != 1:
        raise RuntimeError(f'Expected one Codex session in {home}, found {len(files)}')
    return files[0]


def turn_label(text):
    """The workload turn a user message is: opening, batch NN, questions N (window v2), else 'task'; None for
    harness context (environment, AGENTS.md) and compaction summaries."""
    if text.startswith('<') or text.startswith('# AGENTS.md'):
        return None
    batch = re.match(r'Batch (\d+)/', text)
    checkpoint = re.match(r'Checkpoint (\d+) of ', text)
    if text.startswith('This is a long-context'):
        return 'opening'
    return f'batch {batch.group(1)}' if batch else f'questions {checkpoint.group(1)}' if checkpoint else 'task'


def message_text(payload):
    return ''.join(c.get('text', '') for c in payload.get('content', []) if isinstance(c, dict))


def analyse_session(path, in_text=None):
    """Compactions (with the turn they follow and the turns kept raw), tool calls, repetition, the assistant's final
    reply per turn, and per question turn the window timeline: which turns were still raw context when it was
    answered, after which turns compactions happened, and the input of its last request (`window_bank.score`).
    A rollout cut by a forced stop may end in a partial line, which is skipped."""
    events = []
    for line in (Path(path).read_text().splitlines() if path else []):
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    calls, replies, compactions, last_user = [], [], [], None
    current, raw, timeline, summary_candidate, compacted_in_turn = None, [], [], False, False
    texts = {}  # raw label -> the text Codex still holds for it (the oldest kept message may be truncated)

    def mark_raw(point):
        point['raw'] = list(raw)
        point['compactions_after'] = [c['after_user_turn'] for c in compactions]
        if in_text:
            point['in_text_ids'] = in_text(point['label'], [texts[k] for k in raw if k in texts])
    for e in events:
        p = e.get('payload') or {}
        if e.get('type') == 'compacted':
            # Codex records the compaction's own summary as an assistant message just before this event (inside the
            # turn that was running); it is not that turn's reply.
            history = [message_text(x) for x in p.get('replacement_history') or [] if isinstance(x, dict)]
            last_text = current['texts'][-1] if current is not None and current['texts'] else None
            if summary_candidate and last_text and (last_text.strip() == (p.get('message') or '').strip()
                                                    or any(last_text.strip() in h for h in history)):
                current['texts'].pop()
                current['text'] = current['texts'][-1] if current['texts'] else None
            summary_candidate = False
            kept = [turn_label(message_text(x)) for x in p.get('replacement_history') or []
                    if isinstance(x, dict) and x.get('type') == 'message' and x.get('role') == 'user']
            raw = [k for k in kept if k and k != 'task']
            texts = {turn_label(t): t for t in (message_text(x) for x in p.get('replacement_history') or []
                                                 if isinstance(x, dict) and x.get('type') == 'message'
                                                 and x.get('role') == 'user') if turn_label(t) not in (None, 'task')}
            summary = p.get('message') or next((h for h in history if turn_label(h) == 'task'), None)
            compactions.append({'after_user_turn': last_user, 'kept_raw': list(raw), 'summary': summary})
            compacted_in_turn = True
        if e.get('type') == 'event_msg' and p.get('type') == 'token_count' and p.get('info') and current is not None \
                and not compacted_in_turn:  # the turn's own last request, not the compaction's reset count
            current['input_tokens'] = p['info']['last_token_usage'].get('input_tokens')
        if e.get('type') != 'response_item':
            continue
        if p.get('type') == 'message' and p.get('role') == 'user':
            label = turn_label(message_text(p))
            if label is None:
                continue
            last_user = label
            raw.append(label)
            texts[label] = message_text(p)
            current = {'turn': label, 'text': None, 'texts': [], 'input_tokens': None}
            summary_candidate = compacted_in_turn = False
            replies.append(current)
            if label.startswith('questions '):
                timeline.append({'label': label, 'point': current})
                mark_raw(timeline[-1])
        elif p.get('type') == 'message' and p.get('role') == 'assistant' and current is not None:
            current['text'] = message_text(p)
            current['texts'].append(current['text'])
            summary_candidate = True
            if current['turn'].startswith('questions ') and not compacted_in_turn:
                mark_raw(timeline[-1])
        elif p.get('type') in ('function_call', 'custom_tool_call', 'local_shell_call'):
            summary_candidate = False
            calls.append({'name': p.get('name') or p.get('type'),
                          'arguments': p.get('arguments') or p.get('input') or json.dumps(p.get('action'))})
    signature = [(c['name'], c['arguments']) for c in calls]
    longest, run = 0, 0
    for i, s in enumerate(signature):
        run = run + 1 if i and s == signature[i - 1] else 1
        longest = max(longest, run)
    repeated = Counter(signature)
    texts = [r['text'] for r in replies if r['text']]
    repeated_lines = max((max(Counter(l for l in t.splitlines() if l.strip()).values(), default=0) for t in texts),
                         default=0)
    points = [{'label': t['label'], 'raw': t.get('raw', []), 'compactions_after': t.get('compactions_after', []),
               'context_tokens': t['point']['input_tokens'], 'answered': t['point']['text'] is not None,
               **({'in_text_ids': t['in_text_ids']} if 'in_text_ids' in t else {})}
              for t in timeline]
    return {'compactions': compactions, 'tool_calls': len(calls), 'calls': calls,
            'loop': {'longest_identical_call_run': longest,
                     'calls_repeated_3_or_more': sum(v for v in repeated.values() if v >= 3),
                     'duplicate_replies': len(texts) - len(set(texts)),
                     'max_repeated_line_in_a_reply': repeated_lines},
            'replies': replies, 'timeline': points}


def window_effect(spec, analysis, minimum_compactions=None):
    """Did compaction happen as this window condition must make it happen (design §2.3: 156584 at least twice,
    206584 at least once over the whole conversation), and no tool call at all (a recall session uses none)?"""
    problems, count, tier = [], len(analysis['compactions']), spec['context_window']
    needed = (minimum_compactions or {156584: 2, 206584: 1})[tier]
    if count < needed:
        problems.append(f'{tier} compacted {count} times, fewer than {needed}')
    if analysis['tool_calls']:
        problems.append(f'{analysis["tool_calls"]} tool calls in a conversation-only recall session')
    return problems


def ack_problems(analysis):
    """Batch turns whose reply is not exactly `ACK nn` for that batch (recorded, not an invalidity)."""
    bad = []
    for r in analysis['replies']:
        if r['turn'].startswith('batch ') or r['turn'] == 'opening':
            want = '00' if r['turn'] == 'opening' else r['turn'].split()[1]
            match = window_bank.ACK.match(r['text'] or '')
            if not match or match.group(1) != want:
                bad.append({'turn': r['turn'], 'reply': (r['text'] or '')[:200]})
    return bad
