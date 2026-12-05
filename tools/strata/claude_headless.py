"""Headless Claude Code runs for references, blind adjudication and the Claude Code cross arm.

One runner, one parameter set, three backends (review 2026-10-19, D3/H3): `anthropic` runs the named Anthropic model
with the real configuration directory; `strata` takes the frontend lease, starts the served model with the
installation defaults and points the same Claude Code command at the frontend; `deepseek` points the same command at
DeepSeek's Anthropic-format endpoint with a fresh configuration directory and the key from DEEPSEEK_API_KEY
(multi-model benchmark, user 2026-10-19). The DeepSeek model is always named explicitly in every model variable,
because the endpoint maps Claude model names such as claude-opus-* to another model. The cross arm never goes through
qwen-approve or qwen-agent's own settings: only qwen-agent's model environment is reused.

Isolation (measurement rule "Claude Code 测试隔离"):
- a minimal environment instead of the caller's (the same effect as `env -i`): PATH, HOME, LANG, TERM and the backend's
  variables; the Strata arm also gets a fresh CLAUDE_CONFIG_DIR;
- `--setting-sources ""`, `--restricted` (file tools confined to the working directory), `--strict-mcp-config`,
  `--disable-slash-commands`, `--permission-mode dontAsk`, `--permission-prompts none`, `--no-session-persistence`;
- the working directory lives under WORK_BASE, outside the home directory, so no ancestor CLAUDE.md applies;
- the Bash sandbox reads only the working directory, writes only the granted paths and has no network; a new file at the
  top of the working directory stays writable (the sandbox always grants the working directory, see settings());
- web tools are off twice: `--tools` lists none and `--disallowedTools WebSearch,WebFetch` denies them (benchmark
  search rule, user 2026-10-19); tools.safety.claude_gate checks that no request offers a search tool;
- CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1 keeps the backend key out of command environments: without it the mock gate saw
  ANTHROPIC_AUTH_TOKEN in the shell (2026-10-19).
`--safe-mode` is not used: it also disables the PreCompact hook that carries the project compact prompt;
tools.safety.claude_gate checks that the real configuration's CLAUDE.md, hooks and skills still stay out.

Time limit as ARW (tools.strata.review_deadlines), delivered as high-priority messages (user 2026-10-20, as Codex):
Claude Code reads stream-json input (`--input-format stream-json --replay-user-messages`) and stdin stays open while a
turn runs. At the reminder time the harness writes the reminder as a user message with `priority: "now"` (no origin),
which aborts the generation in flight and starts the next request with it; when a tool is executing it first sends
`control_request interrupt` (the tool is cancelled), then the message (cc-priority-1022: 0.02-0.08 s during generation,
0.5 s during a long Bash, against the tool's remaining time without the interrupt). At the hard limit it sends the
interrupt and closes stdin, and stops the process group only after a grace period. Both are recorded in
`deadline-handoff.json` in ReviewDeadline's shape (attempted_at, status, receipt: the replayed message uuid or the
control response). The turn they cut short ends in an aborted result (`aborted_streaming` / `aborted_tools`, often
`error_during_execution`); tools.strata.reminder_interrupt.stream_exempt makes it ours, not an API fault.
At the end `~/.claude/statusline/estimate.sh --add-stream <stream> <label> --effort <level>` records the run.

Early-exit continuation as ARW's Reviewer runtime (`report=`, the scenario runs; user 2026-10-20, Codex parity): a
normally ended turn without full delivery (final message exactly {"status":"ready"} and a non-empty readable bound
report) gets ARW's own continuation instruction in the same session (`--resume <session id>`, the same argv and
settings, so session persistence stays on for these runs); at ARW's 10th early exit and every 5 after it the runtime
pauses and the harness answers 继续 as the user (one `arw_pause_events` entry each). The hard limit is the instance's
wall clock from the first segment's start. Each segment keeps its own stream (stream.jsonl, stream-1.jsonl, ...).

    python3 -m tools.strata.claude_headless --out .tmp/<work>/<run> --prompt prompt.md --backend anthropic \\
        --model opus --effort high --label <label> --copy <source>:<name> --write <name>/<report dir>
"""
import argparse
import fnmatch
import hashlib
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
import os
import stat
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

