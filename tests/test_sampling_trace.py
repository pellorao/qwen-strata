import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from native_service import health_with_startup, install_sampling_trace


class SamplingTraceTests(unittest.TestCase):
    def test_trace_preserves_original_options_and_hides_non_numeric_payloads(self):
        calls = []
        expected = ' temperature=1.0 top_p=0.95 top_k=20 projection=1 tune=private-value'

        class Engine:
            @staticmethod
            def sampling_keys(options):
                calls.append(options)
                return expected

        options = {'temperature': 1, 'top_p': .95, 'top_k': 20}
        messages = []
        install_sampling_trace(Engine, messages.append)
        self.assertIs(Engine.sampling_keys(options), expected)
        self.assertEqual(calls, [options])
        self.assertIs(calls[0], options)
        self.assertEqual(options, {'temperature': 1, 'top_p': .95, 'top_k': 20})
        self.assertEqual(messages, ['[native-sampling-trace] temperature=1.0 top_p=0.95 top_k=20 projection=1'])

    def test_broken_diagnostic_sink_does_not_change_generation_options(self):
        class Engine:
            @staticmethod
            def sampling_keys(options):
                return ' top_p=1.0 top_k=20'

        def closed_sink(message):
            raise OSError('Closed log')

        install_sampling_trace(Engine, closed_sink)
        self.assertEqual(Engine().sampling_keys({'temperature': 0}), ' top_p=1.0 top_k=20')

    def test_health_with_startup_reports_whitelisted_environment(self):
        written = []

        class BaseHandler:
            def __init__(self, path, command='GET'):
                self.command = command
                self.path = path

            def _json(self, status, value, *args, **kwargs):
                written.append((status, value))

        startup = {'enabled': True, 'sha256': 'abc'}
        env = {'STRATA_ADAPT_FETCH': '2', 'STRATA_ADAPT_LAG': None}
        cls = health_with_startup(BaseHandler, startup, env)
        cls('/health')._json(200, {'status': 'running'})
        self.assertEqual(written[-1], (200, {'status': 'running', 'startup_instructions': startup, 'engine_environment': env}))
        cls('/health?x=1')._json(200, {'status': 'running'})
        self.assertEqual(written[-1], (200, {'status': 'running', 'startup_instructions': startup, 'engine_environment': env}))
        cls('/health')._json(503, {'status': 'busy'})
        self.assertEqual(written[-1], (503, {'status': 'busy'}))
        cls('/health', command='POST')._json(200, {'status': 'running'})
        self.assertEqual(written[-1], (200, {'status': 'running'}))
        cls('/v1/models')._json(200, {'data': []})
        self.assertEqual(written[-1], (200, {'data': []}))
        cls_no_env = health_with_startup(BaseHandler, startup)
        cls_no_env('/health')._json(200, {'status': 'running'})
        self.assertEqual(written[-1], (200, {'status': 'running', 'startup_instructions': startup}))


if __name__ == '__main__':
    unittest.main()
