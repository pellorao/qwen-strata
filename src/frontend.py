"""Resident frontend, listening only on the WSL virtual adapter: one exclusive lease, model lifecycle and native Strata passthrough."""
from enum import Enum
import hashlib
import hmac
import http.client
import ipaddress
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import sys
import threading
import time

from brave_search import BraveSearch
import hosted_search
import loop_reminder
import output_limit
from model_process import PUBLIC_START_OPTIONS, ROOT, ModelProcess

MAX_BODY = 64 * 1024 * 1024
UPSTREAM_TIMEOUT = 900
BIND_RETRY = 10
# A model outlives its lease so the next caller with the same options skips the load (about 16 s and
# 36 GB of SSD reads here); it is stopped after this many idle minutes without a lease. 0 keeps it.
IDLE_STOP_MINUTES = 30
IDLE_CHECK_SECONDS = 30
# Thinking budget and total output per effort, used when a request names neither.
# There is no 'none' effort: every request thinks, and one asking for none is refused.
EFFORT_BUDGETS = {'low': (2048, 8192), 'medium': (4096, 16384),
                  'high': (8192, 24576), 'xhigh': (8192, 24576), 'max': (8192, 24576)}
GENERATION = ('/v1/chat/completions', '/v1/responses', '/v1/messages', '/v1/messages/count_tokens')


def interface_address(prefix):
    """IPv4 address of the first network interface whose name starts with `prefix`, or None while it has none.
    Read at every frontend start: the WSL virtual adapter's address is assigned by Windows and may change."""
    import psutil
    for name, addresses in sorted(psutil.net_if_addrs().items()):
        if name.startswith(prefix):
            for address in addresses:
                if address.family.name == 'AF_INET':
                    return address.address
    return None


def log(message):
    """One frontend log line with local time to the millisecond, for work-time accounting."""
    now = time.time()
    print(time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now)) + f'.{int(now % 1 * 1000):03d} {message}',
          file=sys.stderr, flush=True)


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def local_networks():
    import psutil
    networks = [ipaddress.ip_network('127.0.0.0/8')]
    for addresses in psutil.net_if_addrs().values():
        for address in addresses:
            if address.family.name == 'AF_INET' and address.netmask:
                networks.append(ipaddress.ip_network(f'{address.address}/{address.netmask}', strict=False))
    return networks


def guardian_request(body):
    """Codex's approval reviewer, told apart by the turn metadata Codex sends with every request
    (client_metadata["x-codex-turn-metadata"], a JSON string), never by its prompt."""
    meta = body.get('client_metadata')
    raw = meta.get('x-codex-turn-metadata') if isinstance(meta, dict) else None
    try:
        turn = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        return False
    return isinstance(turn, dict) and turn.get('thread_source') == 'guardian_review'


