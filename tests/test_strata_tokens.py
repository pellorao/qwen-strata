from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.metrics.strata_tokens import (
    engine_rates,
    parse_engine_log,
    parse_metrics_requests,
    parse_stream_timings,
    sum_engine_tokens,
)


class StrataTokenTests(unittest.TestCase):
    def test_prompt_chunk_clamp_is_not_an_incomplete_token_record(self):
        text = ('strata serve: prompt chunk 16384 -> 8192 tokens so its buffers fit in every expert cache\n'
                'strata serve: prompt 20 tokens = 5 reused + 15 read in 3 ms, '
                '2 generated in 4 ms\n')
        self.assertEqual(sum_engine_tokens(parse_engine_log(text)),
                         {'uncached_input': 15, 'cached_input': 5, 'output': 2})
        for text in ('strata serve: prompt chunk 8192 -> 4096 tokens for this request: its buffers do not fit '
                     'the slots that can be lent (#2090)', 'strata serve: prompt chunk auto: 8192 tokens, a 3-slot ring'):
            self.assertEqual(parse_engine_log(text), [])
        for text in ('strata serve: prompt ', 'strata serve: prompt chunk 16384 ->',
                     'strata serve: prompt chunk 8192 -> 4096 tokens for this request: its buf'):
            with self.assertRaises(ValueError):
                parse_engine_log(text)
    def test_budget_continuation_counts_both_physical_passes(self):
        text = ('strata serve: prompt 50072 tokens = 13058 reused + 37014 read in 11834 ms, '
                '4096 generated in 37856 ms\n'
                'strata serve: prompt 54186 tokens = 54167 reused + 19 read in 118 ms, '
                '406 generated in 3563 ms\n')
        self.assertEqual(sum_engine_tokens(parse_engine_log(text)),
                         {'uncached_input': 37033, 'cached_input': 67225, 'output': 4502})

    def test_cancelled_partial_prefill_counts_only_actual_reads(self):
        text = ('strata serve: prompt 200000 tokens = 1000 reused + 50 of 199000 read '
                'in 10 ms, 0 generated in 0 ms')
        self.assertEqual(sum_engine_tokens(parse_engine_log(text)),
                         {'uncached_input': 50, 'cached_input': 1000, 'output': 0})

    def test_missing_or_truncated_record_cannot_be_zero_cost(self):
        self.assertIsNone(sum_engine_tokens(parse_engine_log('model startup complete')))
        with self.assertRaises(ValueError):
            parse_engine_log('strata serve: prompt 50072 tokens = 13058 reused')
        with self.assertRaises(ValueError):
            parse_engine_log('strata serve: prompt 10 tokens = 8 reused + 5 read in 1 ms, '
                             '1 generated in 1 ms')

    def test_metrics_and_stream_timings_fallbacks_match_token_schema(self):
        recs = parse_metrics_requests([{
            'id': 'r1', 'gen': 2, 'prompt_tokens': 120, 'reused': 20, 'prompt_read': 100,
            'output_tokens': 10, 'engine_generated': 11, 'prompt_ms': 50.0, 'decode_ms': 250.0,
            'drafts_offered': 8, 'drafts_accepted': 5,
        }])
        self.assertEqual(sum_engine_tokens(recs), {'uncached_input': 100, 'cached_input': 20, 'output': 11})
        self.assertEqual(engine_rates(recs)['engine_input_tokens_per_second'], 2000.0)
        timings = parse_stream_timings([{
            'engine_timings': {'cache_n': 20, 'prompt_n': 100, 'prompt_ms': 50.0,
                               'predicted_n': 10, 'predicted_ms': 250.0, 'predicted_per_second': 44.0}
        }])
        self.assertEqual(sum_engine_tokens(timings), {'uncached_input': 100, 'cached_input': 20, 'output': 11})
        with self.assertRaises(ValueError):
            parse_metrics_requests([{'id': 'bad', 'prompt_tokens': 10, 'prompt_ms': None, 'decode_ms': 1.0}])


if __name__ == '__main__':
    unittest.main()
