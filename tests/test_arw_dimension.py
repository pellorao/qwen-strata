"""ARW tuning dimensions: frozen plan consistency and the per-instance effect check."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.tuning.arw_dimension import check, flag_values, load_plan, verify_effect

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / 'benchmarks/resource-calibration-v1/iq3_xxs-arw-dims5-7/plan.json'
STARTED = ('[strata] 2026-10-11 18:47:55 engine started: C:\\x\\strata.exe --serve --expert-profile C:\\x\\p.bin '
           '--spec {spec} --mtp C:\\x\\rt --suffix-draft --max-context 156584\n')


class PlanTests(unittest.TestCase):
    def test_frozen_plan_schedules(self):
        plan, dimensions, conditions = load_plan(PLAN)
        spec = dimensions['spec']['schedule']
        # Latin square rows: each round holds every value once, no value repeats a column
        self.assertEqual([sorted(spec[i:i + 4]) for i in (0, 4, 8)], [sorted(dimensions['spec']['conditions'])] * 3)
        self.assertTrue(all(len({spec[c], spec[c + 4], spec[c + 8]}) == 3 for c in range(4)))
        self.assertEqual(dimensions['cpu-share']['schedule'][:2], ['cpu-share-auto', 'cpu-share-unset'])
        self.assertEqual(dimensions['expert-profile']['schedule'][:2], ['profile-learned', 'profile-shipped'])
        self.assertTrue(dimensions['expert-profile']['blocked'])
        self.assertEqual(len(conditions), 8)

    def test_plan_rejects_unequal_repetitions(self):
        with tempfile.TemporaryDirectory() as temp:
            plan = json.loads(PLAN.read_text())
            plan['dimensions'][1]['schedule'].append('cpu-share-auto')
            (Path(temp) / 'conditions').symlink_to(PLAN.parent / 'conditions')
            (Path(temp) / 'plan.json').write_text(json.dumps(plan))
            with self.assertRaisesRegex(ValueError, 'same number'):
                load_plan(Path(temp) / 'plan.json')


class EffectTests(unittest.TestCase):
    spec = {'id': 'spec-3', 'model': 'IQ3_XXS', 'model_overrides': {'spec': 3}}
    configuration = {'args': ['--spec', '3', '--expert-profile', 'C:\\x\\p.bin']}

    def test_flags_and_log_lines_must_match(self):
        log = STARTED.format(spec=3) + 'strata verify: window up to 5 tokens, 70.1 MiB\n'
        result = verify_effect(log, [], self.spec, self.configuration, {'log_present': ['window up to 5 tokens']})
        self.assertTrue(result['ok'], result['problems'])
        self.assertEqual(result['facts']['verify_window'], '5')
        wrong = verify_effect(STARTED.format(spec=4), [], self.spec, self.configuration,
                              {'log_present': ['window up to 5 tokens']})
        self.assertEqual(len(wrong['problems']), 2)
        twice = verify_effect(STARTED.format(spec=3) * 2, [], self.spec, self.configuration, {})
        self.assertIn('one engine start', twice['problems'][0])

    def test_environment_is_read_from_the_running_engine(self):
        unset = {'id': 'cpu-share-unset', 'model': 'IQ3_XXS', 'model_environment': {'STRATA_PREFILL_CPU_SHARE': None}}
        log = STARTED.format(spec=4) + 'prefill: the CPU share is ON by default for prompt chunks below 1024 tokens\n'
        checks = {'log_present': ['the CPU share is ON by default|the CPU prefill share is not armed by default']}
        row = lambda value: [{'pid': 1, 'environment': {'STRATA_PREFILL_CPU_SHARE': value}}]
        self.assertTrue(verify_effect(log, row(None), unset, self.configuration, checks)['ok'])
        self.assertFalse(verify_effect(log, row('auto'), unset, self.configuration, checks)['ok'])
        hidden = [{'pid': 1, 'environment': None, 'unreadable': 'access denied: the engine runs elevated'}]
        self.assertTrue(verify_effect(log, hidden, unset, self.configuration, checks)['ok'])
        self.assertFalse(verify_effect(STARTED.format(spec=4), hidden, unset, self.configuration, checks)['ok'])
        self.assertTrue(verify_effect(log, [], unset, self.configuration, checks)['ok'])  # engine already stopped
        auto = {'id': 'cpu-share-auto', 'model': 'IQ3_XXS', 'model_environment': {'STRATA_PREFILL_CPU_SHARE': 'auto'}}
        self.assertFalse(verify_effect(log, row('auto'), auto, self.configuration,
                                       {'log_absent': ['the CPU share is ON by default']})['ok'])

    def test_condition_sampling_must_be_installed(self):
        condition = {'id': 'sampling-t06', 'model': 'IQ3_XXS', 'request_defaults': {'temperature': 0.6}}
        log = STARTED.format(spec=4)
        trace = '[native-sampling-trace] temperature=0.6 top_p=0.95 top_k=20\n'  # the service log, not the engine's
        checks = {'log_present': [r'\[native-sampling-trace\][^\n]*temperature=0\.6\b']}
        installed = dict(self.configuration, request_defaults={'temperature': 0.6, 'top_k': 20})
        self.assertTrue(verify_effect(log, [], condition, installed, checks, trace)['ok'])
        self.assertFalse(verify_effect(log, [], condition, installed, checks)['ok'])
        stale = dict(self.configuration, request_defaults={'temperature': 0.0})
        self.assertIn('request default temperature',
                      verify_effect(log, [], condition, stale, checks, trace)['problems'][0])

    def test_selected_tier_must_reach_the_engine(self):
        plain = {'id': 'window-206584', 'model': 'IQ3_XXS'}
        self.assertTrue(verify_effect(STARTED.format(spec=4), [], plain, self.configuration,
                                      {'context_window': 156584})['ok'])
        self.assertIn('--max-context', verify_effect(STARTED.format(spec=4), [], plain, self.configuration,
                                                     {'context_window': 206584})['problems'][0])

    def test_flag_values_and_manual_config(self):
        self.assertEqual(flag_values('x --spec 3 --suffix-draft --max-context 9'),
                         {'--spec': '3', '--suffix-draft': True, '--max-context': '9'})

    def test_bool_flag_verify_effect_and_check(self):
        import json, tempfile
        from unittest import mock
        from pathlib import Path

        res = verify_effect(
            log='engine started: strata.exe --resident-experts\n',
            environment_rows=[],
            condition={'model_overrides': {'resident-experts': True}, 'model_environment': {}},
            configuration={'args': ['--resident-experts']},
            checks={},
        )
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['problems'], [])
        mismatch = verify_effect(
            log='engine started: strata.exe\n',
            environment_rows=[],
            condition={'model_overrides': {'resident-experts': True}, 'model_environment': {}},
            configuration={'args': ['--resident-experts']},
            checks={},
        )
        self.assertFalse(mismatch['ok'])
        self.assertIn('--resident-experts', mismatch['problems'][0])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'conditions').mkdir()
            cond = {'id': 'res', 'model': 'IQ3_XXS', 'model_overrides': {'resident-experts': True}}
            (root / 'conditions' / 'res.json').write_text(json.dumps(cond), encoding='utf-8')
            plan_path = root / 'plan.json'
            plan_path.write_text(json.dumps({
                'schema': 'arw-dimension-v2',
                'model': 'IQ3_XXS',
                'dimensions': [{'id': 'res', 'conditions': ['res'], 'default': 'res', 'schedule': ['res']}],
            }), encoding='utf-8')
            with mock.patch('tools.tuning.arw_dimension.model_configuration',
                            side_effect=[{'args': []}, {'args': ['--resident-experts']}]):
                checked = check(plan_path)
        self.assertEqual(checked['res']['flags_default_to_condition'], {'--resident-experts': (False, True)})

    def test_model_settings_must_match_condition(self):
        log = STARTED.format(spec=4)
        cond_off = {'id': 'loop-off', 'model': 'QWEN4_UD_IQ4_XS',
                    'model_settings': {'qwen4_loop': None, 'qwen4_mtp_mode': 'auto', 'loop_direct_t1': False}}
        installed = dict(self.configuration, qwen4_mtp_mode='auto', loop_direct_t1=False)
        self.assertTrue(verify_effect(log, [], cond_off, installed, {})['ok'])
        stale_loop = dict(installed, qwen4_loop='D:\\Strata\\Loop.safetensors')
        self.assertIn('model setting qwen4_loop', verify_effect(log, [], cond_off, stale_loop, {})['problems'][0])
        bad_bool = dict(installed, loop_direct_t1=0)
        self.assertIn('model setting loop_direct_t1', verify_effect(log, [], cond_off, bad_bool, {})['problems'][0])
        cond_path = {'id': 'loop-on', 'model': 'QWEN4_UD_IQ4_XS',
                     'model_settings': {'qwen4_loop': '${INSTALL_ROOT}\\data\\Loop.safetensors'}}
        rendered = dict(self.configuration, qwen4_loop='D:\\Strata\\data\\Loop.safetensors')
        self.assertTrue(verify_effect(log, [], cond_path, rendered, {}, installation_root='D:\\Strata')['ok'])
        self.assertTrue(verify_effect(log, [], cond_path, rendered, {})['ok'])
        unrendered = dict(self.configuration, qwen4_loop='${INSTALL_ROOT}\\data\\Loop.safetensors')
        self.assertFalse(verify_effect(log, [], cond_path, unrendered, {})['ok'])
        wrong_root = verify_effect(log, [], cond_path, rendered, {}, installation_root='E:\\Other')
        self.assertIn('model setting qwen4_loop', wrong_root['problems'][0])

    def test_dimension_and_blocks_deploy_before_init_and_pass_plan_model(self):
        import types
        from unittest import mock
        from tools.tuning import arw_blocks, arw_dimension

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'conditions').mkdir()
            cond = {'id': 'iq4xs-off', 'model': 'QWEN4_UD_IQ4_XS', 'model_settings': {'qwen4_loop': None}}
            (root / 'conditions' / 'iq4xs-off.json').write_text(json.dumps(cond), encoding='utf-8')
            plan_path = root / 'plan.json'
            plan_path.write_text(json.dumps({
                'schema': 'arw-dimension-v2',
                'model': 'QWEN4_UD_IQ4_XS',
                'scenario': 'spec-readiness',
                'effort': 'high',
                'dimensions': [{'id': 'loop', 'conditions': {'iq4xs-off': {}}, 'default': 'iq4xs-off',
                                'schedule': ['iq4xs-off'], 'instances_per_slot': 1}],
            }), encoding='utf-8')

            def run_harness(runner):
                events = []

                class FakeHost:
                    windows_root = 'D:\\Strata'

                    def __init__(self, condition=None):
                        self.condition = condition

                    def controller(self, folder):
                        return types.SimpleNamespace(call=lambda path, timeout=15: {'lease': 'free'})

                    def log_offset(self, model=None):
                        return 0

                    def log_bytes_since(self, model, offset):
                        return b'engine started: strata.exe\n' if model else b''

                    def configuration(self, model):
                        return {'args': []}

                fake_arw_run = types.SimpleNamespace(
                    EFFORT='high',
                    init=lambda work, context_window=None: events.append(('init', context_window)),
                    stop=lambda work: events.append(('stop',)),
                )
                fake_measure = types.SimpleNamespace(
                    run_cell=lambda work, scenario, out, count, effort, **kw: (
                        events.append(('run_cell', kw.get('model'))),
                        [{'name': 'a1', 'valid': True}],
                    )[1]
                )
                fake_deploy = types.SimpleNamespace(
                    deploy=lambda condition=None: (
                        events.append(('deploy', condition[0]['model'])),
                        {'model_configuration_sha256': {'config/qwen4_ud_iq4_xs-prebuilt.json': 'abc'}},
                    )[1]
                )
                fake_host_mod = types.SimpleNamespace(MeasurementHost=FakeHost)
                with mock.patch.dict('sys.modules', {
                    'tools.arw.measure': fake_measure,
                    'tools.arw.run': fake_arw_run,
                    'tools.ops.deploy': fake_deploy,
                    'tools.ops.measurement_host': fake_host_mod,
                }), mock.patch('tools.arw.measure', fake_measure, create=True), \
                        mock.patch('tools.arw.run', fake_arw_run, create=True):
                    runner(events)
                return events

            dim_events = run_harness(lambda e: arw_dimension.run(
                plan_path, 'loop', root / 'dim-out', root / 'work'))
            self.assertEqual(dim_events, [
                ('deploy', 'QWEN4_UD_IQ4_XS'),
                ('init', None),
                ('run_cell', 'QWEN4_UD_IQ4_XS'),
                ('stop',),
            ])

            blk_events = run_harness(lambda e: arw_blocks.run_block(
                plan_path, root / 'blk-out', root / 'work', 1, 'iq4xs-off', 1, warmup=0))
            self.assertEqual(blk_events, [
                ('deploy', 'QWEN4_UD_IQ4_XS'),
                ('init', None),
                ('run_cell', 'QWEN4_UD_IQ4_XS'),
                ('stop',),
            ])

    def test_check_cross_model_plan_uses_dimension_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'conditions').mkdir()
            base = {'id': 'iq4xs-off', 'model': 'QWEN4_UD_IQ4_XS', 'model_settings': {'qwen4_loop': None}}
            alt = {'id': 'iq4xs-t0', 'model': 'QWEN4_UD_IQ4_XS', 'request_defaults': {'temperature': 0.0}}
            (root / 'conditions' / 'iq4xs-off.json').write_text(json.dumps(base), encoding='utf-8')
            (root / 'conditions' / 'iq4xs-t0.json').write_text(json.dumps(alt), encoding='utf-8')
            plan_path = root / 'plan.json'
            plan_path.write_text(json.dumps({
                'schema': 'arw-dimension-v2',
                'model': 'QWEN4_UD_IQ4_XS',
                'scenario': 'spec-readiness',
                'effort': 'high',
                'dimensions': [{'id': 'sampling', 'conditions': {'iq4xs-off': {}, 'iq4xs-t0': {}},
                                'default': 'iq4xs-off', 'schedule': ['iq4xs-off', 'iq4xs-t0'],
                                'instances_per_slot': 1}],
            }), encoding='utf-8')
            from unittest import mock
            with mock.patch('tools.ops.deployment_source.load_private',
                            return_value={'installation': {'installation_path': 'D:\\Strata'}}):
                checked = check(plan_path)
            self.assertFalse(checked['iq4xs-off']['changes_default'])
            self.assertTrue(checked['iq4xs-t0']['changes_default'])
            self.assertEqual(checked['iq4xs-t0']['request_defaults_default_to_condition']['temperature'], (1.0, 0.0))


if __name__ == '__main__':unittest.main()