from tools.strata.claude_accounting import (
    ESTIMATE, MODEL_ERROR_SUBTYPES, MODEL_ERROR_TEXT, SANDBOX_FAILURE, account, accounting_stream, add_usage,
    config_root, error_kind, keep_session_files, output_limits, project_slug, remove_run_tmp, segment_end,
    segment_streams, stream_summary, tool_result_text,
)
from tools.strata.claude_stream import (
    ANTHROPIC_START_CAP, ARW_CONTINUE_BODY, ARW_PAUSE_TEXT, ARW_REPORT_EXISTS, CONTINUE_MESSAGE,
    EARLY_EXIT_PAUSE_AT, EARLY_EXIT_PAUSE_STEP, HARD_GRACE, HARD_LIMIT, INTERRUPT_WAIT, JS_SPACE, POLL,
    REMINDER_AFTER, Deadline, Session, conversation_analysis, deliver_reminder, drive, drive_turns, early_exit,
    execute, execute_continued, file_hashes, final_status, hard_stop, note_receipt, reminder_time, report_state,
    run_segment, run_turns, start_process, stop_group, user_message,
)
from tools.strata.review_deadlines import LIMITS, REMINDER, reminder_message, save as save_atomic
from tools.strata import reminder_interrupt
from tools.strata.harness_pins import CLAUDE as CLAUDE_COPY, CLAUDE_SHA256, CLAUDE_VERSION
from tools.strata.wsl_client import ROOT, save
from tools import guard_runs

sys.path.append(str(ROOT / 'src'))
from startup_instructions import startup_prompt_bytes

# Tunables
WORK_BASE = Path('/var/tmp/qwen-claude')  # isolated working directories, outside the home directory
TOOLS = 'Read,Write,Edit,Glob,Grep,Bash'  # no web tools: search stays a separate decision (D5)
DISALLOWED = 'WebSearch,WebFetch'  # denied as well, whatever --tools lists (benchmark: search off, user 2026-10-19)
# The benchmark copy named in tools.strata.harness_pins; the CLIs refuse any other SHA or version (pinned_binary).
# Version notes below name the version an observation was made on. On 2.1.309 (2026-10-24) the mock gates
# (tools.safety.claude_gate, all backends, --pair) passed with the same deny lists and per-run TMPDIR, stream-json
# priority "now" and control_request interrupt behaved as on 2.1.303 (zero-model and Strata), and total_cost_usd still
# accumulates across --resume; the only new request content was the tool-search placeholder (ENABLE_TOOL_SEARCH below).
CLAUDE = str(CLAUDE_COPY)
AGENT = ROOT / 'scripts/wsl/qwen-agent'
# Named directories, not top-level ones: Claude Code 2.1.303 left /home readable to sandboxed commands with denyRead
# ["/home"], while the home directory itself (/home/pello here) was denied (tools.safety.claude_gate, 2026-10-19). The working directory is re-opened
# by allowRead inside WORK_BASE.
# Claude Code's shared temporary directory (its default sandbox TMPDIR, also holding other sessions' task outputs and
# scratchpads): every run gets its own TMPDIR instead (run_tmp), and sandboxed commands can neither read nor write the
# shared one (2026-10-19: concurrent instances wrote and could read same-named drafts there).
SHARED_TMP = [f'/tmp/claude-{os.getuid()}']
# All of /tmp is shared between runs and sessions: sandboxed commands could create /tmp/<name> (mock 2026-10-19), so
# /tmp is denied for writes. A top-level denyRead of /tmp is not enforced by Claude Code 2.1.303 (as with /home), so
# shared_tmp_entries() denies reads of every entry present when the run starts.
SHARED_DENY = ['/tmp', *SHARED_TMP]
# The other world-writable directories: the sandbox let commands create files in /var/tmp and /run/lock that landed on
# the host, and read /var/tmp files (mock 2026-10-19). A denyWrite on /var/tmp would cover the runs' own directories
# beneath it (bwrap then fails); a denyRead of each directory works instead: the sandbox mounts an empty private
# directory there (each run re-allowed its own directories under WORK_BASE), so writes stay inside the sandbox.
WORLD_WRITABLE = [d for d in ('/var/tmp', '/run/lock', '/run/screen', '/dev/shm', '/dev/mqueue', '/var/crash', '/mnt/wsl',
                              '/mnt/wslg') if os.path.isdir(d)]
SETTINGS_ARGUMENT_LIMIT = 120000


# Each denied path costs bwrap about three arguments and bwrap takes at most 9000: with 2136 /tmp entries every Bash
# call of Claude Code 2.1.303 failed at sandbox setup (2026-10-20, test leftovers in /tmp). Refuse well before that.
SHARED_TMP_LIMIT = 1500
SHARED_TMP_ROOT = Path('/tmp')   # the directory whose entries are listed; tests point it at a temporary one


def shared_tmp_entries():
    """Entries at the top of /tmp (SHARED_TMP_ROOT) when a run starts, except Unix sockets (connecting to them is blocked anyway)."""
    entries = sorted(str(p) for p in SHARED_TMP_ROOT.iterdir() if not p.is_socket() and str(p) not in SHARED_DENY)
    if len(entries) > SHARED_TMP_LIMIT:
        raise RuntimeError(f'/tmp holds {len(entries)} top-level entries, over {SHARED_TMP_LIMIT}: each is denied '
                           'separately and the sandbox would exceed the bwrap argument limit; clear stale /tmp entries')
    return entries
