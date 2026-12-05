"""Project files that state a context window agree with the published tiers."""
import json
from pathlib import Path
import tempfile
import unittest

from src.model_process import MODELS, slug_model
from tools.ops import model_catalog

ROOT = Path(__file__).resolve().parents[1]


def installation(folder, tiers):
    path = Path(folder) / 'installation.json'
    path.write_text(json.dumps({'context_tiers': tiers}), encoding='utf-8')
    return path


def tier(window, limit):
    return [{'context_window': window, 'auto_compact_token_limit': limit}]


class CatalogWindowTests(unittest.TestCase):
    def test_default_window_is_the_first_tier(self):
        tiers = {m: tier(156584, 100000) for m in MODELS}
        tiers['IQ3_XXS'] = tier(206584, 150000) + tier(156584, 100000)
        tiers['QWEN4_ULTRA'] = tier(206584, 150000) + tier(156584, 100000)
        with tempfile.TemporaryDirectory() as folder:
            path = installation(folder, tiers)
            expected = {m: 156584 for m in MODELS}
            expected['IQ3_XXS'] = 206584
            expected['QWEN4_ULTRA'] = 206584
            self.assertEqual(model_catalog.default_windows(path), expected)
        with tempfile.TemporaryDirectory() as folder:
            path = installation(folder, {'Q2_0': tier(156584, 100000)})
            with self.assertRaisesRegex(ValueError, 'IQ2_XS'):
                model_catalog.default_windows(path)

    def test_committed_catalog_states_each_default_tier(self):
        windows = model_catalog.default_windows()
        catalog = json.loads((ROOT / 'config/model-catalog.json').read_text(encoding='utf-8'))
        for entry in catalog['models']:
            quant = slug_model(entry['slug'])
            self.assertIn(quant, windows)
            self.assertEqual((entry['context_window'], entry['max_context_window']), (windows[quant],) * 2)


class ServedModelTests(unittest.TestCase):
    def test_the_installation_serves_one_model_and_publishes_its_default_tier_first(self):
        """One served model (user 2026-10-19); its default window is the first tier, as the catalog states it.
        The maintenance baseline is the served model with the deployment defaults; no separate baseline file."""
        self.assertFalse((ROOT / 'config/maintenance-baseline.json').exists())
        windows = model_catalog.default_windows()
        value = json.loads((ROOT / 'config/installation.json').read_text(encoding='utf-8'))
        self.assertEqual(len(value['models']), 1)
        tiers = value.get('context_tiers', {}).get(value['models'][0])
        self.assertEqual(tiers[0]['context_window'], windows[value['models'][0]])


if __name__ == '__main__':
    unittest.main()
