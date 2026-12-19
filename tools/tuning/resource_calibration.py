"""Run an explicitly approved, frozen resource comparison through ownership APIs."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import time
import urllib.error

from tools.strata.engine_log import stop_and_capture_engine_log, log_offset
from tools.ops.measurement_host import MeasurementHost
from tools.metrics.prompt_policy import verify_loaded_startup
from tools.metrics.strata_tokens import engine_rates, parse_metrics_requests, parse_stream_timings, sum_engine_tokens, task_rates
from tools.strata.wsl_client import ROOT, save


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def classify_rows(value, expected, alternatives):
    """Per expected row: ok, missing, or the named alternative (e.g. same-label) whose row explains every wrong field.

    A row whose wrong fields no single alternative explains is 'other'; the plan decides what 'other' means per case.
    """
    rows=value if isinstance(value,list) else []
    out=[]
    for n,want in enumerate(expected):
        got=rows[n] if n<len(rows) else None
        if not isinstance(got,dict) or got.get('id')!=want.get('id'):out.append('missing');continue
        wrong=[k for k in want if k not in got or json.dumps(got[k])!=json.dumps(want[k])]
        if not wrong and set(got)==set(want):out.append('ok');continue
        named=next((name for name,table in alternatives.items() for alt in table[n]
                    if wrong and all(k in got and json.dumps(got[k])==json.dumps(alt[k]) for k in wrong)),None)
        out.append(named or 'other')
    return out


def lenient_rows(value):
    """Answers compared as written text: a bare number and its quoted form are the same answer (format, not memory)."""
    plain=lambda v:str(v).strip()if isinstance(v,(int,str))and not isinstance(v,bool)else v
    return [dict(r,a=plain(r['a']))if isinstance(r,dict)and 'a' in r else r for r in value]if isinstance(value,list)else value


def inspect_reply(response, expected, alternatives=None, lenient=False):
    """Distinguish incomplete delivery from a complete but wrong answer."""
    choice=response['choices'][0];message=choice['message'];text=message.get('content') or ''
    strict_json=True
    try:value=json.loads(text)
    except (ValueError,TypeError):
        value=None;strict_json=False
        # Recognize an already delivered array inside framing text, without
        # converting a format failure into another attempt at a better answer.
        decoder=json.JSONDecoder()
        for match in re.finditer(r'[\[{]',text):
            try:candidate,_=decoder.raw_decode(text[match.start():])
            except ValueError:continue
            if isinstance(candidate,list) and len(candidate)>=len(expected):value=candidate;break
    if lenient:value=lenient_rows(value)
    refusal=bool(message.get('refusal'))
    complete=isinstance(value,list) and len(value)>=len(expected)
    # A complete wrapped array is a format failure, not permission to ask for a better answer.
    if isinstance(value,dict):complete=any(isinstance(v,list) and len(v)>=len(expected) for v in value.values())
    canonical=lambda v:json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False)
    result={'complete':complete,'pass':strict_json and complete and canonical(value)==canonical(expected),
            'refusal':refusal,'finish_reason':choice.get('finish_reason'),
            'output_rows':len(value) if isinstance(value,list) else None,'text':text}
    if alternatives is not None:
        result['row_classes']=classify_rows(value,expected,alternatives)
        if len(value or [])!=len(expected) and isinstance(value,list):result['extra_rows']=len(value)-len(expected)
    return result


def job_cases(workload,job):
    """The cases one instance runs: its own repetition (keyed by label, else by number) or the shared list."""
    if 'repetitions' not in workload:return workload['cases']
    reps=workload['repetitions']
    key=job['label'] if job['label'] in reps else str(job['repetition'])
    if key not in reps:raise ValueError('Frozen request changed: repetition '+key+' is missing')
    return reps[key]['cases']


def case_text(workload,key,case):
    """User text of a case: its own, or the repetition's (else the workload's) shared prefix plus its question."""
    rep=workload.get('repetitions',{}).get(key,{})
    return case.get('user_text',rep.get('shared_prefix',workload.get('shared_prefix',''))+case.get('question',''))


def frozen_inputs(plan_path,workload_path):
    plan=json.loads(Path(plan_path).read_text());workload=json.loads(Path(workload_path).read_text())
    authorization=plan.get('authorization') or {}
    # `approved` decides when present (an explicit false is never overridden by a response); the older plans that have no
    # `approved` field are approved only by user_response == 'agree'.
    approved=authorization['approved']is True if 'approved' in authorization else authorization.get('user_response')=='agree'
    if not approved:
        raise ValueError('This exact resource work is not approved')
    if authorization.get('paused_by_user'):
        raise ValueError('This exact resource work is not approved and resumed')
    if not isinstance(plan.get('baseline',{}).get('start_options',{}).get('model'),str):
        raise ValueError('The plan baseline names its model explicitly')
    schedule=experiment_schedule(plan)
    if len(schedule)!=plan['model_instances'] or sum(0 if plan.get('probe_only')else len(job_cases(workload,j))for j in schedule)!=plan['logical_requests']:
        raise ValueError('Requested execution count differs from the approved work')
    for path,sha in plan['source_sha256'].items():
        if digest((ROOT/path).read_bytes())!=sha:raise ValueError('Frozen source changed: '+path)
    if 'file_sha256' in plan['workload'] and digest(Path(workload_path).read_bytes())!=plan['workload']['file_sha256']:
        raise ValueError('Frozen workload file changed')
    if 'repetitions' in workload:
        # Per-repetition text: bind every repetition's cases; a missing or extra repetition is a changed input.
        bound=plan['workload']['case_bindings']
        if set(workload['repetitions'])!=set(bound):raise ValueError('Frozen request changed')
        pairs=[(r,case,binding)for r in bound for case,binding in zip(workload['repetitions'][r]['cases'],bound[r],strict=True)]
    else:pairs=[(None,case,binding)for case,binding in zip(workload['cases'],plan['workload']['case_bindings'],strict=True)]
    for key,case,binding in pairs:
        text=case_text(workload,key,case)
        if case['id']!=binding['id'] or digest(text.encode())!=binding['user_text_sha256']:
            raise ValueError('Frozen request changed')
        if digest(json.dumps(case['expected'],sort_keys=True,separators=(',',':')).encode())!=binding['expected_sha256']:
            raise ValueError('Frozen expected values changed')
        if ('alternatives' in case or 'alternatives_sha256' in binding) and digest(json.dumps(
                case.get('alternatives'),sort_keys=True,separators=(',',':')).encode())!=binding.get('alternatives_sha256'):
            raise ValueError('Frozen alternative rows changed')
    return plan,workload


def experiment_schedule(plan):
    """Admit only the concrete resource comparisons selected in this project."""
    dimension=plan['candidate_dimension']
    if plan.get('schema')=='conditions-v2':
        # Each condition names its own engine overrides (null drops a template flag) and environment.
        conditions={c['id']:c for c in plan['conditions']}
        # A context-length validation runs the deployed default alone; comparisons need two or more conditions.
        if len(conditions)<(1 if dimension=='context-length' else 2) or len(conditions)!=len(plan['conditions']):
            raise ValueError('Unapproved conditions')
        for c in conditions.values():
            if set(c)-{'id','overrides','environment'} or not c.get('overrides') and not c.get('environment'):
                raise ValueError('Condition must change an engine override or environment value')
        jobs=[{'label':f"{j['condition']}-r{j['repetition']}",'condition':j['condition'],'repetition':j['repetition'],
               'overrides':dict(conditions[j['condition']].get('overrides',{})),
               'environment':dict(conditions[j['condition']].get('environment',{}))}for j in plan['schedule']]
        repetitions=range(1,plan.get('repetitions_per_condition',3)+1)
        expected={(c,r)for c in conditions for r in repetitions}
        if len(jobs)!=len(expected) or {(j['condition'],j['repetition'])for j in jobs}!=expected:
            raise ValueError('Duplicate, missing or extra resource observation')
        return jobs
    if dimension=='pool-affinity':
        if plan['conditions']!=['auto','all'] or plan['pool_workers']!=23:
            raise ValueError('Unapproved affinity conditions')
        jobs=[{'label':label,'condition':'auto'if label.startswith('auto')else'all',
               'repetition':int(label[-1]),'overrides':{'pool-affinity':'auto'if label.startswith('auto')else'all'}}
              for label in plan['schedule']]
    elif dimension=='pool-workers':
        if plan['conditions']!=[23,15,12] or plan['fixed_pool_affinity']!='all':
            raise ValueError('Unapproved worker conditions')
        jobs=[{'label':f"workers{j['workers']}-r{j['repetition']}",
               'condition':j['workers'],'repetition':j['repetition'],
               'overrides':{'pool-affinity':'all','pool-workers':j['workers']}}
              for j in plan['schedule']]
    elif dimension=='ple-io':
        if plan['conditions']!=['direct','mmap'] or plan['fixed_pool_affinity']!='all' or plan['pool_workers']!=23:
            raise ValueError('Unapproved PLE conditions')
        jobs=[{'label':f"{j['mode']}-r{j['repetition']}",
               'condition':j['mode'],'repetition':j['repetition'],
               'overrides':{'pool-affinity':'all','pool-workers':23,'ple-io':j['mode']}}
              for j in plan['schedule']]
    elif dimension=='prefill':
        if plan['conditions']!=[8192,16384] or plan['fixed_pool_affinity']!='all' or plan['pool_workers']!=23:
            raise ValueError('Unapproved prefill conditions')
        jobs=[{'label':f"prefill{j['tokens']}-r{j['repetition']}",
               'condition':j['tokens'],'repetition':j['repetition'],
               'overrides':{'pool-affinity':'all','pool-workers':23,'prefill':j['tokens']}}
              for j in plan['schedule']]
    elif dimension=='STRATA_PREFILL_CPU_SHARE':
        conditions=plan['conditions']
        if [(c['id'],c['engine_environment_value'],c['repeats'])for c in conditions]!=[('off',0,3),('on','auto',3)]:
            raise ValueError('Unapproved CPU-prefill-share conditions')
        values={c['id']:c['engine_environment_value']for c in conditions}
        jobs=[{'label':f"cpu-{j['condition']}-r{j['repetition']}", 'condition':j['condition'],
               'repetition':j['repetition'],'overrides':{},
               'environment':{'STRATA_PREFILL_CPU_SHARE':values[j['condition']]}}for j in plan['schedule']]
    elif dimension=='vram-reserve-mib':
        if plan['conditions']!=[1024,768,512] or plan['fixed_pool_affinity']!='all' or plan['pool_workers']!=23:
            raise ValueError('Unapproved VRAM reserve conditions')
        jobs=[{'label':f"reserve{j['reserve']}-r{j['repetition']}",'condition':j['reserve'],'repetition':j['repetition'],
               'overrides':{'pool-affinity':'all','pool-workers':23,'vram-reserve-mib':j['reserve']}}
              for j in plan['schedule']]
    else:raise ValueError('Unapproved resource dimension')
    conditions=[c['id']for c in plan['conditions']]if dimension=='STRATA_PREFILL_CPU_SHARE'else plan['conditions']
    expected={(c,r)for c in conditions for r in [1,2,3]}
    if len(jobs)!=len(expected) or {(j['condition'],j['repetition'])for j in jobs}!=expected:
        raise ValueError('Duplicate, missing or extra resource observation')
    return jobs


def load_facts(log):
    """Effective load-time facts the engine prints: PLE direct probe, large pages, commit headroom, load rate."""
    last=lambda pattern:(re.findall(pattern,log)or[None])[-1]
    probe=last(r'(?:PLE direct read probe: |--ple-io direct measures slow here \()(\d+) rows/s')
    commit=last(r'Windows commit: ([\d.]+) GiB left')
    rate=last(r'loaded [\d.]+ GiB at ([\d.]+) GiB/s')
    refused=last(r'large pages (refused)')
    return {'ple_probe_rows_per_s':int(probe)if probe else None,
            'ple_switched_to_mmap':'using --ple-io mmap instead' in log,
            'large_pages_refused':refused is not None,
            'commit_left_gib':float(commit)if commit else None,
            'load_gib_per_s':float(rate)if rate else None}


def kv_facts(log):
    """Effective KV residency and the memory it leaves: resident/total cells, pinned K/V, expert slots, commit."""
    last=lambda pattern:(re.findall(pattern,log)or[None])[-1]
    kv=last(r'KV streaming: (\d+) of (\d+) cells per QSA layer in VRAM, the K/V in ([\d.]+) GiB of pinned RAM')
    slots=last(r'expert cache auto: .*?-> (\d+) slots')
    free=last(r'(\d+) MiB of VRAM free with everything loaded')
    commit=last(r'Windows commit: ([\d.]+) GiB left')
    return {'kv_resident_cells':int(kv[0])if kv else None,'kv_total_cells':int(kv[1])if kv else None,
            'kv_pinned_gib':float(kv[2])if kv else None,'expert_slots':int(slots)if slots else None,
            'free_mib_loaded':int(free)if free else None,'commit_left_gib':float(commit)if commit else None}


DISK_READS='''import json,sys,os
from pathlib import Path
import psutil
expected={os.path.normcase(str(Path(sys.argv[1])/'runtime/Strata/engine/strata.exe'))}
disks=psutil.disk_io_counters(perdisk=True)
process=None
for p in psutil.process_iter(['pid','exe']):
 if os.path.normcase(p.info['exe'] or '') in expected:
  try:process=p.io_counters().read_bytes
  except psutil.Error:pass
print(json.dumps({'system_read_bytes':sum(d.read_bytes for d in disks.values()),'process_read_bytes':process}))
'''


def disk_reads(host):
    """Physical disk reads (all disks: includes mapped-file paging) and the engine's own file reads."""
    return host._remote(DISK_READS,(str(host.windows_root),))


