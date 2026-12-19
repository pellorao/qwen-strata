"""Frontend lease, defaults and passthrough without a model."""
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import fast_servers  # noqa: E401,F401
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import frontend
import model_process
from test_hosted_search import FakeSearch, MESSAGE, SEARCH, native_round
from test_loop_reminder import chat


class FakeModel:
    def __init__(self):
        self.port, self.native_key, self.reasoning_defaults = None, None, {}
        self.running, self.options, self.starts = False, None, 0

    def stopped(self):
        return not self.running

    def matches(self, options):
        return self.running and options == self.options

    def start(self, options):
        assert not self.running
        self.running, self.native_key, self.options = True, 'native-secret', options
        self.starts += 1
        self.reasoning_defaults = {'reasoning_effort': 'high', 'reasoning_budget_tokens': 8192, 'max_tokens': 24576}
        return self.status()

    def stop(self):
        self.running, self.native_key = False, None
        return {'status': 'stopped', 'clean_unload': True}

    def status(self):
        if not self.running:
            return {'status': 'stopped'}
        return {'status': 'running', 'model': 'qwen3.8-flash-next-iq3_xxs',
                'native_health': {'startup_instructions': {
                    'path': 'config/prompts/startup-instructions.txt', 'sha256': 'loaded', 'source_sha256': 'source',
                    'enabled': True, 'loop_prevention_enabled': False}}}


