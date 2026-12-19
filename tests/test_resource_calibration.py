import sys,json,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import importlib.util,tempfile,hashlib
from tools.tuning.resource_calibration import inspect_reply, classify_rows, experiment_schedule, frozen_inputs, load_facts, kv_facts, disk_read_delta
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('ple_workload',ROOT/'benchmarks/resource-calibration-v1/ple_workload.py')
ple_workload=importlib.util.module_from_spec(spec);spec.loader.exec_module(ple_workload)
spec=importlib.util.spec_from_file_location('calibration_workload',ROOT/'benchmarks/resource-calibration-v1/workload.py')
calibration_workload=importlib.util.module_from_spec(spec);spec.loader.exec_module(calibration_workload)
FAKE_VOCAB={'Ġ'+''.join(chr(97+(i//26**k)%26)for k in range(4))+'q':i for i in range(26000)}

class ResourceCalibrationTests(unittest.TestCase):
    def test_cpu_share_schedule_retains_only_approved_six_and_environment_change(self):
        root=Path(__file__).resolve().parents[1]
        plan=json.loads((root/'benchmarks/resource-calibration-v1/cpu-share-plan.json').read_text())
        jobs=experiment_schedule(plan)
        self.assertEqual(len(jobs),6)
        self.assertEqual({(x['condition'],x['repetition'])for x in jobs},{(c,r)for c in ['off','on']for r in [1,2,3]})
        for job in jobs:
            self.assertEqual(job['overrides'],{})
            self.assertEqual(job['environment'],{'STRATA_PREFILL_CPU_SHARE':0 if job['condition']=='off'else'auto'})
        plan['schedule'][1]=plan['schedule'][0]
        with self.assertRaises(ValueError):experiment_schedule(plan)

    def test_prefill_scope_retains_two_three_repeat_conditions(self):
        plan={'candidate_dimension':'prefill','conditions':[8192,16384],
              'fixed_pool_affinity':'all','pool_workers':23,
              'schedule':[{'tokens':c,'repetition':r}for c in [8192,16384]for r in [1,2,3]]}
        jobs=experiment_schedule(plan)
        self.assertEqual(len(jobs),6)
        for job in jobs:self.assertEqual(job['overrides'],{'pool-affinity':'all','pool-workers':23,'prefill':job['condition']})
        plan['schedule'][1]=plan['schedule'][0]
        with self.assertRaises(ValueError):experiment_schedule(plan)
    def test_ple_scope_changes_only_io_mode_with_six_unique_observations(self):
        root=Path(__file__).resolve().parents[1]
        plan=json.loads((root/'benchmarks/resource-calibration-v1/ple-io-plan.json').read_text())
        jobs=experiment_schedule(plan)
        self.assertEqual(len(jobs),6)
        self.assertEqual({(j['condition'],j['repetition'])for j in jobs},{(m,r)for m in ['direct','mmap']for r in [1,2,3]})
        for job in jobs:self.assertEqual(job['overrides'],{'pool-affinity':'all','pool-workers':23,'ple-io':job['condition']})
        plan['schedule'][1]=plan['schedule'][0]
        with self.assertRaises(ValueError):experiment_schedule(plan)
    def test_worker_scope_has_nine_independent_three_repeat_conditions(self):
        root=Path(__file__).resolve().parents[1]
        plan=json.loads((root/'benchmarks/resource-calibration-v1/worker-plan.json').read_text())
        jobs=experiment_schedule(plan)
        self.assertEqual(len(jobs),9)
        self.assertEqual({(j['condition'],j['repetition'])for j in jobs},{(w,r)for w in [23,15,12]for r in [1,2,3]})
        self.assertTrue(all(j['overrides']['pool-affinity']=='all'for j in jobs))
        plan['schedule'][1]=plan['schedule'][0]
        with self.assertRaises(ValueError):experiment_schedule(plan)
    def test_vram_reserve_scope_has_nine_observations_changing_only_reserve(self):
        root=Path(__file__).resolve().parents[1]
        plan=json.loads((root/'benchmarks/resource-calibration-v1/vram-reserve-plan.json').read_text())
        jobs=experiment_schedule(plan)
        self.assertEqual(len(jobs),9)
        self.assertEqual({(j['condition'],j['repetition'])for j in jobs},{(v,r)for v in [1024,768,512]for r in [1,2,3]})
        for job in jobs:self.assertEqual(job['overrides'],{'pool-affinity':'all','pool-workers':23,'vram-reserve-mib':job['condition']})
        plan['conditions']=[1024,768,256]
        with self.assertRaises(ValueError):experiment_schedule(plan)
    def reply(self,value,raw=False):return {'choices':[{'finish_reason':'stop','message':{'content':value if raw else json.dumps(value)}}]}
    def test_generic_conditions_carry_overrides_and_reject_gaps(self):
        plan={'candidate_dimension':'pcie-frac','schema':'conditions-v2',
              'conditions':[{'id':'measured','overrides':{'pcie-frac':None}},{'id':'zero','overrides':{'pcie-frac':'0.00'}}],
              'schedule':[{'condition':c,'repetition':r}for r in(1,2,3)for c in('measured','zero')]}
        jobs=experiment_schedule(plan)
        self.assertEqual(len(jobs),6);self.assertEqual(jobs[0]['overrides'],{'pcie-frac':None})
        self.assertEqual(jobs[1]['label'],'zero-r1')
        plan['schedule']=plan['schedule'][:-1]
        with self.assertRaises(ValueError):experiment_schedule(plan)
        plan['conditions'][0]={'id':'measured'}
        with self.assertRaises(ValueError):experiment_schedule(plan)
    def test_complete_wrong_answer_is_not_retried(self):
        result=inspect_reply(self.reply([{'id':'x','available':8}]),[{'id':'x','available':9}])
        self.assertTrue(result['complete']);self.assertFalse(result['pass'])
    def test_native_boolean_is_not_accepted_as_integer(self):
        result=inspect_reply(self.reply([{'active':1}]),[{'active':True}])
        self.assertTrue(result['complete']);self.assertFalse(result['pass'])
    def test_partial_and_progress_messages_require_continuation(self):
        expected=[{'id':'a'},{'id':'b'}]
        for value,raw in [([{'id':'a'}],False),('I will continue checking.',True)]:
            self.assertFalse(inspect_reply(self.reply(value,raw),expected)['complete'])
        self.assertTrue(inspect_reply(self.reply(expected),expected)['pass'])
    def test_complete_wrong_wrapper_is_final_format_failure(self):
        result=inspect_reply(self.reply({'rows':[{'id':'a'}]}),[{'id':'a'}])
        self.assertTrue(result['complete']);self.assertFalse(result['pass'])
    def test_complete_fenced_array_does_not_trigger_a_retry(self):
        expected=[{'id':'a'}]
        result=inspect_reply(self.reply('```json\n'+json.dumps(expected)+'\n```',True),expected)
        self.assertTrue(result['complete']);self.assertFalse(result['pass'])

    def test_context_length_validation_may_run_one_default_condition(self):
        plan={'candidate_dimension':'context-length','schema':'conditions-v2',
              'conditions':[{'id':'default-160k','overrides':{'max-context':206584}}],
              'schedule':[{'condition':'default-160k','repetition':r}for r in(1,2,3)]}
        self.assertEqual([j['label']for j in experiment_schedule(plan)],['default-160k-r1','default-160k-r2','default-160k-r3'])
        plan['candidate_dimension']='pcie-frac'
        with self.assertRaises(ValueError):experiment_schedule(plan)

    def test_generic_conditions_accept_bool_flag_override(self):
        plan={'candidate_dimension':'resident-experts','schema':'conditions-v2',
              'conditions':[{'id':'arena','overrides':{'ram-keep-gib':0}},
                            {'id':'res','overrides':{'resident-experts':True},'environment':{'STRATA_ADAPT_LAG':None}}],
              'schedule':[{'condition':c,'repetition':r}for r in(1,2,3)for c in('arena','res')]}
        jobs=experiment_schedule(plan)
        self.assertEqual(len(jobs),6)
        self.assertEqual(jobs[1]['overrides'],{'resident-experts':True})
        self.assertEqual(jobs[1]['environment'],{'STRATA_ADAPT_LAG':None})

    def test_run_case_native_health_fallback_and_bool_flag(self):
        import hashlib, tempfile
        from pathlib import Path
        from tools.tuning.resource_calibration import ROOT, run_case

        startup_sha = hashlib.sha256((ROOT / 'config' / 'prompts' / 'startup-instructions.txt').read_bytes()).hexdigest()

        class FakeController:
            def __init__(self, folder, status):
                self.credential = folder / 'lease.json'
                self._status = status
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def call(self, path, payload=None, timeout=None):
                return {'status': 'stopped'}
            def start(self, **options):
                return self._status, 0.1
            def stop(self):
                return {'status': 'stopped'}

        class FakeHost:
            def __init__(self, installation, status, log_line=b'engine started: strata.exe --resident-experts\n'):
                self.installation = installation
                self._status = status
                self._log = log_line + b'prompt 10 tokens = 0 reused + 10 read in 10.0 ms, 5 generated in 20.0 ms\n'
            def controller(self, folder):
                return FakeController(folder, self._status)
            def log_offset(self, model):
                return 0
            def log_bytes_since(self, model, offset):
                return self._log
            def engine_environment(self, env):
                return [{'pid': 123, 'environment': None, 'unreadable': True}]

        plan = {
            'schema': 'conditions-v2',
            'baseline': {'start_options': {'model': 'IQ3_XXS', 'engine_overrides': {}, 'request_defaults': {'chat': {}}}},
            'prompt_binding': {'startup_sha256': startup_sha},
            'per_logical_request_work_seconds_limit': 10,
        }
        workload = {'cases': [], 'schema_version': 3}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            startup_meta = {'path': 'config/prompts/startup-instructions.txt',
                            'enabled': True, 'sha256': startup_sha}
            env_req = {'STRATA_ROUTE_PRIOR': '1.5', 'STRATA_ADAPT_LAG': None}
            ok_status = {
                'status': 'running', 'model_pid': 123,
                'native_health': {'max_context': 206584, 'startup_instructions': startup_meta,
                                  'engine_environment': {'STRATA_ROUTE_PRIOR': '1.5', 'STRATA_ADAPT_LAG': None}},
            }
            job = {'label': 'r1', 'condition': 'res', 'repetition': 1,
                   'overrides': {'resident-experts': True}, 'environment': env_req}
            row = run_case(FakeHost(root, ok_status), plan, workload, job, root / 'ok')
            self.assertEqual(row['status'], 'closed-valid-observation', row)
            self.assertTrue(row['pass'], row)
            self.assertTrue(row['effective_args']['resident-experts'])

            false_job = {'label': 'r1f', 'condition': 'res_off', 'repetition': 1,
                         'overrides': {'resident-experts': False}, 'environment': {}}
            row_f = run_case(FakeHost(root, ok_status, b'engine started: strata.exe\n'),
                             plan, workload, false_job, root / 'ok_false')
            self.assertEqual(row_f['status'], 'closed-valid-observation', row_f)
            self.assertFalse(row_f['effective_args']['resident-experts'])

            missing_env_status = {
                'status': 'running', 'model_pid': 123,
                'native_health': {'max_context': 206584, 'startup_instructions': startup_meta,
                                  'engine_environment': {'STRATA_ROUTE_PRIOR': '1.5'}},
            }
            row_missing = run_case(FakeHost(root, missing_env_status), plan, workload, job, root / 'missing_env')
            self.assertEqual(row_missing['status'], 'infrastructure-error-needs-impact-assessment')
            self.assertEqual(row_missing['error_type'], 'RuntimeError')

            bad_bool_job = {'label': 'r2', 'condition': 'bad', 'repetition': 1,
                            'overrides': {'resident-experts': 1}, 'environment': {}}
            row_bad = run_case(FakeHost(root, ok_status), plan, workload, bad_bool_job, root / 'bad_bool')
            self.assertEqual(row_bad['status'], 'infrastructure-error-needs-impact-assessment')
            self.assertEqual(row_bad['error_type'], 'ValueError')

    def test_run_case_cleanup_saves_stop_and_finishes_telemetry_on_metrics_error(self):
        import hashlib, tempfile
        from pathlib import Path
        from unittest import mock
        from tools.tuning.resource_calibration import ROOT, run_case

        startup_sha = hashlib.sha256((ROOT / 'config' / 'prompts' / 'startup-instructions.txt').read_bytes()).hexdigest()

        class FakeController:
            def __init__(self, folder, status):
                self.credential = folder / 'lease.json'
                self._status = status
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def call(self, path, payload=None, timeout=None):
                if path.startswith('/strata/metrics'):
                    return {'requests': [{'id': 'req-1', 'prompt_tokens': None, 'prompt_ms': None, 'decode_ms': None}]}
                if path.endswith('/chat/completions'):
                    return {'choices': [{'finish_reason': 'stop', 'message': {'content': '[{"id":"a"}]'}}]}
                return {'status': 'stopped'}
            def start(self, **options):
                return self._status, 0.1
            def stop(self):
                return {'status': 'stopped'}

        class FakeHost:
            def __init__(self, installation, status):
                self.installation = installation
                self._status = status
            def controller(self, folder):
                return FakeController(folder, self._status)
            def log_offset(self, model):
                return 0
            def log_bytes_since(self, model, offset):
                return b'engine started: strata.exe\n'

        plan = {
            'schema': 'conditions-v2',
            'telemetry': {'interval_seconds': 1},
            'baseline': {
                'start_options': {'model': 'IQ3_XXS', 'engine_overrides': {}},
                'request_options': {'chat': {}},
            },
            'prompt_binding': {'startup_sha256': startup_sha},
            'per_logical_request_work_seconds_limit': 10,
        }
        workload = {
            'schema_version': 3,
            'cases': [{'id': 'c1', 'question': 'q', 'expected': [{'id': 'a'}]}],
            'shared_prefix': '',
        }
        status = {
            'status': 'running', 'model_pid': 123,
            'native_health': {
                'max_context': 206584,
                'startup_instructions': {'path': 'config/prompts/startup-instructions.txt',
                                         'enabled': True, 'sha256': startup_sha},
            },
        }
        job = {'label': 'r1', 'condition': 'base', 'repetition': 1, 'overrides': {}, 'environment': {}}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'case'
            with mock.patch('tools.metrics.host_telemetry.start', return_value={'pid': 999}) as start_mock, \
                 mock.patch('tools.metrics.host_telemetry.finish', return_value={'stopped': True}) as finish_mock:
                row = run_case(FakeHost(Path(tmp), status), plan, workload, job, folder)
            start_mock.assert_called_once()
            finish_mock.assert_called_once()
            self.assertTrue((folder / 'stop.json').is_file())
            self.assertEqual(row['status'], 'infrastructure-error-needs-impact-assessment')
            self.assertEqual(row['error_type'], 'ValueError')


class LongContextWorkloadTests(unittest.TestCase):
    def test_version1_is_unchanged_for_frozen_plans(self):
        plan=json.loads((ROOT/'benchmarks/resource-calibration-v1/iq3_xxs-night-2026-10-12/kv-long/plan-150k.json').read_text())
        workload=calibration_workload.build(3609)
        for case,binding in zip(workload['cases'],plan['workload']['case_bindings']):
            text=workload['shared_prefix']+case['question']
            self.assertEqual(hashlib.sha256(text.encode()).hexdigest(),binding['user_text_sha256'])
            self.assertNotIn('alternatives',case)

    def test_version2_asks_distinguishable_same_label_pairs(self):
        workload=calibration_workload.build(3754,2);first=workload['cases'][0]
        ids=[r['id']for r in first['expected']];self.assertEqual(len(set(ids)),28)
        self.assertEqual(ids[0],'R00999');self.assertEqual(ids[14],'R01999')
        labels={json.loads(line)['id']:json.loads(line)['label']for line in workload['shared_prefix'].splitlines()if line.startswith('{')}
        for a,b in zip(ids[:14],ids[14:]):self.assertEqual(labels[a],labels[b])
        for want,alts in zip(first['expected'],first['alternatives']['same-label']):
            self.assertTrue(alts)
            for alt in alts:self.assertNotEqual({k:v for k,v in alt.items()if k!='id'},{k:v for k,v in want.items()if k!='id'})

    def test_version2_is_unchanged_for_frozen_plans(self):
        plan=json.loads((ROOT/'benchmarks/resource-calibration-v1/iq3_xxs-longctx-2026-10-24/plan-150k.json').read_text())
        workload=calibration_workload.build(plan['workload']['record_count'],2)
        for case,binding in zip(workload['cases'],plan['workload']['case_bindings']):
            self.assertEqual(hashlib.sha256((workload['shared_prefix']+case['question']).encode()).hexdigest(),binding['user_text_sha256'])
            self.assertEqual(hashlib.sha256(json.dumps(case['alternatives'],sort_keys=True,separators=(',',':')).encode()).hexdigest(),binding['alternatives_sha256'])

    @staticmethod
    def solve_v3(workload):
        """Independent solver: parse every record and update format, then answer each question from its text."""
        import re
        recs={};field_names={'cap':'capacity','area':'region','rsv':'reserve'}
        def put(rid,**fields):recs.setdefault(rid,{}).update(fields)
        body=workload['shared_prefix'].split('BEGIN RECORDS\n')[1].split('\nEND RECORDS')[0].splitlines()
        for line in body:
            if m:=re.match(r'UPDATE label=(\S+) region=(\w+) (\w+)=(\d+)$',line):
                [d.__setitem__(m[3],int(m[4]))for d in recs.values()if d.get('label')==m[1]and d.get('region')==m[2]];continue
            if m:=re.match(r'Correction: the record labelled (\S+) in the (\w+) region now has (\w+) (\d+)\.$',line):
                [d.__setitem__(m[3],int(m[4]))for d in recs.values()if d.get('label')==m[1]and d.get('region')==m[2]];continue
            if line.startswith('{"update"'):
                d=json.loads(line);rid=d.pop('update');recs[rid].update(d);continue
            if m:=re.match(r'UPDATE id=(R\d+) (\w+)=(\d+)$',line):recs[m[1]][m[2]]=int(m[3]);continue
            if m:=re.match(r'Correction: record (R\d+) now has (\w+) (\d+)\.$',line):recs[m[1]][m[2]]=int(m[3]);continue
            if m:=re.match(r'WARN dispatch id=(R\d+) set (\w+)=(\d+)$',line):recs[m[1]][field_names.get(m[2],m[2])]=int(m[3]);continue
            if line.startswith('{'):
                d=json.loads(line);put(d['id'],**d);continue
            if line.startswith('|'):
                cells=[c.strip() for c in line.strip('|').split('|')];d={'id':cells[0]}
                for c in cells[1:]:name,val=c.split(' ',1);d[name]=int(val)if val.isdigit()else val
                put(d['id'],**d);continue
            if line.startswith('Record '):
                m=re.match(r'Record (R\d+), labelled (\S+), is in the (\w+) region\. Its capacity is (\d+), (\d+) units are used and (\d+) are held in reserve\.(?: It links to record (R\d+)\.)?$',line)
                put(m[1],label=m[2],region=m[3],capacity=int(m[4]),used=int(m[5]),reserve=int(m[6]),**({'link':m[7]}if m[7]else{}));continue
            tokens=dict(t.split('=',1)for t in line.replace('INFO dispatch ','').split())
            d={field_names.get(k,k):int(v)if v.isdigit()else v for k,v in tokens.items()}
            d['link']=d.pop('next',d.get('link'))
            if d['link'] is None:del d['link']
            put(d['id'],**d)
        answers=[]
        for case in workload['cases']:
            for n,line in enumerate(case['question'].splitlines()[1:],1):
                text=line.split('. ',1)[1];ids=re.findall(r'R\d+',text)
                if text.startswith('What is the current'):a=recs[ids[0]][re.match(r'What is the current (\w+)',text)[1]]
                elif text.startswith('What is the capacity of record') and (' plus ' in text or ' minus ' in text):
                    x,y=recs[ids[0]]['capacity'],recs[ids[1]]['capacity'];a=x+y if ' plus ' in text else x-y
                elif text.startswith('Find the record'):
                    label,region,what=re.match(r'Find the record with label (\S+) and region (\w+)\. What is its (\w+)\?',text).groups()
                    hit=[r for r,d in recs.items()if d['label']==label and d['region']==region];assert len(hit)==1
                    a=hit[0]if what=='ID' else recs[hit[0]]['capacity']
                elif text.startswith('What is the'):a=recs[ids[0]][re.match(r'What is the (\w+)',text)[1]]
                elif text.startswith('Give the'):
                    f1,f2=re.match(r'Give the (\w+) of record R\d+ and the (\w+)',text).groups();a=f'{recs[ids[0]][f1]},{recs[ids[1]][f2]}'
                elif text.startswith('Which of'):
                    best=max(ids,key=lambda r:recs[r]['capacity']);a=f"{best},{recs[best]['capacity']}"
                else:a=recs[recs[ids[0]]['link']][re.search(r'What is the (\w+) of the record',text)[1]]
                answers.append(a)
        return answers

    def test_version3_answers_match_an_independent_solver(self):
        for seed in (1,2):
            workload=calibration_workload.build(900,3,seed=seed,questions=120,batch=8,find_share=0.2,both_fields=0.5,twin_update_share=0.8,label_update_share=0.5)
            self.assertEqual([str(a)for a in self.solve_v3(workload)],[r['a']for c in workload['cases']for r in c['expected']])

    def test_version3_is_deterministic_and_seeded(self):
        a=calibration_workload.build(600,3,seed=5,questions=16);b=calibration_workload.build(600,3,seed=5,questions=16)
        self.assertEqual(a,b)
        self.assertNotEqual(a['shared_prefix'],calibration_workload.build(600,3,seed=6,questions=16)['shared_prefix'])
        for other in ('twin_rate','update_rate','near_share','combo_share','twin_update_share','both_fields','label_update_share'):
            self.assertNotEqual(a['shared_prefix']+json.dumps(a['cases']),
                                (lambda w:w['shared_prefix']+json.dumps(w['cases']))(calibration_workload.build(600,3,seed=5,questions=16,**{other:0.6})))

    def test_version3_mixes_formats_types_twins_and_positions(self):
        workload=calibration_workload.build(1500,3,seed=3,questions=200,batch=10)
        prefix=workload['shared_prefix']
        for marker in ('{"id"','| R','id=R','Record R','INFO dispatch','{"update"','UPDATE id=','Correction:','WARN dispatch'):
            self.assertIn(marker,prefix)
        items=[i for c in workload['cases']for i in c['items']]
        self.assertEqual({i['type']for i in items},{'retrieve','latest','join','jump','compare','arith','find'})
        self.assertEqual(sorted({int(i['pos']*9.999)for i in items}),list(range(10)))
        self.assertTrue(any(i['near']for i in items) and not all(i['near']for i in items))
        for case in workload['cases']:
            self.assertEqual(len(case['expected']),10);self.assertEqual(len(case['alternatives']['twin']),10)
            for want,alts in zip(case['expected'],[a for a in case['alternatives']['twin']]):
                for alt in alts:self.assertNotEqual(alt['a'],want['a'])
        twins=[t for c in workload['cases']for q,t in zip(c['items'],c['alternatives']['twin'])if t]
        self.assertTrue(twins)
        self.assertEqual(len({c['expected'][0]['id']for c in workload['cases']}),1)

    def test_version3_answers_are_strings_and_lenient_scoring_ignores_quoting(self):
        workload=calibration_workload.build(900,3,seed=4,questions=16)
        case=workload['cases'][0];self.assertTrue(case['lenient'])
        self.assertTrue(all(isinstance(r['a'],str)for r in case['expected']))
        said=[{'id':r['id'],'a':int(r['a'])if r['a'].lstrip('-').isdigit()else r['a']}for r in case['expected']]
        reply={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(said)}}]}
        self.assertTrue(inspect_reply(reply,case['expected'],case['alternatives'],True)['pass'])
        self.assertFalse(inspect_reply(reply,case['expected'],case['alternatives'])['pass'])

    def test_version3_rejects_unknown_knobs_and_partial_batches(self):
        with self.assertRaises(ValueError):calibration_workload.build(600,3,bogus=1)
        with self.assertRaises(ValueError):calibration_workload.build(600,3,questions=15,batch=8)

    def test_per_repetition_prefixes_are_bound_and_counted(self):
        w=[calibration_workload.build(400,3,seed=s,questions=16)for s in (1,2)]
        workload={'schema_version':3,'repetitions':{'len-r1':{'shared_prefix':w[0]['shared_prefix'],'cases':w[0]['cases']},
                                                    'len-r2':{'shared_prefix':w[1]['shared_prefix'],'cases':w[1]['cases']}}}
        digest=lambda t:hashlib.sha256(t.encode()).hexdigest()
        canon=lambda v:digest(json.dumps(v,sort_keys=True,separators=(',',':')))
        plan={'authorization':{'approved':True},'baseline':{'start_options':{'model':'IQ3_XXS'}},
              'candidate_dimension':'context-length','schema':'conditions-v2','conditions':[{'id':'len','overrides':{'max-context':206584}}],
              'repetitions_per_condition':2,'schedule':[{'condition':'len','repetition':r}for r in (1,2)],'model_instances':2,
              'logical_requests':4,'source_sha256':{},
              'workload':{'case_bindings':{k:[{'id':c['id'],'user_text_sha256':digest(rep['shared_prefix']+c['question']),
                                              'expected_sha256':canon(c['expected']),'alternatives_sha256':canon(c['alternatives'])}
                                             for c in rep['cases']]for k,rep in workload['repetitions'].items()}}}
        with tempfile.TemporaryDirectory()as folder:
            paths=[Path(folder)/'plan.json',Path(folder)/'workload.json']
            paths[0].write_text(json.dumps(plan));paths[1].write_text(json.dumps(workload))
            frozen_inputs(*paths)
            plan['workload']['file_sha256']=digest(paths[1].read_text());paths[0].write_text(json.dumps(plan));frozen_inputs(*paths)
            plan['logical_requests']=3;paths[0].write_text(json.dumps(plan))
            with self.assertRaises(ValueError):frozen_inputs(*paths)

    def test_version2_does_not_clamp_available(self):
        workload=calibration_workload.build(3754,2)
        for case in workload['cases'][1:]:
            self.assertIn('do not clamp',case['question'])
        self.assertTrue(any(r['available']<0 for r in workload['cases'][2]['expected']))

    def test_rows_name_same_label_confusion_and_other_errors(self):
        expected=[{'id':'R1','v':1},{'id':'R2','v':2},{'id':'R3','v':3},{'id':'R4','v':4}]
        alts={'same-label':[[{'id':'R1','v':9}],[{'id':'R2','v':8}],[],[]]}
        got=[{'id':'R1','v':9},{'id':'R2','v':5},{'id':'R3','v':3}]
        self.assertEqual(classify_rows(got,expected,alts),['same-label','other','ok','missing'])
        reply={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(got)}}]}
        self.assertEqual(inspect_reply(reply,expected,alts)['row_classes'][0],'same-label')

    def test_alternatives_are_bound_by_the_plan(self):
        workload=calibration_workload.build(2000,2)
        digest=lambda v:hashlib.sha256(v.encode()).hexdigest()
        bindings=[{'id':c['id'],'user_text_sha256':digest(workload['shared_prefix']+c['question']),
                   'expected_sha256':digest(json.dumps(c['expected'],sort_keys=True,separators=(',',':'))),
                   'alternatives_sha256':digest(json.dumps(c['alternatives'],sort_keys=True,separators=(',',':')))}
                  for c in workload['cases']]
        plan={'candidate_dimension':'context-length','schema':'conditions-v2',
              'authorization':{'approved':True},'baseline':{'start_options':{'model':'IQ3_XXS'}},
              'conditions':[{'id':'d','overrides':{'max-context':206584}}],
              'schedule':[{'condition':'d','repetition':r}for r in(1,2,3)],'model_instances':3,'logical_requests':9,
              'source_sha256':{},'workload':{'case_bindings':bindings}}
        with tempfile.TemporaryDirectory()as folder:
            paths=[Path(folder)/'plan.json',Path(folder)/'workload.json']
            paths[0].write_text(json.dumps(plan));paths[1].write_text(json.dumps(workload))
            frozen_inputs(*paths)
            workload['cases'][0]['alternatives']['same-label'][0]=[]
            paths[1].write_text(json.dumps(workload))
            with self.assertRaises(ValueError):frozen_inputs(*paths)