def disk_read_delta(before,after):
    known=lambda k:before.get(k)is not None and after.get(k)is not None
    return {k:after[k]-before[k]if known(k)else None for k in('system_read_bytes','process_read_bytes')}


def logical_request(owner,body,expected,folder,limit,alternatives=None,lenient=False):
    folder.mkdir();started=time.monotonic();row={'started_at':time.time(),'calls':0,'pass':False,'complete':False}
    body=copy.deepcopy(body)
    while time.monotonic()-started<limit:
        remaining=limit-(time.monotonic()-started)
        row['calls']+=1;save(folder/f'request-{row["calls"]}.json',body)
        try:
            if body.get('stream'):
                from tools.metrics.streamed_chat import request
                reply,timing=request(owner,body,folder,row['calls'],remaining)
                row.setdefault('stream_timings',[]).append(timing)
            else:reply=owner.call('/strata/v1/chat/completions',body,timeout=remaining)
        except (TimeoutError,urllib.error.URLError) as error:
            if isinstance(error,TimeoutError) or isinstance(getattr(error,'reason',None),TimeoutError):
                row['timeout']=True;break
            raise
        save(folder/f'response-{row["calls"]}.json',reply)
        inspection=inspect_reply(reply,expected,alternatives,lenient);save(folder/f'inspection-{row["calls"]}.json',{k:v for k,v in inspection.items()if k!='text'})
        row.update({k:v for k,v in inspection.items()if k!='text'})
        if inspection['complete'] or inspection['refusal']:break
        # Normal early completion without the assigned delivery: same source/history and remaining work budget.
        message=reply['choices'][0]['message']
        prior={'role':'assistant','content':inspection['text']}
        if message.get('reasoning_content'):prior['reasoning_content']=message['reasoning_content']
        body['messages'].extend([prior,{'role':'user','content':
            'Continue the same assigned task from the existing source and history. The complete requested JSON array has not been delivered. Return the complete array; do not restart the task or change the source.'}])
    row['ended_at']=time.time();row['work_seconds']=time.monotonic()-started
    if not row['complete'] and not row.get('refusal'):row['deadline_reached']=True
    save(folder/'result.json',row);return row