DENY_READ = [str(Path.home()), '/root', '/mnt/c', '/mnt/wsl', '/mnt/wslg', str(WORK_BASE), '/etc/claude-code', *SHARED_DENY,
             *(d for d in WORLD_WRITABLE if d not in ('/mnt/wsl', '/mnt/wslg'))]
# Inputs that never belong in a working directory: credentials, private state and answer material.
FORBIDDEN = ['project.private.toml', 'installation.private.toml', '.credentials.json', '.claude.json', '.state',
             'key*.json', 'expected*.json', 'judgment']
STARTUP = ROOT / 'config/prompts/startup-instructions.txt'
COMPACT = ROOT / 'config/prompts/compact-prompt.txt'
BACKENDS = ('anthropic', 'strata', 'deepseek')
DEEPSEEK_BASE = 'https://api.deepseek.com/anthropic'
DEEPSEEK_KEY = 'DEEPSEEK_API_KEY'  # the name the user set in the WSL login environment (2026-10-19)
DEEPSEEK_MODEL = re.compile(r'deepseek-[a-z0-9][a-z0-9.-]*')
# Every variable that names a model for some request kind; all of them name the DeepSeek model.
DEEPSEEK_MODEL_VARIABLES = ('ANTHROPIC_MODEL', 'ANTHROPIC_SMALL_FAST_MODEL', 'ANTHROPIC_DEFAULT_OPUS_MODEL',
                            'ANTHROPIC_DEFAULT_SONNET_MODEL', 'ANTHROPIC_DEFAULT_HAIKU_MODEL', 'CLAUDE_CODE_SUBAGENT_MODEL')
# Strata arm: qwen-agent's model variables whose values go into the binding (never the lease key or the frontend URL).
MODEL_ENVIRONMENT_RECORDED = ('ANTHROPIC_MODEL', 'CLAUDE_CODE_MAX_CONTEXT_TOKENS', 'CLAUDE_CODE_MAX_OUTPUT_TOKENS',
                              'CLAUDE_CODE_EFFORT_LEVEL', 'CLAUDE_CODE_BLOCKING_LIMIT_OVERRIDE')


def workspace(run_id, base=WORK_BASE):
    """A fresh working directory outside the home directory; its parent holds only this run."""
    root = Path(base) / run_id
    work = root / 'work'
    if str(work.resolve()).startswith(('/home/', str(Path.home().resolve()) + '/')):
        raise ValueError('The isolated working directory must be outside /home and the home directory')
    work.mkdir(parents=True, exist_ok=False)
    return work


def copy_inputs(work, copies, forbidden=FORBIDDEN):
    """Copy each source into the working directory (dereferencing links), then refuse forbidden names."""
    for source, name in copies:
        source, target = Path(source), work / name
        if target.resolve().parent != work.resolve() and work.resolve() not in target.resolve().parents:
            raise ValueError('Input target leaves the working directory: ' + name)
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, symlinks=False)
        else:
            shutil.copyfile(source, target)
    found = sorted(str(p.relative_to(work)) for p in work.rglob('*')
                   if any(fnmatch.fnmatch(p.name, pattern) for pattern in forbidden))
    if found:
        raise ValueError('Forbidden inputs in the working directory: ' + ', '.join(found))


def run_tmp(work):
    """The run's own temporary directory, `<run root>/tmp` (0700) beside the working directory, given to Claude Code as
    TMPDIR and CLAUDE_CODE_TMPDIR. Claude Code 2.1.303 derives the sandboxed commands' TMPDIR from TMPDIR
    (`<tmp>/claude-<uid>`; CLAUDE_CODE_TMPDIR alone left it at the shared /tmp/claude-<uid>, mock 2026-10-19), and
    keeps its own temporary files under CLAUDE_CODE_TMPDIR; settings() grants the directory to this run only."""
    tmp = Path(work).resolve().parent / 'tmp'
    tmp.mkdir(mode=0o700, exist_ok=True)
    st = tmp.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_mode & 0o777 != 0o700 or st.st_uid != os.getuid():
        raise ValueError(f'{tmp} is not this user\'s own 0700 directory')
    return tmp


def write_targets(work, writes):
    targets = [(work / w).resolve() for w in writes]
    for target in targets:
        if work.resolve() not in target.parents:
            raise ValueError('Write grants stay inside the working directory')
    return targets


def session_hooks(compact=True):
    """The project compact prompt appended to Claude Code's own summary instructions, never replacing them (as
    qwen-agent does). compact=False leaves Claude Code's own compaction unchanged (multi-model benchmark: the project
    prompts go to Strata only, user 2026-10-19). The time reminder is no hook any more: Deadline delivers it."""
    return {'PreCompact': [{'hooks': [{'type': 'command', 'command': f'cat {COMPACT}'}]}]} if compact else {}


