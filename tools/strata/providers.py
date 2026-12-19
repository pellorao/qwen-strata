"""Reviewer model providers: the local Strata service, or an API provider reached directly by Codex.

A selection without a ``provider`` entry is the Strata path and keeps its existing settings byte for byte.
An API provider takes no lease and has no engine log: tokens come from API usage.

Two credential modes:
- ``env_key`` (DeepSeek; OpenAI only when a plan asks for an API key): Codex reads the key from a variable through
  its own ``env_key``; the variable is never written anywhere by this project.
- ``chatgpt`` (OpenAI, the default since the user chose the ChatGPT plan, 2026-10-19): the user logs in once in the
  CODEX_HOME named by ``auth_home`` (the default ~/.codex, user 2026-10-19); every run gets a fresh CODEX_HOME holding only a symbolic link to that
  login file. Codex's built-in ``openai`` provider is used unchanged. The project never opens the file.
"""
import os
from pathlib import Path
import re

STRATA_KEY = 'STRATA_API_KEY'
CHATGPT_UPSTREAM = 'https://chatgpt.com/backend-api/codex'
# Default credential variables. The isolated Codex environment drops every CODEX_* and OPENAI_* variable
# (ARW's native session setup), so a key under those prefixes would never reach Codex.
# DeepSeek reads the name the user set in the WSL login environment (user 2026-10-19).
API_PROVIDERS = {'openai': {'name': 'OpenAI', 'auth': 'chatgpt', 'env_key': 'BENCHMARK_OPENAI_API_KEY'},
                 'deepseek': {'name': 'DeepSeek', 'auth': 'env_key', 'env_key': 'DEEPSEEK_API_KEY'}}
AUTH_MODES = {'openai': ('chatgpt', 'env_key'), 'deepseek': ('env_key',)}
SERVICE_TIERS = ('default', 'flex', 'priority')
WEB_SEARCH_MODES = ('disabled', 'cached', 'live')
# Strata-only selection fields: engine, lease and frontend settings that an API provider cannot honor.
STRATA_ONLY = ('model_owner', 'engine_overrides', 'engine_environment', 'sampling', 'deployment_condition',
               'loop_reminder', 'loop_prevention_instructions', 'automatic_continuation', 'host_hardware')
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def api_provider(selection):
    """None for the Strata path; otherwise the validated API provider this selection names."""
    value = selection.get('provider')
    if value is None:
        return None
    if not isinstance(value, dict) or value.get('id') not in API_PROVIDERS:
        raise ValueError('Unsupported Reviewer provider; choose one of ' + ', '.join(API_PROVIDERS))
    known = API_PROVIDERS[value['id']]
    auth = value.get('auth', known['auth'])
    if auth not in AUTH_MODES[value['id']]:
        raise ValueError('Unsupported credential mode for this provider')
    extra = set(value) - {'id', 'base_url', 'env_key', 'name', 'auth', 'auth_home', 'relay'}
    if extra:
        raise ValueError('Unknown provider fields: ' + ', '.join(sorted(extra)))
    base = value.get('base_url', CHATGPT_UPSTREAM if auth == 'chatgpt' else None)
    # The endpoint is stated by the run plan from the provider's current documentation, never guessed here.
    if not isinstance(base, str) or not re.fullmatch(r'https://[^\s/]+(/[^\s]*)?', base):
        raise ValueError('An API provider needs its https base_url in the selection')
    relay = value.get('relay', True)
    if relay not in (True, False):
        raise ValueError('Provider relay is true or false')
    provider = {'id': value['id'], 'name': value.get('name', known['name']), 'base_url': base.rstrip('/'),
                'auth': auth, 'relay': relay}
    if auth == 'chatgpt':
        if 'env_key' in value:
            raise ValueError('A ChatGPT login has no env_key')
        home = value.get('auth_home')
        if not isinstance(home, str) or not os.path.isabs(home):
            raise ValueError('A ChatGPT login names the absolute benchmark CODEX_HOME that holds it (auth_home)')
        home = os.path.normpath(home)
        if home == str(PROJECT_ROOT) or home.startswith(str(PROJECT_ROOT) + '/'):
            raise ValueError('The benchmark login lives outside the project')
        # Codex's built-in provider: its native behaviour (remote compaction, guardian, catalog) stays unchanged.
        return {**provider, 'codex_id': 'openai', 'env_key': None, 'auth_home': home}
    if 'auth_home' in value:
        raise ValueError('auth_home belongs to a ChatGPT login')
    env_key = value.get('env_key', known['env_key'])
    if (not isinstance(env_key, str) or not re.fullmatch(r'[A-Z][A-Z0-9_]*', env_key)
            or env_key.startswith(('CODEX_', 'OPENAI_', 'STRATA_'))):
        raise ValueError('Provider env_key must be an uppercase variable outside the CODEX_, OPENAI_ and STRATA_ prefixes')
    return {**provider, 'codex_id': 'benchmark_' + value['id'], 'env_key': env_key}


