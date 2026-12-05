"""Codex isolation permission profile and `-c` override generation for window tuning workloads."""
import json
from pathlib import Path

from tools.strata.native_cli_binding import CODEX_VENDOR
from tools.strata.providers import CREDENTIAL_PATTERNS, CREDENTIAL_VARIABLES

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / 'config/model-catalog.json'


def isolation(folder):
    """Native Codex permission profile: tool commands see only the system minimum, the Codex binary (the sandbox
    helper re-executes it) and this session's workspace (read only: window recall needs no files), never the
    workload, the project, CODEX_HOME or /tmp.  The provider key is kept out of the shell environment.
    Codex would otherwise add its own CODEX_HOME (the live rollout we analyse) as readable, so it is denied.
    Verified without a model by tools.tuning.sandbox_probe."""
    workspace = str((Path(folder) / 'workspace').resolve())
    return {'default_permissions': 'tuning_workspace',
            'permissions.tuning_workspace.filesystem': {
                ':minimal': 'read', str(CODEX_VENDOR): 'read',
                workspace: 'read',
                str((Path(folder) / 'codex-home').resolve()): 'none'},
            'shell_environment_policy.exclude': ['STRATA_*', 'CODEX_*', *CREDENTIAL_VARIABLES, *CREDENTIAL_PATTERNS],
            'shell_environment_policy.set': {'TMPDIR': workspace}}


def toml_value(value):
    """JSON already is TOML for strings, numbers, booleans and arrays; tables need TOML's inline form."""
    if isinstance(value, dict):
        return '{' + ', '.join(json.dumps(k) + ' = ' + toml_value(v) for k, v in value.items()) + '}'
    return json.dumps(value)


def codex_overrides(plan, spec, folder, base_url):
    """`-c` overrides for one Codex session; the compaction prompt is the project base plus the native supplement."""
    from src.model_process import model_slug
    from tools.metrics.prompt_policy import compaction_config
    from tools.strata.review_catalog import local_review_catalog
    slug = model_slug(plan['model'])
    catalog = local_review_catalog(CATALOG, folder / 'catalog.json', plan['model'], spec['context_window'])
    values = {'model': slug, 'model_provider': 'qwen_strata', 'model_catalog_json': str(catalog),
              'model_context_window': spec['context_window'],
              'model_auto_compact_token_limit': spec['threshold'], 'model_auto_compact_token_limit_scope': 'total',
              'model_reasoning_effort': plan['fixed_conditions']['effort'], 'web_search': 'disabled',
              'approval_policy': 'never', 'agents.enabled': False, 'features.memories': False,
              # Codex 0.162 otherwise clones the curated plugin marketplace (~105 MB git checkout) into every fresh
              # CODEX_HOME at startup; its instructions never reach the model (plugins_instructions stays false).
              'features.plugins': False,
              'model_providers.qwen_strata.name': 'Local Strata tuning workload',
              'model_providers.qwen_strata.base_url': base_url,
              'model_providers.qwen_strata.wire_api': 'responses',
              'model_providers.qwen_strata.env_key': 'STRATA_API_KEY',
              'model_providers.qwen_strata.requires_openai_auth': False,
              'model_providers.qwen_strata.supports_websockets': False,
              'model_providers.qwen_strata.request_max_retries': 0,
              'model_providers.qwen_strata.stream_max_retries': 0,
              **isolation(folder)}
    values = compaction_config(values, folder / 'prompt-policy')
    args = []
    for key, value in values.items():
        args += ['-c', key + '=' + toml_value(value)]
    return args