class PleReadPathTests(unittest.TestCase):
    def plan(self,name):return json.loads((ROOT/f'benchmarks/resource-calibration-v1/iq3_xxs-{name}-plan.json').read_text())

    def test_each_repetition_reads_unseen_text_and_targets_are_in_order(self):
        workload=ple_workload.build(FAKE_VOCAB)
        self.assertEqual(workload,ple_workload.build(FAKE_VOCAB))
        texts=[c['user_text']for r in workload['repetitions'].values()for c in r['cases']]
        self.assertEqual(len(set(texts)),9)
        case=workload['repetitions']['2']['cases'][0];text=case['user_text']
        lines=[f"TARGET {t['target']}: code={t['code']} amount={t['amount']}"for t in case['expected']]
        self.assertEqual(len(lines),ple_workload.TARGETS)
        self.assertEqual(sorted(lines,key=text.index),lines)
        body=text.split('BEGIN TEXT\n')[1].split('\nEND TEXT')[0]
        self.assertEqual(body.count('TARGET'),ple_workload.TARGETS)
        self.assertEqual(len(body.split())-ple_workload.TARGETS*4,ple_workload.FILLER_WORDS)

    def test_probe_plan_is_three_load_only_thread_counts(self):
        plan=self.plan('ple-probe');jobs=experiment_schedule(plan)
        self.assertTrue(plan['probe_only']);self.assertEqual(plan['logical_requests'],0)
        self.assertEqual([(j['condition'],j['environment'])for j in jobs],
                         [(f'io{n}',{'STRATA_IO_THREADS':n})for n in(4,16,64)])
        self.assertTrue(all(j['overrides']=={'ple-io':'direct'}for j in jobs))

    def test_main_plans_are_latin_squares_differing_only_in_condition_c(self):
        for c in('c-io16','c-io64','c-inflight1024'):
            plan=self.plan('ple-path-'+c);jobs=experiment_schedule(plan)
            rows=[[j['condition']for j in jobs if j['repetition']==r]for r in(1,2,3)]
            self.assertEqual(rows,[['direct','mmap',c],['mmap',c,'direct'],[c,'direct','mmap']])
            self.assertEqual(plan['conditions'][:2],[{'id':'direct','overrides':{'ple-io':'direct'}},{'id':'mmap','overrides':{'ple-io':'mmap'}}])
            self.assertEqual(plan['per_logical_request_work_seconds_limit'],300)

    def test_per_repetition_workload_binds_every_repetition(self):
        workload=ple_workload.build(FAKE_VOCAB);plan=self.plan('ple-path-c-io16')
        plan['source_sha256']={};digest=lambda b:__import__('hashlib').sha256(b).hexdigest()
        plan['workload']['case_bindings']={r:[{'id':c['id'],'user_text_sha256':digest(c['user_text'].encode()),
            'expected_sha256':digest(json.dumps(c['expected'],sort_keys=True,separators=(',',':')).encode())}for c in v['cases']]
            for r,v in workload['repetitions'].items()}
        with tempfile.TemporaryDirectory()as folder:
            paths=[Path(folder)/'plan.json',Path(folder)/'workload.json']
            paths[0].write_text(json.dumps(plan));paths[1].write_text(json.dumps(workload))
            frozen_inputs(*paths)
            workload['repetitions']['3']['cases'][1]['user_text']+=' '
            paths[1].write_text(json.dumps(workload))
            with self.assertRaisesRegex(ValueError,'Frozen request'):frozen_inputs(*paths)
            del workload['repetitions']['3'];paths[1].write_text(json.dumps(workload))
            with self.assertRaisesRegex(ValueError,'Frozen request'):frozen_inputs(*paths)

    def test_kv_facts_read_the_effective_residency(self):
        log = ('strata generate: KV streaming: 20480 of 256584 cells per QSA layer in VRAM, the K/V in 3.03 GiB of pinned RAM\n'
               'strata generate: expert cache auto: 5.57 GiB free, 512 MiB reserved (+183 MiB for the draft head) -> 2990 slots\n'
               'Windows commit: 29.4 GiB left of a 95.8 GiB limit\nstrata serve: 280 MiB of VRAM free with everything loaded')
        self.assertEqual(kv_facts(log), {'kv_resident_cells': 20480, 'kv_total_cells': 256584, 'kv_pinned_gib': 3.03,
                                         'expert_slots': 2990, 'free_mib_loaded': 280, 'commit_left_gib': 29.4})
        self.assertIsNone(kv_facts('')['kv_resident_cells'])

    def test_load_facts_read_effective_ple_mode_and_large_pages(self):
        slow=('strata generate: loaded 39.97 GiB at 5.84 GiB/s\nexpert arena: large pages refused for 1 B\n'
              'strata generate: WARNING: --ple-io direct measures slow here (12850 rows/s, about 53 MB/s of random\n'
              'Windows commit: 14.2 GiB left of a 79.8 GiB limit (RAM + page file)\n')
        self.assertEqual(load_facts(slow),{'ple_probe_rows_per_s':12850,'ple_switched_to_mmap':False,'large_pages_refused':True,
                                           'commit_left_gib':14.2,'load_gib_per_s':5.84})
        fine=load_facts('strata generate: PLE direct read probe: 40210 rows/s (fine)\nexpert arena: large pages ok')
        self.assertEqual((fine['ple_probe_rows_per_s'],fine['large_pages_refused'],fine['commit_left_gib']),(40210,False,None))
        switched=load_facts('--ple-io direct measures slow here (9000 rows/s, about 37 MB/s of random 4 KiB reads): using --ple-io mmap instead')
        self.assertTrue(switched['ple_switched_to_mmap'])
        self.assertIsNone(load_facts('')['ple_probe_rows_per_s'])

    def test_disk_read_delta_keeps_unknown_process_reads_unknown(self):
        self.assertEqual(disk_read_delta({'system_read_bytes':10,'process_read_bytes':None},{'system_read_bytes':25,'process_read_bytes':7}),
                         {'system_read_bytes':15,'process_read_bytes':None})