def _capture_metrics(owner):
    """Best-effort GET /strata/metrics snapshot before stop; returns None on mocks/404."""
    try:
        snap = owner.call('/strata/metrics?requests=all', None)
    except urllib.error.HTTPError:
        return None
    return snap if isinstance(snap, dict) and isinstance(snap.get('requests'), list) else None


def _new_metrics_requests(snap, seen_ids):
    """Extract newly finished requests in chronological order for the current engine gen."""
    if not snap:
        return []
    gen = (snap.get('engine') or {}).get('gen')
    fresh = []
    for item in reversed(snap['requests']):
        if not isinstance(item, dict):
            continue
        if gen is not None and item.get('gen') is not None and item['gen'] != gen:
            continue
        rid = item.get('id')
        key = rid if rid is not None else (item.get('time'), item.get('prompt_tokens'), item.get('decode_ms'))
        if key in seen_ids:
            continue
        seen_ids.add(key)
        fresh.append(item)
    return fresh


def run_case(host,plan,workload,job,folder):
    folder.mkdir();options=copy.deepcopy(plan['baseline']['start_options']);model=options['model']
    options['engine_overrides'].update(job['overrides']);label=job['label'];condition=job['condition']
    options.setdefault('engine_environment',{}).update(job.get('environment',{}))
    row={'label':label,'condition':condition,'repetition':job['repetition'],'started_at':time.time(),'requests':[],
         'driver_sha256':digest(Path(__file__).read_bytes()),'pass':False,'ownership_returned':False}
    save(folder/'start-options.json',options)
    owner=host.controller(folder/'controller');offset=None;stopped=None;telemetry=None
    try:
        row['stage']='acquire'
        with owner:
            row['stage']='run'
            if owner.call('/model/status')['status']!='stopped':raise RuntimeError('Model was not stopped')
            offset=log_offset(host.installation,model,host);save(folder/'engine-offset.json',{'offset':offset})
            try:
                status,row['load_seconds']=owner.start(**options);health=status['native_health'];startup=health['startup_instructions']
                save(folder/'start-status.json',{'status':status['status'],'max_context':health.get('max_context'),
                    'model_pid':status.get('model_pid'),'startup_instructions':startup})
                from tools.ops.deployment_source import published_tier
                expected_ctx=options.get('context_window')
                if expected_ctx is None:
                    expected_ctx=options['engine_overrides'].get('max-context',options['engine_overrides'].get('max-ctx'))
                if expected_ctx is None:
                    expected_ctx=published_tier(model)['context_window']
                if health.get('max_context')!=int(expected_ctx):
                    raise RuntimeError('Actual capacity or startup policy differs')
                verify_loaded_startup(startup,plan['prompt_binding']['startup_sha256'])
                if job.get('environment'):
                    binding=host.engine_environment(job['environment'])
                    save(folder/'effective-engine-environment.json',binding)
                    expected={k:None if v is None else str(v)for k,v in job['environment'].items()}
                    actual=binding[0]['environment']if len(binding)==1 else None
                    if (actual is None and len(binding)==1 and binding[0].get('unreadable')
                            and isinstance(health.get('engine_environment'),dict)
                            and all(k in health['engine_environment']for k in job['environment'])):
                        actual={k:health['engine_environment'][k]for k in job['environment']}
                        save(folder/'effective-engine-environment.json',[{'pid':binding[0]['pid'],'environment':actual,'source':'native_health'}])
                    if actual!=expected:
                        raise RuntimeError('Effective engine environment differs from selected condition')
                log_text=None
                def load_log():
                    nonlocal log_text
                    if log_text is None:
                        log_text=host.log_bytes_since(model,offset).decode(errors='replace')
                    return log_text
                if plan.get('schema')=='conditions-v2':
                    from src.model_process import BOOL_FLAGS
                    started=re.findall(r'engine started: (.*)',load_log())
                    args=started[-1].split() if started else []
                    effective={k:(('--'+k in args)if k in BOOL_FLAGS else(args[args.index('--'+k)+1]if '--'+k in args else None))for k in options['engine_overrides']}
                    save(folder/'effective-engine-args.json',effective);row['effective_args']=effective
                    if any(k in BOOL_FLAGS and type(v) is not bool for k,v in options['engine_overrides'].items()):
                        raise ValueError('Boolean engine override requires a boolean value')
                    if not started or any(effective[k]!=(v if k in BOOL_FLAGS else(None if v is None else str(v)))for k,v in options['engine_overrides'].items()):
                        raise RuntimeError('Effective engine arguments differ from selected condition')
                if 'vram-reserve-mib' in job['overrides']:
                    loaded=load_log()
                    cache=re.search(r'expert cache auto: ([\d.]+) GiB free, (\d+) MiB reserved.*?-> (\d+) slots',loaded)
                    after=re.search(r'(\d+) MiB of VRAM free with everything loaded',loaded)
                    effective={'free_gib_before_cache':float(cache[1])if cache else None,'reserve_mib':int(cache[2])if cache else None,
                               'cache_slots':int(cache[3])if cache else None,'free_mib_loaded':int(after[1])if after else None}
                    save(folder/'effective-vram.json',effective);row['effective_vram']=effective
                    if effective['reserve_mib']!=job['overrides']['vram-reserve-mib']:
                        raise RuntimeError('Effective VRAM reserve differs from selected condition')
                if plan.get('record_kv_facts'):
                    facts=kv_facts(load_log())
                    save(folder/'kv-facts.json',facts);row['kv_facts']=facts
                    if 'kv-resident' in options['engine_overrides'] and facts['kv_resident_cells']!=int(options['engine_overrides']['kv-resident']):
                        raise RuntimeError('Effective KV residency differs from selected condition')
                if plan.get('record_load_facts'):
                    facts=load_facts(load_log())
                    save(folder/'load-facts.json',facts);row['load_facts']=facts
                    if options['engine_overrides'].get('ple-io')=='direct' and (facts['ple_probe_rows_per_s'] is None or facts['ple_switched_to_mmap']):
                        raise RuntimeError('Direct PLE reads were not in effect')
                    if options['engine_overrides'].get('ple-io')=='mmap' and facts['ple_probe_rows_per_s'] is not None:
                        raise RuntimeError('Mapped PLE reads were not in effect')
                (folder/'startup-instructions.txt').write_bytes((ROOT/'config/prompts/startup-instructions.txt').read_bytes())
                from tools.metrics.prompt_policy import compaction_config
                compaction_config({},folder/'prompt-binding')
                if plan.get('telemetry',{}).get('interval_seconds')==1:
                    from tools.metrics.host_telemetry import start
                    max_seconds=plan['telemetry'].get('max_seconds')
                    telemetry=start(host,folder) if max_seconds is None else start(host,folder,max_seconds=max_seconds)
                cases=job_cases(workload,job);text_key=job['label']if job['label']in workload.get('repetitions',{})else str(job['repetition'])
                seen_metrics_ids=set();instance_metrics=[];last_metrics_snap=None
                for number,case in enumerate([]if plan.get('probe_only')else cases,1):
                    body=copy.deepcopy(plan['baseline']['request_options']['chat'])
                    body['messages']=[{'role':'user','content':case_text(workload,text_key,case)}]
                    if plan.get('stream_chat'):body['stream']=True
                    request_offset=log_offset(host.installation,model,host)
                    if plan.get('disk_io'):before=disk_reads(host)
                    save(folder/f'request-{number}-engine-offset.json',{'offset':request_offset})
                    print(json.dumps({'instance':label,'request':case['id'],'event':'started'}),flush=True)
                    result=logical_request(owner,body,case['expected'],folder/f'request-{number}',plan['per_logical_request_work_seconds_limit'],
                                           case.get('alternatives'),case.get('lenient',False))
                    if plan.get('disk_io'):result['disk_reads']=disk_read_delta(before,disk_reads(host))
                    snap=_capture_metrics(owner)
                    if snap is not None:last_metrics_snap=snap
                    req_metrics=_new_metrics_requests(snap,seen_metrics_ids)
                    if req_metrics:
                        result['metrics_requests']=req_metrics
                        instance_metrics.extend(req_metrics)
                    row['requests'].append(dict(result,id=case['id']));save(folder/'partial.json',row)
                    if plan.get('capture_each_request'):
                        from tools.strata.engine_log import capture_engine_log
                        detail=folder/f'request-{number}';st,tk=capture_engine_log(host.installation,model,request_offset,detail,host)
                        if not st:
                            st=parse_metrics_requests(req_metrics) if req_metrics else parse_stream_timings(result.get('stream_timings'))
                            tk=sum_engine_tokens(st)
                        if req_metrics:save(detail/'metrics-requests.json',req_metrics)
                        save(detail/'engine-stages.json',st);save(detail/'engine-counts.json',tk)
                    print(json.dumps({'instance':label,'request':case['id'],'event':'closed','pass':result['pass'],
                                      'work_seconds':result['work_seconds'],'actual_calls':result['calls']}),flush=True)
                    if result.get('timeout') or result.get('deadline_reached'):
                        row['remaining_requests_not_executed']='Work deadline; stop/cancel before issuing more work';break
                if last_metrics_snap is not None:save(folder/'metrics-snapshot.json',last_metrics_snap)
            finally:
                # Includes counters flushed by the stop/cancellation; never snapshot before stop.
                stopped,stages,tokens=stop_and_capture_engine_log(owner,host.installation,model,offset,folder,host)
                save(folder/'stop.json',stopped)
                try:
                    if not stages:
                        if instance_metrics:
                            stages=parse_metrics_requests(instance_metrics);row['token_source']='strata-metrics'
                        else:
                            timings=[t for r in row['requests'] for t in r.get('stream_timings',[])]
                            stages=parse_stream_timings(timings)
                            if stages:row['token_source']='stream-timings'
                        tokens=sum_engine_tokens(stages)
                    work=sum(r['work_seconds']for r in row['requests']);row.update(tokens=tokens,internal_stages=len(stages),
                        review_work_seconds=work,frontend_requests=sum(r['calls']for r in row['requests']),
                        engine_log_sha256=digest((folder/'engine-request-log.txt').read_bytes()),
                        **engine_rates(stages),**task_rates(tokens,work))
                    save(folder/'engine-stages.json',stages)
                finally:
                    if telemetry:
                        from tools.metrics.host_telemetry import finish
                        row['telemetry']=finish(host,telemetry,folder)
        row['ownership_returned']=True
        row['pass']=(row.get('load_facts')is not None if plan.get('probe_only')else
                     len(row['requests'])==len(cases) and (workload.get('schema_version')==3 or all(r['pass']for r in row['requests'])) and row['tokens'] is not None)
        row['status']='closed-valid-observation'
    except Exception as error:
        row['error_type']=type(error).__name__;row['status']='infrastructure-error-needs-impact-assessment'
        if row['stage']=='acquire' and getattr(error,'code',None)==409:row['status']='lease-held-by-another-caller'
        # Never print credential-bearing transport errors. Preserve the lease file on unconfirmed cleanup.
        row['ownership_returned']=not owner.credential.exists()
    row['ended_at']=time.time();save(folder/'result.json',row);return row


