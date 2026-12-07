"""ARW run plumbing: port derivation, startup-prompt binding, result parsing and the provider config."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.arw import run as arw_run


class RunTests(unittest.TestCase):
    def test_ports_follow_user_and_home(self):
        a, b = arw_run.home_ports('/h/one', 'u'), arw_run.home_ports('/h/two', 'u')
        self.assertNotEqual(a, b)
        self.assertEqual(a, arw_run.home_ports('/h/one', 'u'))
        self.assertTrue(30000 <= a[0] < 32768 and 20000 <= a[1] < 30000)

    def test_startup_binding_needs_a_loaded_model_and_equal_sha(self):
        reply = lambda model, sha: {'model': model, 'startup_instructions': {'sha256': sha}}
        self.assertIsNone(arw_run.startup_binding(reply(None, 'x'), 'x')['ok'])
        self.assertTrue(arw_run.startup_binding(reply('m', 'x'), 'x')['ok'])
        differ = arw_run.startup_binding(reply('m', 'y'), 'x')
        self.assertFalse(differ['ok'])
        self.assertEqual((differ['loaded'], differ['expected']), ('y', 'x'))

    def test_expected_startup_sha_is_of_the_loaded_form(self):
        raw = (arw_run.ROOT / 'config/prompts/startup-instructions.txt').read_bytes()
        self.assertEqual(len(arw_run.expected_startup_sha()), 64)
        self.assertNotEqual(arw_run.expected_startup_sha(), arw_run.sha(raw))  # the loop-prevention block is removed

    def test_parse_result_takes_the_last_json_line(self):
        self.assertEqual(arw_run.parse_result('noise\n{"status": "succeeded"}\n'), {'status': 'succeeded'})
        self.assertEqual(arw_run.parse_result('not json')['stage'], 'parse')
        self.assertEqual(arw_run.parse_result('')['status'], 'failed')

    def test_health_reads_the_given_base(self):
        class Reply:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b'{"lease": "free"}'
        seen = []
        reply = arw_run.health('http://h:1', urlopen=lambda url, timeout: seen.append(url) or Reply())
        self.assertEqual((reply, seen), ({'lease': 'free'}, ['http://h:1/health']))

    def test_run_instance_hands_the_process_to_the_started_callback(self):
        process = mock.Mock(returncode=0)
        process.communicate.return_value = ('{"status": "succeeded"}\n', '')
        seen = []
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(arw_run.arw_pin, 'ensure', return_value=Path(tmp)), \
                mock.patch.object(arw_run, 'run_command', return_value=['x']), mock.patch.object(arw_run, 'settings', return_value={}), \
                mock.patch.object(arw_run, 'environment', return_value={}):
            result, path, seconds = arw_run.run_instance('w', 's', 'a1', popen=lambda *a, **k: process, started=seen.append)
        self.assertEqual((result['status'], seen), ('succeeded', [process]))
        self.assertGreaterEqual(seconds, 0)

    def test_arw_model_name_matches_every_catalog_slug_suffix(self):
        from src.model_process import MODELS, model_slug
        for model in MODELS:
            alias = arw_run.arw_model_name(model)
            self.assertTrue(model_slug(model).endswith('-' + alias.lower()), (model, alias))

    def test_strata_install_view_symlinks_legacy_and_aliases_qwen4_deployment(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('legacy', 'qwen4'):
                inst = root / name
                (inst / 'config/prompts').mkdir(parents=True)
                (inst / 'config/frontend.json').write_text(json.dumps({'listen_address': '127.0.0.1', 'port': 8000}))
                (inst / 'config/prompts/compact-prompt.txt').write_text('compact')
            (root / 'legacy/config/deployment.json').write_text(json.dumps({'models': ['IQ3_XXS']}))
            arw_run.strata_install_view(root / 'legacy', root / 'legacy-view', '127.0.0.1')
            self.assertTrue((root / 'legacy-view/config/deployment.json').is_symlink())
            (root / 'qwen4/config/deployment.json').write_text(json.dumps({
                'models': ['QWEN4_UD_IQ4_XS'],
                'context_tiers': {'QWEN4_UD_IQ4_XS': [{'context_window': 206584, 'auto_compact_token_limit': 150000}]},
                'model_overrides': {'QWEN4_UD_IQ4_XS': {'qwen4_loop': None}},
            }))
            arw_run.strata_install_view(root / 'qwen4', root / 'qwen4-view', '127.0.0.1')
            view_dep = root / 'qwen4-view/config/deployment.json'
            self.assertFalse(view_dep.is_symlink())
            self.assertTrue((root / 'qwen4-view/config/prompts/compact-prompt.txt').is_symlink())
            parsed = json.loads(view_dep.read_text())
            self.assertEqual(parsed['models'], ['UD-IQ4_XS'])
            self.assertIn('UD-IQ4_XS', parsed['context_tiers'])
            self.assertIn('UD-IQ4_XS', parsed['model_overrides'])

    def test_model_id_and_settings_use_explicit_model_or_work_catalog(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / 'work'
            codex_home = arw_run.paths(work)['codex_home']
            codex_home.mkdir(parents=True)
            (codex_home / 'models_cache.json').write_text(
                json.dumps({'models': [{'slug': 'qwen4-35b-a3b-ud-iq4_xs'}]}), encoding='utf-8')
            with mock.patch.object(arw_run, 'served_model', return_value='IQ3_XXS') as served:
                self.assertEqual(arw_run.model_id('QWEN4_UD_IQ4_XS'), 'qwen4-35b-a3b-ud-iq4_xs')
                self.assertEqual(arw_run.settings(model='QWEN4_UD_IQ4_XS', effort='high')['model'],
                                 'qwen4-35b-a3b-ud-iq4_xs')
                self.assertEqual(arw_run.model_id(work=work), 'qwen4-35b-a3b-ud-iq4_xs')
                self.assertEqual(arw_run.settings(work=work)['model'], 'qwen4-35b-a3b-ud-iq4_xs')
                served.assert_not_called()

    def test_run_instance_uses_explicit_model_and_work_catalog_in_settings(self):
        import json
        process = mock.Mock(returncode=0)
        process.communicate.return_value = ('{"status": "succeeded"}\n', '')
        seen = []
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / 'work'
            codex_home = arw_run.paths(work)['codex_home']
            codex_home.mkdir(parents=True)
            (codex_home / 'models_cache.json').write_text(
                json.dumps({'models': [{'slug': 'qwen4-35b-a3b-ud-iq4_xs'}]}), encoding='utf-8')
            with mock.patch.object(arw_run.arw_pin, 'ensure', return_value=Path(tmp)), \
                    mock.patch.object(arw_run, 'served_model', return_value='IQ3_XXS') as served, \
                    mock.patch.object(arw_run, 'run_command',
                                      side_effect=lambda c, s, i, st: seen.append(st['model']) or ['x']), \
                    mock.patch.object(arw_run, 'environment', return_value={}):
                arw_run.run_instance(work, 's', 'a1', popen=lambda *a, **k: process)
                arw_run.run_instance(work, 's', 'a2', popen=lambda *a, **k: process, model='QWEN4_UD_Q4_K_XL')
            served.assert_not_called()
        self.assertEqual(seen, ['qwen4-35b-a3b-ud-iq4_xs', 'qwen4-35b-a3b-ud-q4_k_xl'])


if __name__ == '__main__':unittest.main()