def apply_messages_budget(body, defaults):
    """Cap the thinking of a Messages request (Claude Code) as Chat and Responses are capped.  Strata honours
    thinking.budget_tokens as a real budget (since 0.1.45), but Claude Code sends thinking adaptive with no
    budget, so the hard cap is Strata's own reasoning_budget_tokens.  A request that turns thinking off, or names its own budget, is left alone; a
    smaller budget_tokens is kept as the cap.  Messages always carry max_tokens, so the budget is at most half
    of it, and Strata keeps room for the answer (#984).  Claude Code sends thinking adaptive, effort high and
    max_tokens CLAUDE_CODE_MAX_OUTPUT_TOKENS (24576 in the manual's example), which gives high's 8192."""
    thinking = body.get('thinking') if isinstance(body.get('thinking'), dict) else {}
    if thinking.get('type') == 'disabled' or 'reasoning_budget_tokens' in body:
        return body
    config = body.get('output_config') if isinstance(body.get('output_config'), dict) else {}
    effort = config.get('effort') or defaults.get('reasoning_effort', 'high')
    budget = EFFORT_BUDGETS.get(effort, EFFORT_BUDGETS['high'])[0]
    if effort == defaults.get('reasoning_effort'):
        budget = defaults.get('reasoning_budget_tokens', budget)
    asked = thinking.get('budget_tokens')
    if type(asked) is int and 0 < asked < budget:
        budget = asked
    if type(body.get('max_tokens')) is int and body['max_tokens'] > 0:
        budget = min(budget, body['max_tokens'] // 2)
    if budget:
        body['reasoning_budget_tokens'] = budget
    return body


def apply_reasoning_defaults(body, path, defaults):
    """Fill effort, thinking budget and output limit a Chat or Responses request leaves out."""
    responses = path == '/v1/responses'
    if responses:
        reasoning = dict(body.get('reasoning') or {})
        effort = reasoning.setdefault('effort', defaults.get('reasoning_effort', 'high'))
        body['reasoning'] = reasoning
        output = 'max_output_tokens'
    else:
        effort = body.setdefault('reasoning_effort', defaults.get('reasoning_effort', 'high'))
        output = 'max_tokens'
    if effort not in EFFORT_BUDGETS:
        raise Refused(400, f'Unsupported reasoning effort {effort!r}; use one of {", ".join(EFFORT_BUDGETS)}.')
    budget, total = EFFORT_BUDGETS[effort]
    if guardian_request(body) and 'guardian_max_tokens' in defaults:
        # A guardian decision is a short JSON verdict, so its limits are its own, whatever effort it names.
        # Strata keeps min(max(512, total // 4), total // 2) of the total for the answer: a total of 1024
        # keeps 512 and leaves the thinking budget its full 512.  bin/qwen-approve uses the same limits.
        budget, total = defaults['guardian_reasoning_budget_tokens'], defaults['guardian_max_tokens']
    elif effort == defaults.get('reasoning_effort'):
        budget = defaults.get('reasoning_budget_tokens', budget)
        total = defaults.get('max_tokens', total)
    explicit_output = body.get(output) is not None
    if not explicit_output:
        body[output] = total
    if budget and 'reasoning_budget_tokens' not in body:
        body['reasoning_budget_tokens'] = min(budget, body[output] // 2) if explicit_output else budget
    return body


class LeaseState(Enum):
    """Explicit lifecycle states of the exclusive lease and resident model."""

    FREE_STOPPED = 'free_stopped'
    FREE_RUNNING = 'free_running'
    HELD_STOPPED = 'held_stopped'
    HELD_RUNNING = 'held_running'
    SHUTTING_DOWN = 'shutting_down'


class LeaseEvent(Enum):
    """Events handled by the Frontend state machine."""

    ACQUIRE = 'acquire'
    RELEASE = 'release'
    START = 'start'
    START_REUSE = 'start_reuse'
    STOP = 'stop'
    STATUS = 'status'
    REQUIRE = 'require'
    PASSTHROUGH = 'passthrough'
    IDLE_TIMEOUT = 'idle_timeout'
    SHUTDOWN = 'shutdown'


TRANSITIONS = {
    (LeaseState.FREE_STOPPED, LeaseEvent.ACQUIRE): LeaseState.HELD_STOPPED,
    (LeaseState.FREE_RUNNING, LeaseEvent.ACQUIRE): LeaseState.HELD_RUNNING,
    (LeaseState.HELD_STOPPED, LeaseEvent.RELEASE): LeaseState.FREE_STOPPED,
    (LeaseState.HELD_RUNNING, LeaseEvent.RELEASE): LeaseState.FREE_RUNNING,
    (LeaseState.HELD_STOPPED, LeaseEvent.START): LeaseState.HELD_RUNNING,
    (LeaseState.HELD_RUNNING, LeaseEvent.START_REUSE): LeaseState.HELD_RUNNING,
    (LeaseState.HELD_STOPPED, LeaseEvent.STOP): LeaseState.HELD_STOPPED,
    (LeaseState.HELD_RUNNING, LeaseEvent.STOP): LeaseState.HELD_STOPPED,
    (LeaseState.HELD_STOPPED, LeaseEvent.STATUS): LeaseState.HELD_STOPPED,
    (LeaseState.HELD_RUNNING, LeaseEvent.STATUS): LeaseState.HELD_RUNNING,
    (LeaseState.HELD_STOPPED, LeaseEvent.REQUIRE): LeaseState.HELD_STOPPED,
    (LeaseState.HELD_RUNNING, LeaseEvent.REQUIRE): LeaseState.HELD_RUNNING,
    (LeaseState.HELD_RUNNING, LeaseEvent.PASSTHROUGH): LeaseState.HELD_RUNNING,
    (LeaseState.FREE_RUNNING, LeaseEvent.IDLE_TIMEOUT): LeaseState.FREE_STOPPED,
    (LeaseState.HELD_STOPPED, LeaseEvent.SHUTDOWN): LeaseState.SHUTTING_DOWN,
}

_KEY_EVENTS = frozenset({
    LeaseEvent.RELEASE,
    LeaseEvent.START,
    LeaseEvent.START_REUSE,
    LeaseEvent.STOP,
    LeaseEvent.STATUS,
    LeaseEvent.REQUIRE,
    LeaseEvent.PASSTHROUGH,
    LeaseEvent.SHUTDOWN,
})
_KEEP = object()


def _extract_startup_instructions(status):
    loaded = ((status or {}).get('native_health') or {}).get('startup_instructions') or {}
    if not loaded:
        return None
    return {k: loaded[k] for k in ('enabled', 'sha256', 'source_sha256', 'loop_prevention_enabled')
            if k in loaded}


class Frontend:
    key_sha256 = None
    loaded_model = None
    idle_since = None
    _shutting_down = False
    _state = None
    _startup_instructions = None
    _snapshot = None

    def __init__(self, model_port):
        self.model = ModelProcess(model_port)
        self.lock = threading.Lock()
        self.key_sha256 = None
        self.loaded_model = None
        self.idle_since = None  # monotonic time the last lease was returned with the model still loaded
        self._shutting_down = False
        self._state = LeaseState.FREE_STOPPED
        self._startup_instructions = None
        self._snapshot = (LeaseState.FREE_STOPPED, None, None)
        self.networks, self.networks_at = [], 0.0
        self.search_results = hosted_search.Results()  # outlive leases: a resumed conversation replays them
        self.new_search_session()

    def new_search_session(self):
        # Pages read for open/find belong to one lease.
        self.search = BraveSearch()

    def allowed(self, client):
        if time.monotonic() - self.networks_at > 60:
            self.networks, self.networks_at = local_networks(), time.monotonic()
        networks = self.networks
        address = ipaddress.ip_address(client)
        return any(address in network for network in networks)

    def _derive_state(self):
        if self._shutting_down:
            return LeaseState.SHUTTING_DOWN
        if self.key_sha256 is not None:
            return LeaseState.HELD_RUNNING if self.loaded_model is not None else LeaseState.HELD_STOPPED
        return LeaseState.FREE_RUNNING if self.loaded_model is not None else LeaseState.FREE_STOPPED

    def _assert_state_invariant_locked(self, state):
        if state is LeaseState.FREE_STOPPED:
            valid = (not self._shutting_down and self.key_sha256 is None
                     and self.loaded_model is None and self.idle_since is None)
        elif state is LeaseState.FREE_RUNNING:
            valid = (not self._shutting_down and self.key_sha256 is None
                     and self.loaded_model is not None and self.idle_since is not None)
        elif state is LeaseState.HELD_STOPPED:
            valid = (not self._shutting_down and self.key_sha256 is not None
                     and self.loaded_model is None and self.idle_since is None)
        elif state is LeaseState.HELD_RUNNING:
            valid = (not self._shutting_down and self.key_sha256 is not None
                     and self.loaded_model is not None and self.idle_since is None)
        elif state is LeaseState.SHUTTING_DOWN:
            valid = self._shutting_down and self.loaded_model is None and self.idle_since is None
        else:
            valid = False
        if not valid:
            raise RuntimeError(f'Frontend state invariant violated for {state.value}.')

    def _sync_state_locked(self):
        if self._state is None:
            self._state = self._derive_state()
            self._snapshot = (self._state, self.loaded_model, self._startup_instructions)
        self._assert_state_invariant_locked(self._state)
        return self._state

    def _verify_key_locked(self, key):
        if not key or self.key_sha256 is None or not hmac.compare_digest(
                hashlib.sha256(key.encode()).hexdigest(), self.key_sha256):
            raise Refused(403, 'A valid lease key is required.')

    def _transition_locked(self, event, *, key=None, key_sha256=_KEEP, loaded_model=_KEEP,
                           idle_since=_KEEP, shutting_down=_KEEP, startup_instructions=_KEEP, commit=True):
        state = self._sync_state_locked()
        if state is LeaseState.SHUTTING_DOWN:
            raise Refused(503, 'Frontend is shutting down.')
        if event in _KEY_EVENTS:
            self._verify_key_locked(key)
        next_state = TRANSITIONS.get((state, event))
        if next_state is None:
            if event is LeaseEvent.ACQUIRE:
                raise Refused(409, 'The model is leased by another caller.')
            if event is LeaseEvent.PASSTHROUGH:
                raise Refused(503, 'No model is running. Start one through /model/start.')
            if event is LeaseEvent.SHUTDOWN:
                raise Refused(409, 'Stop the model before shutting the frontend down.')
            raise Refused(409, f'Cannot {event.value} in state {state.value}.')
        if not commit:
            return next_state
        if key_sha256 is not _KEEP:
            self.key_sha256 = key_sha256
        if loaded_model is not _KEEP:
            self.loaded_model = loaded_model
        if idle_since is not _KEEP:
            self.idle_since = idle_since
        if shutting_down is not _KEEP:
            self._shutting_down = shutting_down
        if startup_instructions is not _KEEP:
            self._startup_instructions = startup_instructions
        if self.loaded_model is None:
            self._startup_instructions = None
        self._state = next_state
        self._assert_state_invariant_locked(next_state)
        self._snapshot = (next_state, self.loaded_model, self._startup_instructions)
        return next_state

    def require(self, key):
        with self.lock:
            self._transition_locked(LeaseEvent.REQUIRE, key=key)

    def health(self):
        # The loaded model's startup-prompt hashes (never the text), so a caller that let
        # another client start the model can still bind the prompt it ran with.
        # Read only the in-memory snapshot: never call model.status() while holding self.lock,
        # or a slow native /health check blocks concurrent /lease/acquire and SSE passthrough.
        if self.lock.acquire(blocking=False):
            try:
                state = self._sync_state_locked()
                loaded = self.loaded_model
                startup = self._startup_instructions if loaded else None
            finally:
                self.lock.release()
        else:
            snapshot = self._snapshot
            if snapshot is not None:
                state, loaded, startup = snapshot
            else:
                state = self._derive_state()
                loaded = self.loaded_model
                startup = self._startup_instructions if loaded else None
        lease = 'held' if state in (LeaseState.HELD_STOPPED, LeaseState.HELD_RUNNING, LeaseState.SHUTTING_DOWN) else 'free'
        return {'service': 'qwen-strata-frontend', 'lease': lease,
                'model': loaded, 'startup_instructions': startup}

    def acquire(self):
        # Never wait behind a holder, who may keep the lock for a whole model load.
        if not self.lock.acquire(blocking=False):
            raise Refused(409, 'The model is leased by another caller.')
        try:
            next_state = self._transition_locked(LeaseEvent.ACQUIRE, commit=False)
            if next_state is LeaseState.HELD_STOPPED and not self.model.stopped():
                self.model.stop()  # a failed start, not a model kept from the previous lease
            key = secrets.token_urlsafe(32)
            key_sha256 = hashlib.sha256(key.encode()).hexdigest()
            self._transition_locked(LeaseEvent.ACQUIRE, key_sha256=key_sha256, idle_since=None)
            self.new_search_session()
            return {'key': key, 'lease': 'held'}
        finally:
            self.lock.release()

    def release(self, key):
        with self.lock:
            state = self._sync_state_locked()
            idle = time.monotonic() if state is LeaseState.HELD_RUNNING else None
            self._transition_locked(LeaseEvent.RELEASE, key=key, key_sha256=None, idle_since=idle)
            self.new_search_session()
            return {'lease': 'free', 'model': self.loaded_model}

    def start(self, key, options, maintenance=False):
        with self.lock:
            state = self._transition_locked(LeaseEvent.REQUIRE, key=key)
            if not maintenance and (not isinstance(options, dict) or set(options) - PUBLIC_START_OPTIONS):
                raise ValueError('Callers choose only the model and a published context_window; '
                                 'engine and request settings are the installation defaults.')
            if not self.model.stopped():
                if state is LeaseState.HELD_RUNNING and self.model.matches(options):
                    self._transition_locked(LeaseEvent.START_REUSE, key=key)
                    return dict(self.model.status(), reused=True)
                self._transition_locked(LeaseEvent.STOP, key=key, loaded_model=None, idle_since=None)
                self.model.stop()
            elif state is LeaseState.HELD_RUNNING:
                self._transition_locked(LeaseEvent.STOP, key=key, loaded_model=None, idle_since=None)
            status = self.model.start(options)
            model_name = status.get('model')
            if not model_name:
                raise RuntimeError('Started model reported no model name.')
            self._transition_locked(LeaseEvent.START, key=key, loaded_model=model_name, idle_since=None,
                                    startup_instructions=_extract_startup_instructions(status))
            return dict(status, reused=False)

    def stop(self, key):
        with self.lock:
            self._transition_locked(LeaseEvent.STOP, key=key, loaded_model=None, idle_since=None)
            return self.model.stop()

    def status(self, key):
        with self.lock:
            self._transition_locked(LeaseEvent.STATUS, key=key)
            return self.model.status()

    def begin_passthrough(self, key):
        with self.lock:
            self._transition_locked(LeaseEvent.PASSTHROUGH, key=key)
            native_key, loaded = self.model.native_key, self.loaded_model
            if not native_key or not loaded:
                raise Refused(503, 'No model is running. Start one through /model/start.')
            return {
                'native_key': native_key,
                'loaded_model': loaded,
                'reasoning_defaults': dict(self.model.reasoning_defaults),
                'port': self.model.port,
                'search_results': self.search_results,
                'search': self.search,
            }

    def require_running(self, key, native_key):
        with self.lock:
            self._transition_locked(LeaseEvent.PASSTHROUGH, key=key)
            if not self.model.native_key or not self.loaded_model:
                raise Refused(503, 'No model is running. Start one through /model/start.')
            if self.model.native_key != native_key:
                raise Refused(503, 'Model restarted; repeat the request.')

    def shutdown(self, key):
        with self.lock:
            self._transition_locked(LeaseEvent.SHUTDOWN, key=key, commit=False)
            if not self.model.stopped():
                raise Refused(409, 'Stop the model before shutting the frontend down.')
            self._transition_locked(LeaseEvent.SHUTDOWN, key=key, shutting_down=True,
                                    loaded_model=None, idle_since=None)
            return {'shutdown': True}

    def stop_if_idle(self, minutes=IDLE_STOP_MINUTES):
        """Stop a model nobody has leased for `minutes`; never waits behind a holder."""
        if not minutes or not self.lock.acquire(blocking=False):
            return False
        try:
            state = self._sync_state_locked()
            if (state is not LeaseState.FREE_RUNNING or self.idle_since is None
                    or time.monotonic() - self.idle_since < minutes * 60):
                return False
            self._transition_locked(LeaseEvent.IDLE_TIMEOUT, loaded_model=None, idle_since=None)
            self.model.stop()
            log(f'model stopped after {minutes} idle minutes without a lease')
            return True
        finally:
            self.lock.release()

    def watch_idle(self, stop_event=None):
        while not (stop_event and stop_event.is_set()):
            if stop_event is not None:
                if stop_event.wait(IDLE_CHECK_SECONDS):
                    break
            else:
                time.sleep(IDLE_CHECK_SECONDS)
            try:
                self.stop_if_idle()
            except Exception as error:  # keep watching; the next lease or check retries the stop
                log(f'idle stop failed: {error}')


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, form, *args):
        log(f'{self.client_address[0]} {form % args}')

    def send_json(self, status, value):
        raw = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        if status >= 400:
            self.send_header('Connection', 'close')
            self.close_connection = True
        self.end_headers()
        self.wfile.write(raw)

    def key(self):
        value = self.headers.get('Authorization', '')
        return value[7:].strip() if value.lower().startswith('bearer ') else self.headers.get('x-api-key', '')

    def body(self):
        size = int(self.headers.get('Content-Length') or 0)
        if not 0 <= size <= MAX_BODY:
            raise Refused(413, 'Request body is too large.')
        return self.rfile.read(size)

    def handle_any(self):
        frontend = self.server.frontend
        path = self.path.split('?', 1)[0]
        try:
            if not frontend.allowed(self.client_address[0]):
                raise Refused(403, 'Client address is not on a local network.')
            if path.startswith('/strata/'):
                return self.passthrough(self.path[len('/strata'):])
            raw = self.body() if self.command == 'POST' else b''
            options = json.loads(raw or b'{}')
            routes = {
                ('GET', '/health'): frontend.health,
                ('POST', '/lease/acquire'): frontend.acquire,
                ('POST', '/lease/release'): lambda: frontend.release(self.key()),
                ('POST', '/model/start'): lambda: frontend.start(self.key(), options),
                # Project measurement and tuning only; not part of the caller interface.
                ('POST', '/maintenance/model/start'): lambda: frontend.start(self.key(), options, maintenance=True),
                ('POST', '/model/stop'): lambda: frontend.stop(self.key()),
                ('GET', '/model/status'): lambda: frontend.status(self.key()),
                ('POST', '/admin/shutdown'): lambda: self.shutdown(self.key()),
            }
            route = routes.get((self.command, path))
            if route is None:
                raise Refused(404, 'Unknown endpoint.')
            self.send_json(200, route())
        except Refused as error:
            self.send_json(error.status, {'error': {'message': str(error)}})
        except (ValueError, TypeError) as error:
            self.send_json(400, {'error': {'message': str(error)}})
        except Exception as error:
            self.send_json(503, {'error': {'message': str(error)}})

    do_GET = do_POST = handle_any

    def shutdown(self, key):
        result = self.server.frontend.shutdown(key)
        threading.Thread(target=self.server.shutdown, daemon=True).start()
        return result

    def passthrough(self, target):
        frontend = self.server.frontend
        key = self.key()
        session = frontend.begin_passthrough(key)
        native_key, loaded = session['native_key'], session['loaded_model']
        defaults = session['reasoning_defaults']
        raw = self.body() if self.command == 'POST' else None
        path = target.split('?', 1)[0]
        guarded = None  # a streamed answer that is retried inside when it ends at the output limit
        own_limit = False  # the frontend, not the caller, set that answer's max_output_tokens
        if raw and path in GENERATION:
            body = json.loads(raw)
            if body.get('model', loaded) != loaded:
                raise Refused(409, f'Requested model differs from the loaded model {loaded}.')
            body['model'] = loaded
            if path in ('/v1/chat/completions', '/v1/responses'):
                own_limit = path == '/v1/responses' and body.get('max_output_tokens') is None
                apply_reasoning_defaults(body, path, defaults)
            elif path == '/v1/messages':
                apply_messages_budget(body, defaults)
            if path != '/v1/messages/count_tokens':
                try:
                    if loop_reminder.apply(path, body, self.headers):
                        log(f'loop reminder appended to {path}')
                except Exception as error:  # a reminder is advice; never fail the request over it
                    log(f'loop reminder skipped: {type(error).__name__}')  # no request text in the log
            if path == '/v1/responses':
                try:
                    hosted = hosted_search.hosted_tool(body)
                except hosted_search.Refusal as error:
                    raise Refused(400, str(error)) from None
                if hosted:
                    return self.hosted(body, session, key)
                # Requests without the tool (e.g. Codex compaction) still replay earlier searches.
                body['input'] = hosted_search.native_input(body.get('input'), session['search_results'])
            raw = json.dumps(body, ensure_ascii=False).encode()
            if output_limit.wanted(path, body):
                guarded = body
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() in ('content-type', 'accept', 'anthropic-version', 'anthropic-beta')}
        headers['Authorization'] = 'Bearer ' + native_key

        def check_lease():
            frontend.require_running(key, native_key)

        check_lease()
        upstream = http.client.HTTPConnection('127.0.0.1', session['port'], timeout=UPSTREAM_TIMEOUT)
        sent = False
        try:
            upstream.request(self.command, target, raw, headers)
            reply = upstream.getresponse()
            check_lease()
            sent = True
            self.send_response(reply.status)
            for name in ('Content-Type', 'Cache-Control'):
                if reply.getheader(name):
                    self.send_header(name, reply.getheader(name))
            self.send_header('Connection', 'close')
            self.end_headers()
            self.close_connection = True
            if guarded is not None and reply.status == 200 and 'text/event-stream' in (
                    reply.getheader('Content-Type') or ''):
                output_limit.relay(guarded, reply, self.stream_out,
                                   lambda retry: self.open_native(target, retry, headers, session['port']),
                                   log, own_limit, check=check_lease)
                return
            while chunk := reply.read1(65536):
                check_lease()
                self.wfile.write(chunk)
                self.wfile.flush()
        except Refused:
            if not sent:
                raise
            self.close_connection = True  # lease revoked or model stopped mid-stream; closing lets Strata cancel
        except (OSError, http.client.HTTPException):
            if not sent:
                raise
            self.close_connection = True  # caller or model left mid-stream; closing lets Strata cancel
        finally:
            upstream.close()

    def stream_out(self, raw):
        self.wfile.write(raw)
        self.wfile.flush()

    def open_native(self, target, body, headers, port=None):
        """A further request to the engine within this caller's stream (output-limit retry)."""
        if port is None:
            port = self.server.frontend.model.port
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=UPSTREAM_TIMEOUT)
        try:
            connection.request('POST', target, json.dumps(body, ensure_ascii=False).encode(), headers)
            return connection, connection.getresponse()
        except BaseException:
            connection.close()
            raise

    def hosted(self, body, session, key):
        """Serve a Responses stream that uses hosted web_search; see hosted_search."""
        frontend = self.server.frontend
        native_key, port = session['native_key'], session['port']
        started = False

        def check_lease():
            frontend.require_running(key, native_key)

        def upstream(request):
            nonlocal started
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=UPSTREAM_TIMEOUT)
            try:
                connection.request('POST', '/v1/responses', json.dumps(request, ensure_ascii=False).encode(),
                                   {'Content-Type': 'application/json', 'Accept': 'text/event-stream',
                                    'Authorization': 'Bearer ' + native_key})
                reply = connection.getresponse()
                check_lease()
                if reply.status != 200:
                    detail = reply.read(65536).decode('utf-8', 'replace')
                    if not started:
                        raise Refused(reply.status, 'Native model refused the request: ' + detail)
                    raise RuntimeError(f'Native model returned HTTP {reply.status}: {detail}')
                if not started:
                    started = True
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream')
                    self.send_header('Cache-Control', 'no-cache')
                    self.send_header('Connection', 'close')
                    self.end_headers()
                    self.close_connection = True
                kind = None
                for line in reply:
                    line = line.decode('utf-8').rstrip('\r\n')
                    if line.startswith(':'):
                        yield None, None
                    elif line.startswith('event:'):
                        kind = line[6:].strip()
                    elif line.startswith('data:'):
                        data = json.loads(line[5:])
                        yield kind or data.get('type'), data
                        kind = None
            finally:
                connection.close()

        def write(raw):
            self.wfile.write(raw)
            self.wfile.flush()

        try:
            hosted_search.run(body, session['search_results'], session['search'], upstream, write, check_lease)
        except Refused:
            if started:
                self.close_connection = True
                return
            raise
        except OSError:
            if not started:
                raise
            self.close_connection = True  # caller left mid-stream
        except Exception as error:
            if not started:
                raise
            message = {'type': 'error', 'code': 'hosted_search_failed', 'message': str(error), 'sequence_number': 0}
            try:
                write(f'event: error\ndata: {json.dumps(message)}\n\n'.encode())
            except OSError:
                pass
            self.close_connection = True


def main():
    config = json.loads((ROOT / 'config/frontend.json').read_text(encoding='utf-8'))
    (ROOT / 'logs').mkdir(exist_ok=True)
    sys.stdout = sys.stderr = open(ROOT / 'logs/frontend.log', 'a', encoding='utf-8', buffering=1)  # pythonw has no console
    while True:
        address = interface_address(config['listen_interface'])
        try:
            if address is None:
                raise OSError(f'no IPv4 address on an interface named "{config["listen_interface"]}*"')
            server = ThreadingHTTPServer((address, config['port']), Handler)
            break
        except OSError as error:  # at logon the WSL adapter may not exist or have an address yet
            log(f'bind {address}:{config["port"]} failed: {error}; retrying')
            time.sleep(BIND_RETRY)
    server.daemon_threads = True
    server.frontend = Frontend(config['model_port'])
    server.frontend.model.stop()  # never inherit a model this process did not start
    threading.Thread(target=server.frontend.watch_idle, daemon=True).start()
    log(f'frontend ready on http://{address}:{config["port"]}')
    server.serve_forever()
    server.server_close()


if __name__ == '__main__':
    main()
