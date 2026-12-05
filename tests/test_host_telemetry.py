from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.metrics import host_telemetry, windows_resource_sampler
from tools.metrics.host_telemetry import gpu_thermal


class HostTelemetrySamplerTests(unittest.TestCase):
    def test_sampler_stops_after_max_seconds_when_stop_missing(self):
        fake_psutil = SimpleNamespace(
            cpu_percent=lambda: 10.0,
            virtual_memory=lambda: SimpleNamespace(total=100, available=60),
            cpu_freq=lambda: None,
            process_iter=lambda *_a, **_kw: [],
        )
        ticks = iter([0.0, 0.2, 1.5])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / 'samples.jsonl'
            stop = root / 'stop'
            with patch.dict(sys.modules, {'psutil': fake_psutil}), \
                 patch('tools.metrics.windows_resource_sampler.time.monotonic', side_effect=lambda: next(ticks)), \
                 patch('tools.metrics.windows_resource_sampler.time.sleep'):
                windows_resource_sampler.sample(str(root), str(output), str(stop), max_seconds='1.0')
            self.assertEqual(len(output.read_text(encoding='utf-8').splitlines()), 1)

    def test_start_forwards_optional_max_seconds(self):
        class FakeHost:
            windows_root = 'C:/Strata'
            calls = []
            def _remote(self, script, args):
                self.calls.append((script, args))
                return {'pid': 1, 'root': 'r', 'log': 'l', 'stop': 's'}
        host = FakeHost()
        with tempfile.TemporaryDirectory() as tmp:
            host_telemetry.start(host, Path(tmp), max_seconds=3600)
        self.assertEqual(host.calls[0][1][2], '3600.0')


class GpuThermalTests(unittest.TestCase):
    def test_peak_temperature_lowest_clock_and_reasons_seen(self):
        rows = [{'gpu': {'temperature_c': 61, 'sm_clock_mhz': 1800, 'throttle_reasons': 0x4}},
                {'gpu': {'temperature_c': 74, 'sm_clock_mhz': 1500, 'throttle_reasons': 0x20}},
                {'gpu': None}]
        self.assertEqual(gpu_thermal(rows), {'max_gpu_temperature_c': 74, 'min_sm_clock_mhz': 1500,
                                             'throttle_reasons_seen': ['sw_power_cap', 'sw_thermal']})

    def test_missing_readings_stay_unknown(self):
        rows = [{'gpu': {'utilization_percent': 90}}]
        self.assertEqual(gpu_thermal(rows), {'max_gpu_temperature_c': None, 'min_sm_clock_mhz': None,
                                             'throttle_reasons_seen': None})


if __name__ == '__main__':
    unittest.main()