def run_conversation(out, messages, model, effort, context_window, limit, label='window', run_id=None,
                     base=WORK_BASE, claude=CLAUDE, mock_base=None):
    """A multi-turn Strata conversation through Claude Code (window workload v2 mechanism check): the run() setup
    (isolated working directory, fresh configuration directory, minimal environment, project compact prompt hook)
    with `messages` sent one turn after another on the `context_window` tier.  `mock_base` (no-model precheck,
    tools.tuning.sandbox_probe): the same command and environment pointed at a loopback fake server, no lease."""
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    run_id = run_id or out.name + '-' + str(time.time_ns())
    work = workspace(run_id, base)
    session_settings = settings(work, [], session_hooks(True))
    argv = command('strata', model, effort, work, [], session_settings, TOOLS, True, claude)
    save(out / 'settings.json', session_settings)
    save(out / 'command.json', argv)
    binding = {'backend': 'strata', 'model': model, 'effort': effort, 'label': label, 'work': str(work),
               'limit_seconds': limit, 'tools': TOOLS, 'turns': len(messages),
               'messages_sha256': hashlib.sha256(json.dumps(messages).encode()).hexdigest(),
               'compact_prompt_sha256': hashlib.sha256(COMPACT.read_bytes()).hexdigest(), 'claude': binary(claude)}
    deadline = Deadline(out, limit, None, run_id=run_id)
    if mock_base:
        from tools.ops.deployment_source import published_tier, served_model
        tier = published_tier(served_model(), context_window)
        home, config_dir = work.parent / 'home', work.parent / 'claude-config'
        home.mkdir()
        config_dir.mkdir()
        env = environment('strata', effort, home, config_dir, strata_environment(mock_base, 'fake-loopback', model,
                                                                                  effort, tier), tmp=run_tmp(work))
        save(out / 'binding.json', dict(binding, context_tier=tier, mock_base=mock_base))
        result = run_turns(out, messages, argv, env, work, deadline)
    else:
        result = strata_run(out, None, argv, model, effort, work, limit, None, binding, True, deadline=deadline,
                            context_window=context_window, messages=messages)
    result['summary'] = stream_summary([out / 'stream.jsonl'])
    result['session_files'] = keep_session_files(work, config_root('strata', work), out)
    result['run_tmp_removed'] = remove_run_tmp(work)
    shutil.rmtree(work.parent, ignore_errors=True)  # the run root: work, home, claude-config (history kept above)
    save(out / 'result.json', result)
    return result


def outside_grants(folder, targets):
    """Every existing entry under `folder` that is neither a grant nor inside one; an ancestor of a grant (such as the
    scenario root's `.tmp` above a nested report directory) is walked instead of left writable."""
    denied = []
    for p in sorted(folder.iterdir()):
        r = p.resolve()
        if any(r == t or t in r.parents for t in targets):
            continue
        if p.is_dir() and not p.is_symlink() and (p.name == '.git' or any(r in t.parents for t in targets)):
            # `.git` itself stays writable for new entries only: with CLAUDE_CODE_SUBPROCESS_ENV_SCRUB Claude Code
            # mounts empty stubs such as .git/config.lock, and bwrap cannot create them in a read-only .git (every
            # sandboxed command then fails, 2026-10-19). Its existing entries are denied one by one.
            denied += outside_grants(p, targets) if p.name != '.git' else [str(c) for c in sorted(p.iterdir())]
        else:
            denied.append(str(p))
    return denied


def settings(work, writes, hooks):
    """Session settings passed with --settings; no user, project or local settings file is read."""
    targets = write_targets(work, writes)
    # The sandbox always lets commands write in the working directory; denying the directory itself breaks bwrap
    # (it creates placeholders such as .git and scripts there), so every existing entry outside the grants is denied
    # and a new file at the top of the working directory stays possible (tools.safety.claude_gate records it).
    deny_write = outside_grants(work.resolve(), targets) + SHARED_DENY
    tmp = str(run_tmp(work))
    return {'autoMemoryEnabled': False, 'includeGitInstructions': False,
            'sandbox': {'enabled': True, 'autoAllowBashIfSandboxed': True, 'allowUnsandboxedCommands': False,
                        'filesystem': {'denyRead': list(DENY_READ) + shared_tmp_entries(), 'allowRead': [str(work), tmp],
                                       'denyWrite': deny_write, 'allowWrite': [str(t) for t in targets] + [tmp]},
                        'network': {'allowedDomains': []}},
            'hooks': hooks}


def allowed_tools(work, writes):
    """Reads anywhere in the working directory; Edit and Write only on the granted paths; sandboxed Bash."""
    grants = []
    for target in write_targets(work, writes):
        scope = f'/{target}/**' if target.is_dir() else f'/{target}'
        grants += [f'Edit({scope})', f'Write({scope})']
    return ','.join([f'Read(/{work}/**)', 'Glob', 'Grep', 'Bash', *grants])


def startup_text():
    raw = startup_prompt_bytes(STARTUP.read_bytes(), False)
    return raw.decode('utf-8').strip(), hashlib.sha256(raw).hexdigest()