class ApprovalTest(unittest.TestCase):
    def refused(self, authorization):
        with tempfile.TemporaryDirectory() as folder:
            plan, workload = Path(folder) / 'plan.json', Path(folder) / 'workload.json'
            plan.write_text(json.dumps({'authorization': authorization}))
            workload.write_text('{}')
            try:
                frozen_inputs(plan, workload)
            except ValueError as error:
                return 'not approved' in str(error)
            except KeyError:
                return False  # approval passed; the plan is otherwise incomplete
            return False

    def test_approved_decides_when_present_and_agree_only_when_absent(self):
        self.assertTrue(self.refused({'approved': False, 'user_response': 'agree'}))
        self.assertTrue(self.refused({}))
        self.assertTrue(self.refused({'user_response': 'maybe'}))
        self.assertFalse(self.refused({'approved': True}))
        self.assertFalse(self.refused({'user_response': 'agree'}))


class Qwen4CalibrationSupportTests(unittest.TestCase):
    def test_disk_reads_script_tracks_shape_engine_and_compiles(self):
        from tools.tuning import resource_calibration
        compile(resource_calibration.DISK_READS, 'DISK_READS', 'exec')
        self.assertIn('engine/strata.exe', resource_calibration.DISK_READS)
        self.assertNotIn('q4_lite', resource_calibration.DISK_READS)

    def test_run_accepts_none_profile_sha_for_qwen4(self):
        from unittest.mock import patch
        from tools.tuning import resource_calibration
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / 'out'
            plan = {
                'version': 1,
                'baseline': {'start_options': {'model': 'QWEN4_ULTRA'}},
                'default_profile_sha256_verified': None,
                'deployment_condition': {'id': 'q4-cond', 'model': 'QWEN4_ULTRA'},
            }
            seen_conditions = []
            class FakeHost:
                def __init__(self, condition=None):
                    seen_conditions.append(condition)
                    self.deployment = {'models': ['QWEN4_ULTRA']}
                def profile_sha256(self, model):
                    return None
                def metadata(self):
                    return {'models': ['QWEN4_ULTRA']}
                def verify_sources(self):
                    return {'source_sha_verified': True}
            with patch.object(resource_calibration, 'MeasurementHost', FakeHost), \
                 patch.object(resource_calibration, 'frozen_inputs', return_value=(plan, {})), \
                 patch.object(resource_calibration, 'experiment_schedule', return_value=[]):
                with self.assertRaisesRegex(RuntimeError, 'Default profile changed'):
                    plan['default_profile_sha256_verified'] = 'abc'
                    resource_calibration.run(Path(folder) / 'p.json', Path(folder) / 'w.json', Path(folder) / 'out-fail')
                plan['default_profile_sha256_verified'] = None
                result = resource_calibration.run(Path(folder) / 'p.json', Path(folder) / 'w.json', out)
            self.assertEqual(result['status'], 'all-approved-observations-closed-awaiting-main-inspection')
            self.assertEqual(seen_conditions, [{'id': 'q4-cond', 'model': 'QWEN4_ULTRA'}] * 2)

    def test_run_case_falls_back_to_strata_metrics_for_q4_lite(self):
        import hashlib, tempfile
        from pathlib import Path
        from tools.tuning.resource_calibration import ROOT, run_case

        startup_sha = hashlib.sha256((ROOT / 'config' / 'prompts' / 'startup-instructions.txt').read_bytes()).hexdigest()

        class Q4Controller:
            def __init__(self, folder):
                self.credential = folder / 'lease.json'
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def call(self, path, payload=None, timeout=None):
                if path == '/model/status':
                    return {'status': 'stopped'}
                if path == '/strata/metrics?requests=all':
                    return {
                        'engine': {'gen': 1},
                        'requests': [{
                            'id': 'req-1', 'gen': 1, 'prompt_tokens': 100, 'reused': 20, 'prompt_read': 80,
                            'output_tokens': 10, 'engine_generated': 12, 'prompt_ms': 40.0, 'decode_ms': 200.0,
                            'drafts_offered': 6, 'drafts_accepted': 4,
                        }],
                    }
                if path == '/strata/v1/chat/completions':
                    return {'choices': [{'finish_reason': 'stop', 'message': {'content': '[{"a":1}]'}}]}
                return {'status': 'stopped'}
            def start(self, **options):
                return {'status': 'running', 'model_pid': 1,
                        'native_health': {'max_context': 206584,
                                          'startup_instructions': {'path': 'config/prompts/startup-instructions.txt',
                                                                   'enabled': True, 'sha256': startup_sha}}}, 0.2
            def stop(self):
                return {'status': 'stopped'}

        class Q4Host:
            def __init__(self, installation):
                self.installation = installation
            def controller(self, folder):
                return Q4Controller(folder)
            def log_offset(self, model):
                return 0
            def log_bytes_since(self, model, offset):
                return b'[strata] 2026-12-06 00:00:00 engine started: strata-q4-lite.exe --serve --max-ctx 206584\n'

        plan = {
            'schema': 'conditions-v2',
            'baseline': {'start_options': {'model': 'QWEN4_ULTRA', 'engine_overrides': {'max-ctx': 206584}},
                         'request_options': {'chat': {}}},
            'prompt_binding': {'startup_sha256': startup_sha},
            'capture_each_request': True,
            'per_logical_request_work_seconds_limit': 10,
        }
        workload = {'cases': [{'id': 'c1', 'expected': [{'a': 1}], 'lenient': True, 'user_text': 'hi'}],
                    'schema_version': 3}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            row = run_case(Q4Host(root), plan, workload, {'label': 'r1', 'condition': 'loop-on', 'repetition': 1,
                                                          'overrides': {'max-ctx': 206584}}, root / 'out')
            self.assertTrue(row['pass'], row)
            self.assertEqual(row['token_source'], 'strata-metrics')
            self.assertEqual(row['tokens'], {'uncached_input': 80, 'cached_input': 20, 'output': 12})


if __name__=='__main__':unittest.main()
