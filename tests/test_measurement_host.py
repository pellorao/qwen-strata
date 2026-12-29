import copy
import json
from pathlib import Path, PureWindowsPath
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.strata.engine_log import capture_engine_log, log_offset
from tools.ops.measurement_host import MeasurementHost, host_selection


class MeasurementHostTests(unittest.TestCase):
    def remote(self):
        host=MeasurementHost.__new__(MeasurementHost)
        host.windows_root=PureWindowsPath('C:/strata')
        host.installation=Path('/mnt/c/strata')
        host.deployment={'hardware':{'vram_gib':12},'engine_overrides':{'prefill':8192},'models':['IQ3_XXS'],
                         'frontend_url':'http://192.168.0.4:8000'}
        return host

    def test_the_installation_is_measured(self):
        deployment={'installation_root':'C:\\strata'}
        with patch('tools.ops.measurement_host.load_host',return_value=deployment) as load,\
                patch('tools.ops.measurement_host.local_path',return_value=Path('/mnt/c/strata')):
            host=MeasurementHost()
        load.assert_called_once_with(condition=None)
        self.assertEqual(host.installation,Path('/mnt/c/strata'))

    def test_controller_uses_private_frontend_url_and_metadata_omits_it(self):
        host=self.remote()
        with patch('tools.ops.measurement_host.Controller') as controller:
            host.controller(Path('/tmp/measurement-test'))
        self.assertEqual(controller.call_args.kwargs['base_url'],'http://192.168.0.4:8000')
        self.assertNotIn('192.168.0.4',json.dumps(host.metadata()))

    def test_host_selection_freezes_hardware_without_mutating_approved_source(self):
        source={'engine_overrides':{'prefill':16384,'spec-min-p':.7},'sampling':{'temperature':0}}
        before=copy.deepcopy(source)
        with patch('tools.ops.measurement_host.load_host',return_value=self.remote().deployment):
            result=host_selection(source)
        self.assertEqual(source,before)
        self.assertEqual(result['engine_overrides'],{'prefill':8192,'spec-min-p':.7})
        self.assertEqual(result['sampling'],source['sampling'])
        with patch('tools.ops.measurement_host.load_host',return_value=self.remote().deployment):
            owned=host_selection({'model_owner':'arw','engine_overrides':{}})
        self.assertEqual(owned['engine_overrides'],{})  # ARW starts the model with installation defaults

    def test_target_configuration_is_verified_not_used_as_source(self):
        host=self.remote()
        expected={'args':['--prefill','8192'],'log':'C:/strata/logs/q2.log'}
        with patch('tools.ops.measurement_host.model_configuration',return_value=expected),patch.object(host,'read_deployed_bytes',return_value=json.dumps({**expected,'args':['--prefill','16384']}).encode()),self.assertRaisesRegex(RuntimeError,'differs'):
            host.configuration('Q2_0')

    def test_private_paths_cannot_be_read_via_public_deployment_reader(self):
        host=self.remote()
        # the prebuilt of an installed but unserved model is not a deployment file either
        for relative in ('.state/ownership.json','installation.private.toml','config/q2_0-prebuilt.json'):
            with self.assertRaises(ValueError):
                host.read_deployed_bytes(relative)

    def test_sources_check_fails_while_an_unserved_prebuilt_remains(self):
        host=self.remote();host.condition=None
        with tempfile.TemporaryDirectory() as directory:
            host.installation=Path(directory)
            with patch('tools.ops.measurement_host.source_bytes',return_value=b'x'):
                from tools.ops.deploy import deployment_files
                for target in deployment_files(host.deployment):
                    (host.installation/target).parent.mkdir(parents=True,exist_ok=True);(host.installation/target).write_bytes(b'x')
                self.assertTrue(host.verify_sources()['source_sha_verified'])
                (host.installation/'config/q2_0-prebuilt.json').write_bytes(b'{}')
                with self.assertRaisesRegex(RuntimeError,'unserved-model files: config/q2_0-prebuilt.json'):
                    host.verify_sources()

    def test_log_access_reads_only_bytes_after_offset(self):
        host=self.remote()
        with tempfile.TemporaryDirectory() as directory:
            log=Path(directory)/'q2.log';log.write_bytes(b'before|after')
            with patch.object(host,'log_path',return_value=log):
                self.assertEqual(host.log_offset('Q2_0'),12)
                self.assertEqual(host.log_bytes_since('Q2_0',7),b'after')
                with self.assertRaisesRegex(RuntimeError,'shrank'):host.log_bytes_since('Q2_0',13)
        with self.assertRaises(ValueError):host.log_bytes_since('Q2_0',-1)

    def test_driver_uses_host_internal_tokens_and_phase_times(self):
        host=self.remote()
        raw=b'strata serve: prompt 150 tokens = 30 reused + 120 read in 10 ms, 7 generated in 3 ms\n'
        with tempfile.TemporaryDirectory() as directory,patch.object(host,'log_offset',return_value=37),patch.object(host,'log_bytes_since',return_value=raw) as read:
            self.assertEqual(log_offset(host.installation,'Q2_0',host),37)
            stages,tokens=capture_engine_log(host.installation,'Q2_0',37,Path(directory),host)
            self.assertEqual(tokens,{'uncached_input':120,'cached_input':30,'output':7})
            self.assertEqual(stages[0]['prompt_ms'],10)
            self.assertEqual((Path(directory)/'engine-request-log.txt').read_bytes(),raw)
            read.assert_called_once_with('Q2_0',37)


    def test_preflight_reports_a_resident_model_instead_of_assuming_stopped(self):
        from tools.ops import measurement_host
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory)/'preflight'
            class Host:
                def __init__(self,*a,**k):self.deployment={'models':[]}
                def verify_sources(self):return {'files':[]}
                def controller(self,folder):
                    class C:
                        def call(self,path,timeout):return {'lease':'free','model':'qwen3.8-flash-next-iq3_xxs'}
                    return C()
            with patch.object(measurement_host,'MeasurementHost',Host),\
                 patch('sys.argv',['measurement_host','--out',str(out)]),\
                 patch('builtins.print'):
                measurement_host.main()
            receipt=json.loads((out/'preflight.json').read_text())
        self.assertEqual(receipt['resident_model'],'qwen3.8-flash-next-iq3_xxs')
        self.assertNotIn('model_started',receipt)

    def test_profile_sha256_requires_expert_profile_and_engine_parts_only_strata_exe(self):
        from src.model_process import ENGINE_EXE_PARTS
        self.assertEqual(ENGINE_EXE_PARTS, ('engine/strata.exe',))
        host = self.remote()
        with patch.object(host, 'configuration', return_value={'args': ['--model', 'u.strata', '--max-context', '206584']}):
            with self.assertRaises(ValueError):
                host.profile_sha256('IQ3_XXS')

    def test_local_path_uses_wsl_path_without_subprocess(self):
        from tools.ops.measurement_host import local_path
        with patch('tools.ops.measurement_host.subprocess.check_output', side_effect=AssertionError('no subprocess')):
            self.assertEqual(local_path(r'C:\strata'), Path('/mnt/c/strata'))

if __name__=='__main__':unittest.main()