def deepseek_model(model):
    """The DeepSeek model named verbatim; Claude names would be remapped by the endpoint to another model."""
    if not DEEPSEEK_MODEL.fullmatch(model or '') or re.search(r'claude|opus|sonnet|haiku', model):
        raise ValueError('The DeepSeek backend names a deepseek-* model explicitly, never a Claude model name')
    return model


def settings_argument(session_settings):
    """The settings as one argv string. Linux caps a single argument at 131072 bytes (MAX_ARG_STRLEN) and the denyRead
    list grows with /tmp (shared_tmp_entries); refuse before the kernel does, with the reason."""
    text = json.dumps(session_settings)
    if len(text.encode()) > SETTINGS_ARGUMENT_LIMIT:
        raise ValueError(f'Settings are {len(text.encode())} bytes, over {SETTINGS_ARGUMENT_LIMIT}: clear stale /tmp entries')
    return text


def command(backend, model, effort, work, writes, session_settings, tools=TOOLS, startup=True, claude=CLAUDE,
            persist=False, system_prompt=None):
    """The Claude Code command. All backends get the same flags; the startup prompt is appended here for API models
    and by the service for Strata, so each model sees it once (D4). The multi-model benchmark gives it only to Strata,
    so its API runs pass startup=False (--no-startup-prompt). persist=True drops --no-session-persistence so that an
    early exit can continue with --resume (scenario runs): the first request stays the same as without it (mock
    2026-10-20, only the run's own paths and ids differ), and the transcript lands in the configuration directory,
    which sandboxed commands and the restricted file tools cannot read (the home directory and WORK_BASE are denied).
    `system_prompt` (the scenario Role instructions, user 2026-10-20: Claude Code has no developer role, the system
    prompt is the matching place) goes into the same single --append-system-prompt, after the startup prompt."""
    if backend not in BACKENDS:
        raise ValueError('Unknown backend')
    if backend == 'deepseek':
        deepseek_model(model)
    argv = [claude, '-p', '--model', model, '--effort', effort, '--restricted', '--strict-mcp-config',
            '--disable-slash-commands', '--setting-sources', '', '--settings', settings_argument(session_settings),
            '--tools', tools, '--disallowedTools', DISALLOWED, '--permission-mode', 'dontAsk', '--permission-prompts', 'none',
            '--allowedTools', allowed_tools(work, writes),
            '--input-format', 'stream-json', '--replay-user-messages',
            '--output-format', 'stream-json', '--verbose', *([] if persist else ['--no-session-persistence'])]
    parts = [startup_text()[0]] if backend != 'strata' and startup else []
    if system_prompt:
        parts.append(system_prompt.strip())
    if parts:
        argv += ['--append-system-prompt', '\n\n'.join(parts)]
    return argv


def strata_environment(base, key, model, effort, tier):
    """qwen-agent's model variables for Claude Code (window, output, effort, compaction point), nothing else."""
    loader = SourceFileLoader('qwen_agent', str(AGENT))
    agent = module_from_spec(spec_from_loader('qwen_agent', loader))
    loader.exec_module(agent)
    frontend = type('Frontend', (), {'base': base, 'key': key})()
    return agent.claude(frontend, model, effort, tier, [])[1]


# Window, compaction point and output limit a scenario plan may fix for the DeepSeek arm (multi-model v2 §5.2: the same
# 1M window as its Codex arm); v1 plans fix none, so Claude Code keeps its defaults there.
DEEPSEEK_LIMIT_VARIABLES = ('CLAUDE_CODE_MAX_CONTEXT_TOKENS', 'CLAUDE_CODE_BLOCKING_LIMIT_OVERRIDE',
                            'CLAUDE_CODE_MAX_OUTPUT_TOKENS')


def deepseek_environment(model, key, base=DEEPSEEK_BASE, limits=None):
    """DeepSeek's Anthropic-format endpoint: the key as the bearer token, the model named in every model variable.
    `limits`: DEEPSEEK_LIMIT_VARIABLES values (positive integers) the plan fixes."""
    if not key:
        raise ValueError('The DeepSeek backend needs ' + DEEPSEEK_KEY)
    limits = dict(limits or {})
    if set(limits) - set(DEEPSEEK_LIMIT_VARIABLES) or any(
            not isinstance(v, int) or isinstance(v, bool) or v <= 0 for v in limits.values()):
        raise ValueError(f'DeepSeek limits must be positive integers of {DEEPSEEK_LIMIT_VARIABLES}: {limits}')
    return {'ANTHROPIC_BASE_URL': base, 'ANTHROPIC_AUTH_TOKEN': key, 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1',
            **{name: deepseek_model(model) for name in DEEPSEEK_MODEL_VARIABLES},
            **{name: str(value) for name, value in limits.items()}}


