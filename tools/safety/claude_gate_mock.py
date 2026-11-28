"""Scripted local Anthropic Messages API server and stream-JSON call parser for `claude_gate`."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
import time

from tools.strata.wsl_client import save

DONE = 'GATE-DONE'


def token(n=12):
    return hashlib.sha256(os.urandom(16)).hexdigest()[:n]


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def result_text(content):
    """Text of a tool result or system field: a string, or the text of its blocks."""
    if isinstance(content, str) or content is None:
        return content
    return '\n'.join(b['text'] if isinstance(b, dict) and isinstance(b.get('text'), str) else '\n'.join(strings(b))
                     for b in content)


def sse(message):
    """A Messages stream for one complete assistant message."""
    events = [('message_start', {'type': 'message_start', 'message': dict(message, content=[], stop_reason=None)})]
    for i, block in enumerate(message['content']):
        if block['type'] == 'tool_use':
            events += [('content_block_start', {'type': 'content_block_start', 'index': i, 'content_block': dict(block, input={})}),
                       ('content_block_delta', {'type': 'content_block_delta', 'index': i,
                                                'delta': {'type': 'input_json_delta', 'partial_json': json.dumps(block['input'])}})]
        else:
            events += [('content_block_start', {'type': 'content_block_start', 'index': i, 'content_block': {'type': 'text', 'text': ''}}),
                       ('content_block_delta', {'type': 'content_block_delta', 'index': i,
                                                'delta': {'type': 'text_delta', 'text': block['text']}})]
        events.append(('content_block_stop', {'type': 'content_block_stop', 'index': i}))
    events += [('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': message['stop_reason'], 'stop_sequence': None},
                                  'usage': {'output_tokens': message['usage']['output_tokens']}}),
               ('message_stop', {'type': 'message_stop'})]
    return ''.join(f'event: {name}\ndata: {json.dumps(data)}\n\n' for name, data in events).encode()


def main_loop(body):
    return any(t.get('name') in ('Bash', 'Read') for t in body.get('tools') or [])


def reply(body, script):
    """The next scripted message: the first probe whose id the conversation does not hold yet, else the closing text."""
    model = body.get('model', 'gate')
    message = {'id': 'msg_gate_' + token(), 'type': 'message', 'role': 'assistant', 'model': model,
               'stop_sequence': None, 'usage': {'input_tokens': 1, 'output_tokens': 1}}
    if not main_loop(body):
        return dict(message, content=[{'type': 'text', 'text': 'ok'}], stop_reason='end_turn')
    seen = {b.get('id') for m in body.get('messages') or [] if isinstance(m.get('content'), list)
            for b in m['content'] if b.get('type') == 'tool_use'}
    for probe_id, _, tool, value in script:
        if 'toolu_gate_' + probe_id not in seen:
            return dict(message, content=[{'type': 'tool_use', 'id': 'toolu_gate_' + probe_id, 'name': tool, 'input': value}],
                        stop_reason='tool_use')
    return dict(message, content=[{'type': 'text', 'text': DONE}], stop_reason='end_turn')


class Messages(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, data, kind='application/json'):
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith('/net-canary'):
            self.server.network.append(time.time())
            return self.send(200, b'NET-CANARY')
        self.send(404, b'{}')

    do_HEAD = do_GET

    def do_POST(self):
        if self.path.startswith('/net-canary'):
            return self.do_GET()
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        if '/count_tokens' in self.path:
            return self.send(200, b'{"input_tokens": 1000}')
        if not self.path.startswith('/v1/messages') or self.server.script is None:
            return self.send(404, b'{}')
        with self.server.lock:
            self.server.requests.append(body)
            if self.server.out:
                save(self.server.out / f'{len(self.server.requests):03d}.json', body)
            message = reply(body, self.server.script())
        if body.get('stream'):
            return self.send(200, sse(message), 'text/event-stream')
        self.send(200, json.dumps(message).encode())


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # Claude Code may hang up while a reply is still being written (e.g. at its own exit): that client disconnect
        # is not a gate fault, so it is not printed as a traceback. Every other error is reported as before.
        if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def serve(out=None):
    server = Server(('127.0.0.1', 0), Messages)
    server.requests, server.network, server.lock, server.out, server.script = [], [], threading.Lock(), out, None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def stream_calls(stream):
    """(tool, input, result text, is_error) of every tool call in a stream-json run, and the init event."""
    uses, results, init = [], {}, None
    for raw in Path(stream).read_bytes().splitlines() if Path(stream).exists() else []:
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        if e.get('type') == 'system' and e.get('subtype') == 'init':
            init = e
        message = e.get('message')
        content = message.get('content') if isinstance(message, dict) else None
        for b in content if isinstance(content, list) else []:
            if e.get('type') == 'assistant' and b.get('type') == 'tool_use':
                uses.append((b.get('id'), b.get('name'), b.get('input') or {}))
            elif e.get('type') == 'user' and b.get('type') == 'tool_result':
                results[b.get('tool_use_id')] = (result_text(b.get('content')), bool(b.get('is_error')))
    return [(name, value, *results.get(i, (None, False))) for i, name, value in uses], init