def wait_for_free_lease(host,progress,progress_path,poll=30):
    """Never preempt: wait while another caller holds the lease (instances return it between each other)."""
    from tools.ops.controller_client import Controller
    probe=Controller(host.installation,progress_path.parent/'lease-probe',base_url=host.deployment['frontend_url'])
    while probe.call('/health',timeout=60)['lease']!='free':
        if progress.get('status')!='waiting-for-lease':
            progress['status']='waiting-for-lease';progress['waiting_since']=time.time();save(progress_path,progress)
        time.sleep(poll)
    progress.pop('waiting_since',None)


def run(plan_path,workload_path,out,resume=False):
    plan,workload=frozen_inputs(plan_path,workload_path);out=Path(out);out.mkdir(parents=True,exist_ok=resume)
    progress_path=out/'progress.json'
    progress=json.loads(progress_path.read_text())if resume else{'status':'running','started_at':time.time(),'rows':[],'attempts':[]}
    host=MeasurementHost(condition=plan.get('deployment_condition'));save(out/'source-verification.json',host.verify_sources())
    if host.profile_sha256(plan['baseline']['start_options']['model'])!=plan.get('default_profile_sha256_verified'):raise RuntimeError('Default profile changed')
    for job in experiment_schedule(plan):
        label=job['label']
        if any(r['label']==label and r['status']=='closed-valid-observation'for r in progress['rows']):continue
        while True:
            attempts=sum(r['label']==label for r in progress['attempts'])+1;folder=out/f'{label}-attempt-{attempts}'
            wait_for_free_lease(host,progress,progress_path)
            progress['active_instance']=label;progress['status']='running';save(progress_path,progress)
            row=run_case(host,plan,workload,job,folder);row['attempt_directory']=folder.name
            if row['status']!='lease-held-by-another-caller':break
            # Taken between our health check and acquire: nothing ran; wait again without counting an observation.
            progress.setdefault('lease_waits',[]).append({'label':label,'directory':folder.name,'at':time.time()})
        progress['attempts'].append(row)
        if row['status']=='closed-valid-observation':progress['rows'].append(row)
        else:
            progress['status']='stopped-for-impact-assessment';save(progress_path,progress);return progress
        progress.pop('active_instance',None);save(progress_path,progress)
    progress.update(status='all-approved-observations-closed-awaiting-main-inspection',finished_at=time.time());save(progress_path,progress)
    return progress


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--plan',type=Path,required=True);p.add_argument('--workload',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--resume',action='store_true');a=p.parse_args()
    result=run(a.plan,a.workload,a.out,a.resume);print(json.dumps({'status':result['status'],'closed_instances':len(result['rows'])}),flush=True)