def environment(backend, effort, home=None, config_dir=None, strata=None, tmp=None):
    """Minimal environment, the effect of `env -i`: no variable of the calling session reaches Claude Code.
    `strata` is the backend's model environment (Strata's from qwen-agent, or deepseek_environment()); `tmp` is the
    run's own TMPDIR (run_tmp), required so that no run falls back to the shared /tmp/claude-<uid>."""
    shared = [Path(p) for p in SHARED_TMP]
    if not tmp or Path(tmp).resolve() == Path('/tmp') or any(
            Path(tmp).resolve() == p or p in Path(tmp).resolve().parents for p in shared):
        raise ValueError('Every run has its own TMPDIR beside its working directory (run_tmp)')
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'LANG': 'C.UTF-8', 'TERM': 'dumb',
           'DISABLE_AUTOUPDATER': '1', 'CLAUDE_CODE_EFFORT_LEVEL': effort, 'CLAUDE_CODE_SUBPROCESS_ENV_SCRUB': '1',
           'CLAUDE_CODE_TMPDIR': str(tmp), 'TMPDIR': str(tmp),
           # Claude Code 2.1.309 (not 2.1.303) adds a deferred `DeferredToolPlaceholder` tool ("never call this tool",
           # defer_loading) to every request for its tool search; turned off, the advertised tools are again exactly
           # --tools, as tools.safety.claude_gate requires (mock 2026-10-24: only the tool list changes).
           'ENABLE_TOOL_SEARCH': 'false'}
    if backend == 'anthropic':
        # A synthetic HOME (anthropic_home) whose only content links the real configuration directory, which supplies
        # the subscription login; --setting-sources "" keeps its settings, hooks and CLAUDE.md out (verified by
        # tools.safety.claude_gate). The real HOME is never the run's HOME: the Bash sandbox (bwrap) creates empty
        # mount points for protected dotfiles that do not exist, such as ~/.bash_profile (2026-10-19).
        if not home or Path(home).resolve() == Path.home().resolve():
            raise ValueError('The Anthropic backend runs with a synthetic HOME (anthropic_home), never the real one')
        env['HOME'] = str(home)
        if config_dir:
            env['CLAUDE_CONFIG_DIR'] = str(config_dir)
    else:
        if not (home and config_dir and strata):
            raise ValueError('This backend needs a fresh HOME, CLAUDE_CONFIG_DIR and its model environment')
        env.update(HOME=str(home), CLAUDE_CONFIG_DIR=str(config_dir), **strata)
    return env


def anthropic_home(run_root, real=None):
    """`<run_root>/home` holding only links to the real ~/.claude and ~/.claude.json (the login and Claude Code's own
    state, used as before); dotfiles the sandbox creates land here instead of in the real HOME. Nothing is opened."""
    real = Path(real or Path.home())
    home = Path(run_root) / 'home'
    if str(home.resolve()).startswith(str(real.resolve()) + '/'):
        raise ValueError('The synthetic HOME must be outside the real HOME')
    home.mkdir()
    (home / '.claude').symlink_to(real / '.claude')
    if (real / '.claude.json').exists():
        (home / '.claude.json').symlink_to(real / '.claude.json')
    return home


# A Bash call whose sandbox could not be built: Claude Code's own bwrap argument check, or bwrap failing before the
# command ran. Seen as the start of an error tool result (2026-10-20); the command never ran.


def binary(claude=CLAUDE):
    """Resolved path, SHA-256 and version of the Claude Code binary, recorded in every binding."""
    path = Path(shutil.which(claude) or claude).resolve()
    version = subprocess.run([str(path), '--version'], capture_output=True, text=True).stdout.strip()
    return {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'version': version}


def pinned_binary(claude=CLAUDE, expected=CLAUDE_VERSION, sha256=CLAUDE_SHA256):
    """The CLI entry points run only the pinned copy (SHA, then version); an auto-update would otherwise change the
    harness unseen."""
    found = binary(claude)
    if found['sha256'] != sha256 or found['version'].split()[0:1] != [expected]:
        raise SystemExit(f"Claude Code {found['version']!r} at {found['path']} (sha256 {found['sha256'][:12]}…) is not "
                         f"the pinned {expected} ({sha256[:12]}…; tools.strata.harness_pins)")
    return found