class Upstream(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.seen.append((self.path, self.headers['Authorization'], body))
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        if any(t.get('name') == 'web_search' for t in body.get('tools', [])):
            searched = any(i.get('type') == 'function_call_output' for i in body['input'])
            for kind, data in native_round('resp_' + str(len(self.server.seen)), [MESSAGE] if searched else [SEARCH]):
                self.wfile.write(b': keep-alive\n\n' if data is None else
                                 f'event: {kind}\ndata: {json.dumps(data)}\n\n'.encode())
        else:
            self.wfile.write(b'data: one\n\ndata: two\n\n')
        self.close_connection = True


def serve(handler):
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.front = frontend.Frontend.__new__(frontend.Frontend)
        self.front.model, self.front.lock = FakeModel(), threading.Lock()
        self.front.key_sha256 = self.front.loaded_model = self.front.idle_since = None

    def test_one_holder_and_release_revokes_but_keeps_model(self):
        key = self.front.acquire()['key']
        with self.assertRaises(frontend.Refused) as held:
            self.front.acquire()
        self.assertEqual(held.exception.status, 409)
        with self.assertRaises(frontend.Refused):
            self.front.start('wrong', {})
        self.front.start(key, {})
        self.assertEqual(self.front.release(key), {'lease': 'free', 'model': 'qwen3.8-flash-next-iq3_xxs'})
        self.assertFalse(self.front.model.stopped())
        with self.assertRaises(frontend.Refused):
            self.front.status(key)
        self.assertEqual(self.front.health()['lease'], 'free')
        self.assertEqual(self.front.health()['startup_instructions'], {
            'enabled': True, 'sha256': 'loaded', 'source_sha256': 'source', 'loop_prevention_enabled': False})

    def test_next_lease_reuses_same_options_and_restarts_for_different_ones(self):
        key = self.front.acquire()['key']
        self.assertFalse(self.front.start(key, {'model': 'IQ3_XXS'})['reused'])
        self.front.release(key)
        key = self.front.acquire()['key']
        self.assertTrue(self.front.start(key, {'model': 'IQ3_XXS'})['reused'])
        self.assertEqual(self.front.model.starts, 1)
        self.assertFalse(self.front.start(key, {'model': 'IQ3_XXS', 'engine_overrides': {'prefill': 4096}},
                                          maintenance=True)['reused'])
        self.assertEqual(self.front.model.starts, 2)

    def test_callers_choose_only_model_and_context_tier(self):
        key = self.front.acquire()['key']
        for options in ({'model': 'IQ3_XXS', 'engine_overrides': {'prefill': 4096}},
                        {'model': 'IQ3_XXS', 'request_defaults': {'temperature': 0.7}}, {'startup_instructions': False}):
            with self.assertRaisesRegex(ValueError, 'installation defaults'):
                self.front.start(key, options)
        self.assertEqual(self.front.model.starts, 0)

    def test_idle_model_is_stopped_only_without_a_lease_after_the_limit(self):
        key = self.front.acquire()['key']
        self.front.start(key, {})
        self.assertFalse(self.front.stop_if_idle(30))  # leased
        self.front.release(key)
        self.assertFalse(self.front.stop_if_idle(30))  # not idle long enough
        self.assertFalse(self.front.stop_if_idle(0))  # 0 keeps it
        self.front.idle_since -= 30 * 60
        self.assertTrue(self.front.stop_if_idle(30))
        self.assertTrue(self.front.model.stopped())
        self.assertIsNone(self.front.health()['model'])

    def test_acquire_does_not_wait_behind_a_starting_model(self):
        self.front.lock.acquire()  # a holder's model load in progress
        try:
            with self.assertRaises(frontend.Refused) as held:
                self.front.acquire()
            self.assertEqual(held.exception.status, 409)
        finally:
            self.front.lock.release()
        self.front.acquire()

    def test_acquire_stops_a_model_from_a_failed_start(self):
        self.front.model.running = True  # running but never recorded as loaded
        self.front.acquire()
        self.assertTrue(self.front.model.stopped())

    def test_allowlist_is_local_networks_only(self):
        import ipaddress
        self.front.networks = [ipaddress.ip_network('127.0.0.0/8'), ipaddress.ip_network('192.168.60.0/24')]
        self.front.networks_at = float('inf')
        self.assertTrue(self.front.allowed('192.168.60.7'))
        self.assertFalse(self.front.allowed('192.168.61.7'))


class DefaultTests(unittest.TestCase):
    installed = {'reasoning_effort': 'high', 'reasoning_budget_tokens': 8192, 'max_tokens': 24576}

    def test_installed_effort_uses_installed_budget_and_output(self):
        body = frontend.apply_reasoning_defaults({}, '/v1/responses', self.installed)
        self.assertEqual(body, {'reasoning': {'effort': 'high'}, 'reasoning_budget_tokens': 8192,
                                'max_output_tokens': 24576})
        body = frontend.apply_reasoning_defaults({}, '/v1/chat/completions', self.installed)
        self.assertEqual((body['max_tokens'], body['reasoning_budget_tokens']), (24576, 8192))

    def test_other_effort_uses_table_and_explicit_output_caps_budget(self):
        body = frontend.apply_reasoning_defaults({'reasoning_effort': 'low'}, '/v1/chat/completions', self.installed)
        self.assertEqual(body, {'reasoning_effort': 'low', 'max_tokens': 8192, 'reasoning_budget_tokens': 2048})
        body = frontend.apply_reasoning_defaults({'reasoning_effort': 'medium'}, '/v1/chat/completions', self.installed)
        self.assertEqual((body['max_tokens'], body['reasoning_budget_tokens']), (16384, 4096))
        body = frontend.apply_reasoning_defaults({'reasoning_effort': 'medium', 'max_tokens': 4000},
                                                 '/v1/chat/completions', self.installed)
        self.assertEqual((body['max_tokens'], body['reasoning_budget_tokens']), (4000, 2000))

    def test_none_and_unknown_efforts_are_refused(self):
        for effort in ('none', 'minimal'):
            with self.assertRaises(frontend.Refused) as caught:
                frontend.apply_reasoning_defaults({'reasoning_effort': effort}, '/v1/chat/completions', self.installed)
            self.assertEqual(caught.exception.status, 400)
        with self.assertRaises(frontend.Refused):
            frontend.apply_reasoning_defaults({'reasoning': {'effort': 'none'}}, '/v1/responses', self.installed)

    @staticmethod
    def codex_request(thread_source, effort='low', **body):
        turn = {'session_id': 's', 'thread_id': 't', 'request_kind': 'turn', 'thread_source': thread_source}
        return dict(body, reasoning={'effort': effort},
                    client_metadata={'x-codex-turn-metadata': json.dumps(turn)})

    def test_guardian_is_told_by_turn_metadata_and_gets_its_own_limits(self):
        guarded = dict(self.installed, guardian_reasoning_budget_tokens=512, guardian_max_tokens=1024)
        for effort in ('low', 'high'):
            body = frontend.apply_reasoning_defaults(self.codex_request('guardian_review', effort),
                                                     '/v1/responses', guarded)
            self.assertEqual((body['reasoning_budget_tokens'], body['max_output_tokens']), (512, 1024))
        # The main thread at the installed effort keeps the installed limits.
        body = frontend.apply_reasoning_defaults(self.codex_request('user', 'high'), '/v1/responses', guarded)
        self.assertEqual((body['reasoning_budget_tokens'], body['max_output_tokens']), (8192, 24576))
        # Prompt text alone never makes a request a guardian one.
        body = frontend.apply_reasoning_defaults(
            {'reasoning': {'effort': 'low'}, 'instructions': 'You are judging one planned coding-agent action.'},
            '/v1/responses', guarded)
        self.assertEqual((body['reasoning_budget_tokens'], body['max_output_tokens']), (2048, 8192))
        # A guardian request's own limits win.
        body = frontend.apply_reasoning_defaults(self.codex_request('guardian_review', max_output_tokens=1000),
                                                 '/v1/responses', guarded)
        self.assertEqual((body['reasoning_budget_tokens'], body['max_output_tokens']), (500, 1000))
        # Without guardian defaults in the installation it is an ordinary low request; bad metadata is ignored.
        body = frontend.apply_reasoning_defaults(self.codex_request('guardian_review'), '/v1/responses', self.installed)
        self.assertEqual(body['reasoning_budget_tokens'], 2048)
        broken = dict(self.codex_request('guardian_review'), client_metadata={'x-codex-turn-metadata': '{'})
        self.assertEqual(frontend.apply_reasoning_defaults(broken, '/v1/responses', guarded)['reasoning_budget_tokens'],
                         2048)

    def test_explicit_budget_is_kept(self):
        body = frontend.apply_reasoning_defaults({'reasoning_budget_tokens': 1}, '/v1/chat/completions', self.installed)
        self.assertEqual(body['reasoning_budget_tokens'], 1)

    def test_null_output_limit_is_replaced_with_default(self):
        chat = frontend.apply_reasoning_defaults({'max_tokens': None}, '/v1/chat/completions', self.installed)
        self.assertEqual(chat['max_tokens'], 24576)
        self.assertEqual(chat['reasoning_budget_tokens'], 8192)
        resp = frontend.apply_reasoning_defaults({'max_output_tokens': None}, '/v1/responses', self.installed)
        self.assertEqual(resp['max_output_tokens'], 24576)
        self.assertEqual(resp['reasoning_budget_tokens'], 8192)

    def test_claude_code_messages_get_the_effort_budget(self):
        # As Claude Code 2.1.296 sends them (captured from a local stand-in server).
        sent = {'max_tokens': 57344, 'thinking': {'type': 'adaptive', 'display': 'omitted'},
                'output_config': {'effort': 'high'}}
        body = frontend.apply_messages_budget(dict(sent), self.installed)
        self.assertEqual(body, dict(sent, reasoning_budget_tokens=8192))
        body = frontend.apply_messages_budget({'max_tokens': 32000, 'output_config': {'effort': 'medium'}},
                                              self.installed)
        self.assertEqual(body['reasoning_budget_tokens'], 4096)
        body = frontend.apply_messages_budget({'max_tokens': 6000, 'output_config': {'effort': 'max'}}, self.installed)
        self.assertEqual(body['reasoning_budget_tokens'], 3000)

    def test_messages_keep_a_smaller_budget_and_leave_disabled_thinking_alone(self):
        body = frontend.apply_messages_budget(
            {'max_tokens': 57344, 'thinking': {'type': 'enabled', 'budget_tokens': 4096}}, self.installed)
        self.assertEqual(body['reasoning_budget_tokens'], 4096)
        body = frontend.apply_messages_budget(
            {'max_tokens': 57344, 'thinking': {'type': 'enabled', 'budget_tokens': 100000}}, self.installed)
        self.assertEqual(body['reasoning_budget_tokens'], 8192)
        off = {'max_tokens': 512, 'thinking': {'type': 'disabled'}}
        self.assertEqual(frontend.apply_messages_budget(dict(off), self.installed), off)
        own = {'max_tokens': 57344, 'reasoning_budget_tokens': 0}
        self.assertEqual(frontend.apply_messages_budget(dict(own), self.installed), own)


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        (root / 'config').mkdir()
        (root / 'config/deployment.json').write_text(json.dumps({'models': ['IQ3_XXS']}))
        (root / 'config/iq3_xxs-prebuilt.json').write_text(json.dumps({
            'args': ['--max-context', '156584', '--expert-profile', 'x'],
            'request_defaults': {'reasoning_effort': 'high', 'reasoning_budget_tokens': 8192,
                                 'max_tokens': 24576, 'top_k': 20, 'presence_penalty': 0.0},
            'engine_environment': {'STRATA_PREFILL_CPU_SHARE': 'auto'},
            'context_tiers': [{'context_window': 156584, 'auto_compact_token_limit': 100000},
                              {'context_window': 65536, 'auto_compact_token_limit': 40000}]}))
        self.patch = patch.object(model_process, 'ROOT', root)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_overrides_sampling_and_environment(self):
        model, config, env, reasoning = model_process.configuration(
            {'engine_overrides': {'vram-reserve-mib': 500, 'no-capture': True}}, 8100)
        self.assertEqual(model, 'IQ3_XXS')  # the installation's only served model
        self.assertEqual(config['args'][-3:], ['--vram-reserve-mib', '500', '--no-capture'])
        # an explicit 0 penalty reaches Strata's sampling block, so the model card's 1.5 never fills it
        self.assertEqual(config['sampling'], {'top_k': 20, 'presence_penalty': 0.0})
        self.assertEqual((config['port'], config['host']), (8100, '127.0.0.1'))
        self.assertEqual(env['STRATA_PREFILL_CPU_SHARE'], 'auto')
        self.assertEqual(reasoning['reasoning_budget_tokens'], 8192)

    def test_only_the_served_model_starts(self):
        """Installed but unserved quantizations are refused (400) for normal and maintenance starts alike."""
        self.assertEqual(model_process.configuration({'model': 'IQ3_XXS'}, 8100)[0], 'IQ3_XXS')
        (model_process.ROOT / 'config/q2_0-prebuilt.json').write_text(json.dumps({'args': []}))
        for model in ('Q2_0', 'IQ2_XS'):
            with self.assertRaisesRegex(ValueError, 'serves only IQ3_XXS'):
                model_process.configuration({'model': model}, 8100)
        (model_process.ROOT / 'config/deployment.json').unlink()
        with self.assertRaises(OSError):
            model_process.configuration({}, 8100)

    def test_qwen4_slug_suffix_resolves_to_the_served_model(self):
        (model_process.ROOT / 'config/deployment.json').write_text(json.dumps({'models': ['QWEN4_UD_IQ4_XS']}))
        (model_process.ROOT / 'config/qwen4_ud_iq4_xs-prebuilt.json').write_text(json.dumps({
            'args': ['--ctx-size', '206584'],
            'context_tiers': [{'context_window': 206584, 'auto_compact_token_limit': 150000}]}))
        self.assertEqual(model_process.configuration({'model': 'UD-IQ4_XS'}, 8100)[0], 'QWEN4_UD_IQ4_XS')
        self.assertEqual(model_process.configuration({'model': 'QWEN4_UD_IQ4_XS'}, 8100)[0], 'QWEN4_UD_IQ4_XS')
        for other in ('IQ3_XXS', 'UD-Q4_K_XL'):
            with self.assertRaisesRegex(ValueError, 'serves only QWEN4_UD_IQ4_XS'):
                model_process.configuration({'model': other}, 8100)

    def test_fit_max_tokens_defaults_on_and_explicit_false_is_kept(self):
        self.assertIs(model_process.configuration({}, 8100)[1]['fit_max_tokens'], True)
        self.assertIs(model_process.configuration({'fit_max_tokens': False}, 8100)[1]['fit_max_tokens'], False)
        with self.assertRaises(ValueError):
            model_process.configuration({'fit_max_tokens': 1}, 8100)

    def test_context_window_selects_only_a_published_tier(self):
        _, config, _, _ = model_process.configuration({'context_window': 65536}, 8100)
        self.assertEqual(config['args'][:2], ['--max-context', '65536'])
        self.assertNotIn('context_tiers', config)
        for window in (100000, '65536', True):
            with self.assertRaisesRegex(ValueError, 'published context tiers'):
                model_process.configuration({'context_window': window}, 8100)

    def test_adapt_lag_environment(self):
        _, _, env, _ = model_process.configuration({'engine_environment': {'STRATA_ADAPT_LAG': 2}}, 8100)
        self.assertEqual(env['STRATA_ADAPT_LAG'], '2')

    def test_route_prior_environment(self):
        _, _, env, _ = model_process.configuration({'engine_environment': {'STRATA_ROUTE_PRIOR': 1.5}}, 8100)
        self.assertEqual(env['STRATA_ROUTE_PRIOR'], '1.5')

    def test_route_tail_skip_environment(self):
        _, _, env, _ = model_process.configuration({'engine_environment': {'STRATA_ROUTE_TAIL_SKIP': 0}}, 8100)
        self.assertEqual(env['STRATA_ROUTE_TAIL_SKIP'], '0')

    def test_sm86_perf_switch_environment(self):
        options = {'engine_environment': {'STRATA_ADAPT_LAG': 2, 'STRATA_SM86_PERF': 0}}
        _, _, env, _ = model_process.configuration(options, 8100)
        self.assertEqual((env['STRATA_ADAPT_LAG'], env['STRATA_SM86_PERF']), ('2', '0'))

    def test_null_override_drops_template_flag(self):
        args = model_process.configuration({'engine_overrides': {'prefill': None}}, 8100)[1]['args']
        self.assertNotIn('--prefill', args)
        self.assertEqual(len(args) % 2, 0)

    def test_another_effort_drops_installed_budget(self):
        reasoning = model_process.configuration({'request_defaults': {'reasoning_effort': 'medium'}}, 8100)[3]
        self.assertEqual(reasoning, {'reasoning_effort': 'medium'})

    def test_guardian_defaults_outlive_another_default_effort(self):
        reasoning = model_process.configuration({'request_defaults': {
            'reasoning_effort': 'medium', 'guardian_reasoning_budget_tokens': 512, 'guardian_max_tokens': 1024}}, 8100)[3]
        self.assertEqual(reasoning, {'reasoning_effort': 'medium', 'guardian_reasoning_budget_tokens': 512,
                                     'guardian_max_tokens': 1024})

    def test_rejects_unknown_or_injected_values(self):
        for options in ({'engine_overrides': {'api-key': 'x'}}, {'engine_overrides': {'prefill': '1 --x'}},
                        {'engine_environment': {'PATH': 'x'}}, {'request_defaults': {'seed': 1}},
                        {'model': 'Q8'}, {'profile_file': '/elsewhere/p.json'}, {'unknown': 1}):
            with self.assertRaises(ValueError, msg=options):
                model_process.configuration(options, 8100)


class InterfaceAddressTests(unittest.TestCase):
    def test_address_is_read_by_adapter_name_prefix_each_time(self):
        import socket
        from types import SimpleNamespace as NS
        def adapters(wsl):
            return {'Ethernet 4': [NS(family=socket.AF_INET, address='10.0.0.2')],
                    'vEthernet (WSL (Hyper-V firewall))': [NS(family=socket.AF_INET6, address='fe80::1'),
                                                           NS(family=socket.AF_INET, address=wsl)]}
        def lookup(table):
            with patch.dict(sys.modules, {'psutil': NS(net_if_addrs=lambda: table)}):
                return frontend.interface_address('vEthernet (WSL')
        self.assertEqual(lookup(adapters('172.29.112.1')), '172.29.112.1')
        self.assertEqual(lookup(adapters('172.30.0.1')), '172.30.0.1')  # Windows assigned a new subnet
        self.assertIsNone(lookup({'Ethernet 4': []}))


class StopTests(unittest.TestCase):
    def test_process_exiting_while_tree_is_walked_still_stops(self):
        class NoSuchProcess(Exception):
            pass

        class Process:
            def __init__(self, gone=False):
                self.gone, self.killed = gone, False

            def children(self, recursive):
                if self.gone:
                    raise NoSuchProcess()
                return [Process(gone=True)]

            def kill(self):
                if self.gone:
                    raise NoSuchProcess()
                self.killed = True
        server = Process(gone=True)
        fake = type(sys)('psutil')
        fake.NoSuchProcess, fake.wait_procs = NoSuchProcess, lambda procs, timeout: None
        model = model_process.ModelProcess.__new__(model_process.ModelProcess)
        model.port = 1
        with patch.dict(sys.modules, psutil=fake), \
                patch.object(model, '_processes', side_effect=[[server], []]), \
                patch.object(model, '_request', side_effect=OSError):
            self.assertEqual(model.stop(), {'status': 'stopped', 'clean_unload': False})


class PassthroughTests(unittest.TestCase):
    def setUp(self):
        self.upstream = serve(Upstream)
        self.upstream.seen = []
        self.server = serve(frontend.Handler)
        front = frontend.Frontend.__new__(frontend.Frontend)
        front.model, front.lock = FakeModel(), threading.Lock()
        front.model.port = self.upstream.server_port
        front.key_sha256 = front.loaded_model = None
        front.allowed = lambda client: True
        front.search_results = frontend.hosted_search.Results()
        front.new_search_session()
        self.server.frontend = front

    def tearDown(self):
        for server in (self.server, self.upstream):
            server.shutdown()
            server.server_close()

    def post(self, path, body, key=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        connection.request('POST', path, json.dumps(body), {'Content-Type': 'application/json',
                           **({'Authorization': 'Bearer ' + key} if key else {}), **(headers or {})})
        reply = connection.getresponse()
        return reply.status, reply.read()

    def test_requires_lease_and_model_then_streams_with_native_key(self):
        self.assertEqual(self.post('/strata/v1/chat/completions', {})[0], 403)
        key = json.loads(self.post('/lease/acquire', {})[1])['key']
        self.assertEqual(self.post('/strata/v1/chat/completions', {}, key)[0], 503)
        self.post('/model/start', {}, key)
        self.assertEqual(self.post('/strata/v1/responses', {'model': 'other'}, key)[0], 409)
        status, raw = self.post('/strata/v1/responses', {'input': 'hi'}, key)
        self.assertEqual((status, raw), (200, b'data: one\n\ndata: two\n\n'))
        path, authorization, body = self.upstream.seen[-1]
        self.assertEqual((path, authorization), ('/v1/responses', 'Bearer native-secret'))
        self.assertEqual(body['model'], 'qwen3.8-flash-next-iq3_xxs')
        self.assertEqual(body['reasoning_budget_tokens'], 8192)
        self.post('/strata/v1/messages', {'max_tokens': 5}, key)
        self.assertEqual(self.upstream.seen[-1][2]['reasoning_budget_tokens'], 2)  # at most half of max_tokens
        self.post('/strata/v1/messages/count_tokens', {'max_tokens': 5}, key)
        self.assertNotIn('reasoning_budget_tokens', self.upstream.seen[-1][2])

    def test_hosted_web_search_runs_between_native_rounds(self):
        key = json.loads(self.post('/lease/acquire', {})[1])['key']
        self.post('/model/start', {}, key)
        self.server.frontend.search = FakeSearch()
        tools = [{'type': 'web_search', 'external_web_access': True}]
        self.assertEqual(self.post('/strata/v1/responses', {'input': 'q', 'tools': tools}, key)[0], 400)
        status, raw = self.post('/strata/v1/responses', {'input': 'q', 'stream': True, 'tools': tools}, key)
        self.assertEqual(status, 200)
        events = [json.loads(line[5:]) for line in raw.decode().splitlines() if line.startswith('data:')]
        output = events[-1]['response']['output']
        self.assertEqual([i['type'] for i in output], ['web_search_call', 'message'])
        self.assertEqual(len(self.upstream.seen), 2)
        self.assertEqual(self.upstream.seen[0][1], 'Bearer native-secret')
        self.assertIn(output[0]['id'], self.server.frontend.search_results)
        # A request without the tool (Codex compaction) still replays the search as the model saw it.
        self.post('/strata/v1/responses', {'input': [output[0]], 'stream': True}, key)
        replayed = self.upstream.seen[-1][2]['input']
        self.assertEqual([i['type'] for i in replayed], ['function_call', 'function_call_output'])
        self.assertEqual(replayed[1]['output'], self.server.frontend.search_results.get(output[0]['id']))
        self.post('/lease/release', {}, key)
        self.assertIn(output[0]['id'], self.server.frontend.search_results)  # a resumed conversation takes a new lease

    def test_loop_reminder_goes_only_to_the_model(self):
        key = json.loads(self.post('/lease/acquire', {})[1])['key']
        self.post('/model/start', {}, key)
        body = chat(['node check.js', 'node check.js'])
        self.post('/strata/v1/chat/completions', body, key, {'X-Loop-Reminder': 'on'})
        forwarded = self.upstream.seen[-1][2]['messages']
        self.assertEqual(forwarded[:-1], body['messages'])
        self.assertTrue(forwarded[-1]['content'].startswith('[Loop check:'))
        self.post('/strata/v1/chat/completions', body, key)  # deprecated: off by default
        self.assertEqual(self.upstream.seen[-1][2]['messages'], body['messages'])


def new_test_frontend(model=None):
    front = frontend.Frontend.__new__(frontend.Frontend)
    front.model, front.lock = model or FakeModel(), threading.Lock()
    front.key_sha256 = front.loaded_model = front.idle_since = None
    front._shutting_down = False
    front._state = frontend.LeaseState.FREE_STOPPED
    front._startup_instructions = None
    front._snapshot = (frontend.LeaseState.FREE_STOPPED, None, None)
    front.allowed = lambda client: True
    front.search_results = frontend.hosted_search.Results()
    front.new_search_session()
    return front


class StateMachineTests(unittest.TestCase):
    def _make_state(self, state):
        front = new_test_frontend()
        key = None
        if state is not frontend.LeaseState.FREE_STOPPED:
            key = front.acquire()['key']
        if state in (frontend.LeaseState.HELD_RUNNING, frontend.LeaseState.FREE_RUNNING):
            front.start(key, {})
        if state is frontend.LeaseState.FREE_RUNNING:
            front.release(key)
            key = None
        if state is frontend.LeaseState.SHUTTING_DOWN:
            front.shutdown(key)
            key = None
        with front.lock:
            self.assertEqual(front._sync_state_locked(), state)
        return front, key

    def test_exhaustive_state_event_table(self):
        for state in frontend.LeaseState:
            for event in frontend.LeaseEvent:
                with self.subTest(state=state.value, event=event.value):
                    front, key = self._make_state(state)
                    expected = frontend.TRANSITIONS.get((state, event))
                    with front.lock:
                        if expected is None:
                            with self.assertRaises(frontend.Refused):
                                front._transition_locked(event, key=key)
                            self.assertEqual(front._state, state)
                        else:
                            kwargs = {'key': key}
                            if event is frontend.LeaseEvent.ACQUIRE:
                                kwargs = {'key_sha256': 'a' * 64, 'idle_since': None}
                            elif event is frontend.LeaseEvent.RELEASE:
                                kwargs['key_sha256'] = None
                                kwargs['idle_since'] = 1.0 if state is frontend.LeaseState.HELD_RUNNING else None
                            elif event is frontend.LeaseEvent.START:
                                kwargs['loaded_model'] = 'm'
                            elif event is frontend.LeaseEvent.STOP:
                                kwargs['loaded_model'] = None
                            elif event is frontend.LeaseEvent.IDLE_TIMEOUT:
                                kwargs = {'loaded_model': None, 'idle_since': None}
                            elif event is frontend.LeaseEvent.SHUTDOWN:
                                kwargs['shutting_down'] = True
                            self.assertEqual(front._transition_locked(event, **kwargs), expected)
                            self.assertEqual(front._sync_state_locked(), expected)

    def test_wrong_key_is_refused_in_held_states_for_all_key_events(self):
        for state in (frontend.LeaseState.HELD_STOPPED, frontend.LeaseState.HELD_RUNNING):
            front, _ = self._make_state(state)
            for method in (lambda f: f.release('wrong'), lambda f: f.start('wrong', {}),
                           lambda f: f.stop('wrong'), lambda f: f.status('wrong'),
                           lambda f: f.require('wrong'), lambda f: f.begin_passthrough('wrong'),
                           lambda f: f.shutdown('wrong')):
                with self.assertRaises(frontend.Refused) as caught:
                    method(front)
                self.assertEqual(caught.exception.status, 403)

    def test_health_returns_nonblocking_snapshot_during_model_load(self):
        entered, release_load = threading.Event(), threading.Event()

        class SlowStartModel(FakeModel):
            def start(self, options):
                entered.set()
                release_load.wait(timeout=2)
                return super().start(options)

        front = new_test_frontend(SlowStartModel())
        key = front.acquire()['key']
        errors = []

        def loader():
            try:
                front.start(key, {})
            except Exception as exc:
                errors.append(exc)

        thread = threading.Thread(target=loader)
        thread.start()
        self.assertTrue(entered.wait(timeout=2))
        snap = front.health()
        self.assertEqual(snap, {'service': 'qwen-strata-frontend', 'lease': 'held',
                                'model': None, 'startup_instructions': None})
        release_load.set()
        thread.join(timeout=2)
        self.assertEqual(errors, [])
        self.assertEqual(front.health()['model'], 'qwen3.8-flash-next-iq3_xxs')


class ConcurrencyTests(unittest.TestCase):
    def test_concurrent_acquire_grants_exactly_one_lease(self):
        for start_running in (False, True):
            with self.subTest(start_running=start_running):
                front = new_test_frontend()
                if start_running:
                    k0 = front.acquire()['key']
                    front.start(k0, {})
                    front.release(k0)
                workers = 12
                barrier = threading.Barrier(workers)
                keys, conflicts, unexpected = [], [], []
                lock = threading.Lock()

                def attempt():
                    barrier.wait()
                    try:
                        res = front.acquire()
                        with lock:
                            keys.append(res['key'])
                    except frontend.Refused as err:
                        with lock:
                            conflicts.append(err.status)
                    except Exception as exc:
                        with lock:
                            unexpected.append(exc)

                threads = [threading.Thread(target=attempt) for _ in range(workers)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=2)
                self.assertEqual(unexpected, [])
                self.assertEqual(len(keys), 1)
                self.assertEqual(conflicts, [409] * (workers - 1))

    def test_status_waits_for_lock_and_never_races_stop(self):
        stop_entered, allow_stop_finish = threading.Event(), threading.Event()
        concurrent_calls = []

        class SerializedModel(FakeModel):
            def __init__(self):
                super().__init__()
                self.in_stop = False

            def stop(self):
                self.in_stop = True
                stop_entered.set()
                allow_stop_finish.wait(timeout=2)
                try:
                    return super().stop()
                finally:
                    self.in_stop = False

            def status(self):
                if self.in_stop:
                    concurrent_calls.append('status_during_stop')
                return super().status()

        front = new_test_frontend(SerializedModel())
        key = front.acquire()['key']
        front.start(key, {})
        results = []

        stopper = threading.Thread(target=lambda: results.append(('stop', front.stop(key))))
        stopper.start()
        self.assertTrue(stop_entered.wait(timeout=2))

        querier = threading.Thread(target=lambda: results.append(('status', front.status(key))))
        querier.start()
        # Give querier a brief moment to hit the lock before releasing stop.
        allow_stop_finish.set()
        stopper.join(timeout=2)
        querier.join(timeout=2)
        self.assertEqual(concurrent_calls, [])
        self.assertEqual(dict(results)['status']['status'], 'stopped')

    def test_shutdown_races_with_start_release_and_double_shutdown(self):
        for mode in ('start', 'release', 'double_shutdown'):
            with self.subTest(mode=mode):
                for _ in range(15):
                    front = new_test_frontend()
                    key = front.acquire()['key']
                    barrier = threading.Barrier(2)
                    outcomes = {}
                    lock = threading.Lock()

                    def run_op(name, fn):
                        barrier.wait()
                        try:
                            val = fn()
                            with lock:
                                outcomes[name] = ('ok', val)
                        except frontend.Refused as err:
                            with lock:
                                outcomes[name] = ('refused', err.status)

                    other = {
                        'start': lambda: front.start(key, {}),
                        'release': lambda: front.release(key),
                        'double_shutdown': lambda: front.shutdown(key),
                    }[mode]
                    t1 = threading.Thread(target=run_op, args=('shutdown', lambda: front.shutdown(key)))
                    t2 = threading.Thread(target=run_op, args=(mode, other))
                    t1.start()
                    t2.start()
                    t1.join(timeout=2)
                    t2.join(timeout=2)

                    if mode == 'start':
                        # Never both succeed: shutdown must not succeed while model starts/runs.
                        self.assertFalse(outcomes['shutdown'][0] == 'ok' and outcomes['start'][0] == 'ok')
                        if outcomes['shutdown'][0] == 'ok':
                            self.assertTrue(front.model.stopped())
                            self.assertEqual(outcomes['start'], ('refused', 503))
                        else:
                            self.assertEqual(outcomes['shutdown'], ('refused', 409))
                    elif mode == 'release':
                        self.assertFalse(outcomes['shutdown'][0] == 'ok' and outcomes['release'][0] == 'ok')
                        if outcomes['shutdown'][0] == 'ok':
                            self.assertEqual(outcomes['release'], ('refused', 503))
                        else:
                            self.assertEqual(outcomes['shutdown'], ('refused', 403))
                    else:
                        statuses = sorted([outcomes['shutdown'], outcomes['double_shutdown']], key=lambda x: x[0])
                        self.assertEqual(statuses[0], ('ok', {'shutdown': True}))
                        self.assertEqual(statuses[1], ('refused', 503))

    def test_watch_idle_and_acquire_interleaving(self):
        front = new_test_frontend()
        stop_event = threading.Event()
        calls = 0

        def flaky_stop_if_idle():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError('transient stop error')
            return frontend.Frontend.stop_if_idle(front, minutes=30)

        with patch.object(frontend, 'IDLE_CHECK_SECONDS', 0.001):
            watcher = threading.Thread(target=front.watch_idle, args=(stop_event,), daemon=True)
            with patch.object(front, 'stop_if_idle', side_effect=flaky_stop_if_idle):
                watcher.start()
                key = front.acquire()['key']
                front.start(key, {})
                front.release(key)
                with front.lock:
                    front.idle_since -= 30 * 60
                deadline = __import__('time').monotonic() + 2
                while not front.model.stopped() and __import__('time').monotonic() < deadline:
                    __import__('time').sleep(0.002)
                stop_event.set()
                watcher.join(timeout=2)
        self.assertFalse(watcher.is_alive())
        self.assertTrue(front.model.stopped())

        # Concurrent stop_if_idle vs acquire never double-stops a newly leased model.
        stop_entered, allow_stop = threading.Event(), threading.Event()

        class BlockingStopModel(FakeModel):
            def stop(self):
                stop_entered.set()
                allow_stop.wait(timeout=2)
                return super().stop()

        front2 = new_test_frontend(BlockingStopModel())
        k = front2.acquire()['key']
        front2.start(k, {})
        front2.release(k)
        with front2.lock:
            front2.idle_since -= 30 * 60
        idle_result = []
        t = threading.Thread(target=lambda: idle_result.append(front2.stop_if_idle(30)))
        t.start()
        self.assertTrue(stop_entered.wait(timeout=2))
        with self.assertRaises(frontend.Refused) as held:
            front2.acquire()
        self.assertEqual(held.exception.status, 409)
        allow_stop.set()
        t.join(timeout=2)
        self.assertEqual(idle_result, [True])
        self.assertTrue(front2.model.stopped())

    def test_passthrough_sse_stops_when_lease_revoked_mid_stream(self):
        for target, payload in (
            ('/strata/v1/chat/completions', {'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}),
            ('/strata/v1/responses', {'stream': True, 'input': 'hi'}),
        ):
            with self.subTest(target=target):
                chunk1_sent = threading.Event()
                allow_chunk2 = threading.Event()
                upstream_broken = threading.Event()

                class StreamingUpstream(BaseHTTPRequestHandler):
                    protocol_version = 'HTTP/1.1'

                    def log_message(self, *args):
                        pass

                    def do_POST(self):
                        self.rfile.read(int(self.headers['Content-Length']))
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/event-stream')
                        self.end_headers()
                        if target.endswith('/responses'):
                            first = (b'event: response.created\n'
                                     b'data: {"type":"response.created","response":{"id":"r1"}}\n\n')
                            second = (b'event: response.output_text.delta\n'
                                      b'data: {"type":"response.output_text.delta","delta":"secret"}\n\n')
                        else:
                            first = b'data: {"chunk": 1}\n\n'
                            second = b'data: {"chunk": 2}\n\n'
                        self.wfile.write(first)
                        self.wfile.flush()
                        chunk1_sent.set()
                        allow_chunk2.wait(timeout=2)
                        try:
                            self.wfile.write(second)
                            self.wfile.flush()
                        except OSError:
                            upstream_broken.set()
                        self.close_connection = True

                upstream = serve(StreamingUpstream)
                server = serve(frontend.Handler)
                front = new_test_frontend()
                front.model.port = upstream.server_port
                server.frontend = front
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                try:
                    key = front.acquire()['key']
                    front.start(key, {})
                    conn.request('POST', target, json.dumps(payload),
                                 {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
                    reply = conn.getresponse()
                    self.assertEqual(reply.status, 200)
                    self.assertTrue(chunk1_sent.wait(timeout=2))
                    first_bytes = reply.read1(4096)
                    self.assertTrue(first_bytes)
                    front.release(key)
                    allow_chunk2.set()
                    rest = reply.read()
                    self.assertNotIn(b'chunk": 2', rest)
                    self.assertNotIn(b'secret', rest)
                finally:
                    conn.close()
                    server.shutdown()
                    server.server_close()
                    upstream.shutdown()
                    upstream.server_close()

    def test_passthrough_revoked_during_prefill_returns_403(self):
        prefill_started, release_done = threading.Event(), threading.Event()

        class SlowPrefillUpstream(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                prefill_started.set()
                release_done.wait(timeout=2)
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                try:
                    self.wfile.write(b'data: late\n\n')
                except OSError:
                    pass
                self.close_connection = True

        upstream = serve(SlowPrefillUpstream)
        server = serve(frontend.Handler)
        front = new_test_frontend()
        front.model.port = upstream.server_port
        server.frontend = front
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        try:
            key = front.acquire()['key']
            front.start(key, {})
            conn.request('POST', '/strata/v1/chat/completions',
                         json.dumps({'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}),
                         {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
            self.assertTrue(prefill_started.wait(timeout=2))
            front.release(key)
            release_done.set()
            reply = conn.getresponse()
            self.assertEqual(reply.status, 403)
            reply.read()
        finally:
            conn.close()
            server.shutdown()
            server.server_close()
            upstream.shutdown()
            upstream.server_close()

    def test_passthrough_sse_closes_cleanly_on_upstream_incomplete_read(self):
        class TruncatedChunkedUpstream(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Transfer-Encoding', 'chunked')
                self.end_headers()
                chunk = b'data: partial\n\n'
                self.wfile.write(f'{len(chunk):x}\r\n'.encode() + chunk + b'\r\n')
                self.wfile.flush()
                self.close_connection = True

        upstream = serve(TruncatedChunkedUpstream)
        server = serve(frontend.Handler)
        front = new_test_frontend()
        front.model.port = upstream.server_port
        server.frontend = front
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        try:
            key = front.acquire()['key']
            front.start(key, {})
            conn.request('POST', '/strata/v1/chat/completions',
                         json.dumps({'stream': True, 'messages': [{'role': 'user', 'content': 'hi'}]}),
                         {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
            reply = conn.getresponse()
            self.assertEqual(reply.status, 200)
            self.assertIn(b'data: partial', reply.read())
        finally:
            conn.close()
            server.shutdown()
            server.server_close()
            upstream.shutdown()
            upstream.server_close()

    def test_passthrough_and_stop_concurrent_race_never_errors_with_500(self):
        upstream = serve(Upstream)
        upstream.seen = []
        server = serve(frontend.Handler)
        front = new_test_frontend()
        front.model.port = upstream.server_port
        server.frontend = front
        try:
            for _ in range(10):
                key = front.acquire()['key']
                front.start(key, {})
                barrier = threading.Barrier(4)
                statuses, unexpected = [], []
                lock = threading.Lock()

                def hit_passthrough():
                    c = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                    try:
                        barrier.wait()
                        c.request('POST', '/strata/v1/responses', json.dumps({'input': 'hi'}),
                                  {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
                        r = c.getresponse()
                        r.read()
                        with lock:
                            statuses.append(('pass', r.status))
                    except Exception as exc:
                        with lock:
                            unexpected.append(exc)
                    finally:
                        c.close()

                def hit_stop():
                    c = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                    try:
                        barrier.wait()
                        c.request('POST', '/model/stop', '{}',
                                  {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
                        r = c.getresponse()
                        r.read()
                        with lock:
                            statuses.append(('stop', r.status))
                    except Exception as exc:
                        with lock:
                            unexpected.append(exc)
                    finally:
                        c.close()

                def hit_status():
                    c = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                    try:
                        barrier.wait()
                        c.request('GET', '/model/status', None, {'Authorization': 'Bearer ' + key})
                        r = c.getresponse()
                        r.read()
                        with lock:
                            statuses.append(('status', r.status))
                    except Exception as exc:
                        with lock:
                            unexpected.append(exc)
                    finally:
                        c.close()

                threads = [
                    threading.Thread(target=hit_passthrough),
                    threading.Thread(target=hit_passthrough),
                    threading.Thread(target=hit_stop),
                    threading.Thread(target=hit_status),
                ]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=5)
                self.assertEqual(unexpected, [])
                for kind, code in statuses:
                    if kind == 'pass':
                        self.assertIn(code, (200, 503))
                    else:
                        self.assertEqual(code, 200)
                front.release(key)
        finally:
            server.shutdown()
            server.server_close()
            upstream.shutdown()
            upstream.server_close()

    def test_http_shutdown_refuses_while_running_and_transitions_cleanly(self):
        server = serve(frontend.Handler)
        front = new_test_frontend()
        server.frontend = front
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        try:
            key = front.acquire()['key']
            front.start(key, {})
            conn.request('POST', '/admin/shutdown', '{}',
                         {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
            reply = conn.getresponse()
            reply.read()
            self.assertEqual(reply.status, 409)
            conn.close()

            front.stop(key)
            conn.request('POST', '/admin/shutdown', '{}',
                         {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
            reply = conn.getresponse()
            body = json.loads(reply.read())
            self.assertEqual(reply.status, 200)
            self.assertEqual(body, {'shutdown': True})
            with self.assertRaises(frontend.Refused) as caught:
                front.acquire()
            self.assertEqual(caught.exception.status, 503)
        finally:
            conn.close()
            server.shutdown()
            server.server_close()

    def test_health_never_calls_slow_model_status_or_blocks_acquire_and_stream(self):
        class SlowStatusModel(FakeModel):
            def __init__(self):
                super().__init__()
                self.status_calls = 0
                self.block_status = False
                self.unblock = threading.Event()

            def status(self):
                if self.block_status:
                    self.status_calls += 1
                    self.unblock.wait(timeout=2)
                return super().status()

        model = SlowStatusModel()
        front = new_test_frontend(model)
        key = front.acquire()['key']
        front.start(key, {})
        front.release(key)

        model.block_status = True
        try:
            snap = front.health()
            self.assertEqual(snap['lease'], 'free')
            self.assertEqual(snap['model'], 'qwen3.8-flash-next-iq3_xxs')
            self.assertEqual(snap['startup_instructions'], {
                'enabled': True, 'sha256': 'loaded', 'source_sha256': 'source', 'loop_prevention_enabled': False})
            self.assertEqual(model.status_calls, 0)

            # FREE_RUNNING: concurrent health() must not cause acquire() to fail with 409.
            key2 = front.acquire()['key']
            self.assertEqual(front.health()['lease'], 'held')

            # HELD_RUNNING: health() and require_running() must not block each other.
            barrier = threading.Barrier(4)
            errors = []

            def run_health():
                barrier.wait()
                try:
                    res = front.health()
                    self.assertEqual(res['lease'], 'held')
                    self.assertIsNotNone(res['startup_instructions'])
                except Exception as exc:
                    errors.append(exc)

            def run_require():
                barrier.wait()
                try:
                    front.require_running(key2, model.native_key)
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=run_health), threading.Thread(target=run_health),
                       threading.Thread(target=run_require), threading.Thread(target=run_require)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=2)
            self.assertEqual(errors, [])
            self.assertEqual(model.status_calls, 0)

            front.stop(key2)
            self.assertIsNone(front.health()['startup_instructions'])
            self.assertIsNone(front.health()['model'])
        finally:
            model.unblock.set()


if __name__ == '__main__':
    unittest.main()