CREDENTIAL_VARIABLES = tuple(sorted({p['env_key'] for p in API_PROVIDERS.values()})) + (STRATA_KEY, 'STRATA_REMOTE_PASSWORD')
CREDENTIAL_PATTERNS = ('*_API_KEY', '*_TOKEN', '*_SECRET')


def credential_deny_paths(provider=None, home=None, project_root=None, codex_home=None):
    """Paths no Codex Reviewer command may read (G7, plan §3): the Claude login, the user's Codex home (which holds
    the benchmark ChatGPT login, user 2026-10-19) and the project's private host file. :read-only can read them, and
    an API arm would send what it read to an outside service. home/project_root default to the real ones; gates pass
    synthetic ones. A ChatGPT provider's own auth_home is denied as well, and codex_home when given. Paths are listed,
    never opened."""
    home = Path(home) if home is not None else Path.home()
    project_root = Path(project_root) if project_root is not None else PROJECT_ROOT
    paths = [home / '.claude/.credentials.json', home / '.codex', project_root / 'project.private.toml']
    if provider and provider.get('auth') == 'chatgpt':
        paths.append(Path(provider['auth_home']))
    if codex_home is not None:
        # The run's own CODEX_HOME: its login link or refreshed login, and, when shared by parallel runs (user
        # 2026-10-20), the other runs' sessions and state. Codex itself reads it; Reviewer commands never do.
        paths.append(Path(codex_home))
    return list(dict.fromkeys(os.path.normpath(str(p)) for p in paths))


def service_tier(selection):
    """D14 switch: the service tier sent with every request; 'default' as before."""
    value = selection.get('service_tier', 'default')
    if value not in SERVICE_TIERS:
        raise ValueError('Unsupported service tier')
    return value


def web_search_mode(selection):
    """D5 switch: None keeps the native search setting (no config key); otherwise Codex's web_search mode."""
    value = selection.get('web_search')
    if value is not None and value not in WEB_SEARCH_MODES:
        raise ValueError('Unsupported web_search mode')
    return value


def api_model(selection):
    """API providers take the model identifier verbatim; Strata selections name a quantization instead."""
    model = selection.get('model')
    if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]*', model):
        raise ValueError('API provider selections name the provider model identifier')
    return model


def validate_api_selection(selection):
    provider = api_provider(selection)
    if provider is None:
        raise ValueError('Not an API provider selection')
    present = [key for key in STRATA_ONLY if key in selection]
    if present or selection.get('startup_instructions', True) not in (True, False):
        raise ValueError('API provider selections cannot carry Strata engine or lease settings: ' + ', '.join(present))
    api_model(selection)
    if not isinstance(selection.get('effort'), str):
        raise ValueError('API provider selections state the reasoning effort')
    service_tier(selection)
    web_search_mode(selection)
    return provider