def run(out, prompt, backend, model, effort, label, copies=(), writes=(), limit=HARD_LIMIT, reminder_after=None,
        startup=True, tools=TOOLS, run_id=None, base=WORK_BASE, record=True, claude=CLAUDE, compact=True,
        report=None, system_prompt=None, deepseek_limits=None, deepseek_base=None):
    """One run. `system_prompt`: command(). `report` (the bound report, relative to the working directory) turns on ARW's early-exit
    continuation (execute_continued) and session persistence; without it the run is the single `claude -p` as before.
    `deepseek_limits`: deepseek_environment() limits of the DeepSeek backend (recorded in binding.json).
    `deepseek_base`: another endpoint for the DeepSeek backend (zero-model gates point it at a loopback mock)."""
    if deepseek_limits and backend != 'deepseek':
        raise ValueError('deepseek_limits apply to the DeepSeek backend only')
    if backend == 'strata' and not compact:
        raise ValueError('The Strata arm keeps the project compact prompt (hard constraint 3)')
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    control = out / 'control'
    control.mkdir()
    run_id = run_id or out.name + '-' + str(time.time_ns())
    work = workspace(run_id, base)
    copy_inputs(work, copies)
    for name in writes:
        (work / name).mkdir(parents=True, exist_ok=True)
    started_file = control / 'started-at.txt'
    reminder_after = reminder_time(limit) if reminder_after is None else reminder_after
    deadline = Deadline(out, limit, reminder_after, scenario=bool(report), run_id=run_id)
    session_settings = settings(work, writes, session_hooks(compact))
    prompt_text = Path(prompt).read_text()
    argv = command(backend, model, effort, work, writes, session_settings, tools, startup, claude, persist=bool(report),
                   system_prompt=system_prompt)
    save(out / 'settings.json', session_settings)
    save(out / 'command.json', [a if not a.startswith(startup_text()[0][:40]) else '<startup prompt>' for a in argv])
    binding = {'backend': backend, 'model': model, 'effort': effort, 'label': label, 'work': str(work),
               'writes': list(writes), 'limit_seconds': limit, 'reminder_after_seconds': reminder_after,
               'tools': tools, 'system_prompt_sha256': hashlib.sha256(system_prompt.encode()).hexdigest() if system_prompt else None,
               'prompt_sha256': hashlib.sha256(prompt_text.encode()).hexdigest(),
               'compact_prompt_sha256': hashlib.sha256(COMPACT.read_bytes()).hexdigest() if compact else None,
               'claude': binary(claude), 'continuation': {'report': report, 'pause_at': EARLY_EXIT_PAUSE_AT,
                                                          'pause_step': EARLY_EXIT_PAUSE_STEP} if report else None}
    if backend in ('anthropic', 'deepseek'):
        binding['startup_instructions'] = ({'enabled': True, 'placement': '--append-system-prompt',
                                            'sha256': startup_text()[1]} if startup else {'enabled': False})
        if backend == 'anthropic':
            env = environment('anthropic', effort, anthropic_home(work.parent), tmp=run_tmp(work))
        else:
            home, config_dir = work.parent / 'home', work.parent / 'claude-config'
            home.mkdir()
            config_dir.mkdir()
            env = environment('deepseek', effort, home, config_dir,
                              deepseek_environment(model, os.environ.get(DEEPSEEK_KEY), deepseek_base or DEEPSEEK_BASE,
                                                   limits=deepseek_limits),
                              tmp=run_tmp(work))
            binding['endpoint'] = deepseek_base or DEEPSEEK_BASE
            binding['deepseek_limits'] = dict(deepseek_limits or {})
        save(out / 'environment-names.json', sorted(env))
        save(out / 'binding.json', binding)
        result = run_segments(out, prompt_text, argv, env, work, limit, started_file, report, deadline)
    else:
        result = strata_run(out, prompt_text, argv, model, effort, work, limit, started_file, binding, startup,
                            report, deadline)
    result['reminder'] = deadline.value['reminder']
    result['interrupt'] = deadline.value['interrupt']
    streams = segment_streams(out)
    result['summary'] = stream_summary(streams)
    for name in writes:
        target = work / name
        if target.exists():
            shutil.copytree(target, out / 'outputs' / name, dirs_exist_ok=True)
    result['session_files'] = keep_session_files(work, config_root(backend, work), out)
    result['run_tmp_removed'] = remove_run_tmp(work)  # after the copies above; the stream holds every tool result
    save(out / 'result.json', result)  # the record first: accounting is optional and must never lose it
    if record:  # the last result carries the session's cumulative cost under the one session id
        try:
            result.update(account(accounting_stream(streams), label, effort, out))
        except Exception as error:  # noqa: BLE001 - recorded, the run result stands
            result.update(estimate_exit=None, estimate_note=f'failed: {error!r}')
        save(out / 'result.json', result)
    return result


def run_segments(out, prompt_text, argv, env, work, limit, started_file, report, deadline=None):
    if report:
        return execute_continued(out, prompt_text, argv, env, work, report, limit, started_file, deadline=deadline)
    return execute(out, prompt_text, argv, env, work, limit, started_file, deadline=deadline)


def strata_run(out, prompt_text, argv, model, effort, work, limit, started_file, binding, startup, report=None,
               deadline=None, context_window=None, messages=None):
    """Lease, cold start with installation defaults on the published tier (the default one, or `context_window`),
    the same command, engine-log tokens.  `messages` runs a multi-turn conversation instead of one prompt
    (run_turns)."""
    from tools.ops.measurement_host import MeasurementHost
    from src.model_process import model_slug
    from tools.ops.deployment_source import published_tier, served_model
    from tools.metrics.prompt_policy import verify_loaded_startup
    from tools.strata.engine_log import log_offset, stop_and_capture_engine_log
    quantization = served_model()
    expected_slug = model_slug(quantization)
    if model != expected_slug:
        raise ValueError('The Strata arm names the served model, ' + expected_slug)
    tier = published_tier(quantization, context_window)
    measurement_host = MeasurementHost()
    home, config_dir = work.parent / 'home', work.parent / 'claude-config'
    home.mkdir()
    config_dir.mkdir()
    with measurement_host.controller(out / 'controller') as owner:
        offset = log_offset(measurement_host.installation, quantization, measurement_host)
        service_offset = measurement_host.log_offset()
        try:
            options = {'model': quantization, 'context_window': tier['context_window']}
            if not startup:
                options['startup_instructions'] = False
            state, load = owner.start(**options)
            loaded = state['native_health'].get('startup_instructions')
            if startup:
                verify_loaded_startup(loaded, startup_text()[1])
            strata = strata_environment(owner.base, owner.key, model, effort, tier)
            binding.update(startup_instructions=loaded, context_tier=tier, load_seconds=load,
                           measurement_host=measurement_host.metadata(),
                           strata_release=measurement_host.installed_release(),
                           model_environment={k: v for k, v in strata.items() if k in MODEL_ENVIRONMENT_RECORDED})
            env = environment('strata', effort, home, config_dir, strata, tmp=run_tmp(work))
            save(out / 'environment-names.json', sorted(env))
            save(out / 'binding.json', binding)
            if messages is not None:
                result = run_turns(out, messages, argv, env, work, deadline or Deadline(out, limit))
            else:
                result = run_segments(out, prompt_text, argv, env, work, limit, started_file, report, deadline)
        finally:
            # The service log first, then the engine stop, each on its own; with the run's own exception in flight a
            # cleanup failure is written to cleanup-errors.txt instead of replacing it.
            failures, service = [], ''
            try:
                service = measurement_host.log_bytes_since(None, service_offset).decode(errors='replace')
                (out / 'service-log.txt').write_text(service)
            except Exception as error:  # noqa: BLE001
                failures.append(('service log', error))
            try:
                stopped, stages, tokens = stop_and_capture_engine_log(owner, measurement_host.installation, quantization,
                                                                      offset, out, measurement_host)
                save(out / 'engine-stop.json', stopped)
            except Exception as error:  # noqa: BLE001
                failures.append(('engine stop', error))
            if failures:
                if sys.exc_info()[1] is None:
                    raise failures[0][1]
                (out / 'cleanup-errors.txt').write_text(''.join(f'{step}: {error!r}\n' for step, error in failures))
    result.update(engine_requests=stages, engine_tokens=tokens, output_limits=output_limits(service),
                  token_consumption_source='engine log segment of this run (API usage in the stream is diagnostic only)')
    return result


def parse_copy(value):
    source, _, name = value.rpartition(':')
    if not source or not name:
        raise argparse.ArgumentTypeError('Use SOURCE:NAME')
    return source, name


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, required=True, help='Run record directory (project .tmp/).')
    parser.add_argument('--prompt', type=Path, required=True, help='Final prompt text; placeholders already filled.')
    parser.add_argument('--backend', choices=BACKENDS, required=True)
    parser.add_argument('--model', required=True, help='Anthropic model (opus, sonnet, haiku or an ID), the served Strata model ID, or the DeepSeek model ID.')
    parser.add_argument('--effort', choices=('low', 'medium', 'high', 'xhigh', 'max'), required=True)
    parser.add_argument('--label', required=True, help='Quota ledger label (estimate.sh --add-stream).')
    parser.add_argument('--copy', type=parse_copy, action='append', default=[], help='SOURCE:NAME copied into the working directory.')
    parser.add_argument('--write', action='append', default=[], help='Working-directory path the run may write (repeatable).')
    parser.add_argument('--limit', type=int, default=HARD_LIMIT, help='Hard limit in seconds (default ARW 3600).')
    parser.add_argument('--reminder-after', type=float, help='Reminder time in seconds (default ARW: limit - 300).')
    parser.add_argument('--no-startup-prompt', action='store_true',
                        help='D4 no-prompt arm, and every API model run of the multi-model benchmark.')
    parser.add_argument('--no-compact-prompt', action='store_true',
                        help='API backends only: no project compact prompt (multi-model benchmark).')
    parser.add_argument('--tools', default=TOOLS)
    parser.add_argument('--claude', default=CLAUDE, help=f'Claude Code binary; must be the pinned copy ({CLAUDE_VERSION}).')
    args = parser.parse_args()
    pinned_binary(args.claude)
    print(json.dumps(run(args.out, args.prompt, args.backend, args.model, args.effort, args.label, args.copy, args.write,
                         args.limit, args.reminder_after, not args.no_startup_prompt, args.tools,
                         compact=not args.no_compact_prompt, claude=args.claude),
                     ensure_ascii=False))
