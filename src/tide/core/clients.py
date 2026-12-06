"""Client locations and names, independent of model transport and user data."""
import os
import shutil
import sys
from pathlib import Path

# Skill hosts and execution backends are separate registries. A desktop host
# may use its family's CLI without changing session readers or recommendation code.
AGENT_BACKENDS = {'codex': 'codex', 'trae': 'traex', 'traex': 'traex'}
CLI_BACKENDS = {
    'codex': {'method': '_codex', 'require_each_search': False},
    'traex': {'method': '_traex', 'require_each_search': True},
}
CLI_PROVIDERS = tuple(CLI_BACKENDS)
CLIENT_LABELS = {'codex': 'Codex', 'trae': 'Trae', 'traex': 'TraeX'}
SESSION_SOURCES = ('Codex', 'Claude Code', 'Cursor', 'Trae', 'TraeX')


def trae_home():
    return Path(os.environ.get('TRAE_HOME') or Path.home()/'.trae').expanduser()


def traex_home():
    return Path(os.environ.get('TRAECLI_HOME') or trae_home()/'cli').expanduser()


def trae_desktop_roots():
    if os.environ.get('TRAE_USER_DATA_DIR'):
        return [Path(os.environ['TRAE_USER_DATA_DIR']).expanduser()]
    if sys.platform == 'darwin':
        base = Path.home() / 'Library/Application Support'
    elif os.name == 'nt':
        base = Path(os.environ.get('APPDATA', Path.home() / 'AppData/Roaming'))
    else:
        base = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config'))
    return [base / name for name in ('Trae', 'Trae CN', 'TRAE SOLO', 'TRAE SOLO CN')]


def codex_executable(settings):
    configured = settings.get('codexExecutable', '')
    if configured:
        return shutil.which(str(Path(configured).expanduser()))
    # Desktop supplies the CLI that belongs to this invocation. A shell's PATH
    # can point to an older npm installation with different model support.
    host = os.environ.get('CODEX_APP_RUNTIME_CLI_PATH', '')
    if host and Path(host).is_absolute():
        executable = shutil.which(host)
        if executable:
            return executable
    return shutil.which('codex')


def traex_executable(settings):
    configured = settings.get('traexExecutable', '')
    if configured:
        return shutil.which(str(Path(configured).expanduser()))
    # `trae` launches the editor; it must never be used as a generation backend.
    return shutil.which('traex')


def default_provider():
    # Used only for a new configuration. A saved provider always wins.
    return 'traex' if not codex_executable({}) and traex_executable({}) else 'codex'


def execution_context(agent=None, execution=None):
    """Validate a caller or a persisted job. Never guess a host from installation paths."""
    if agent is not None:
        if not isinstance(agent, str) or agent not in AGENT_BACKENDS:
            raise ValueError('This Skill host is not supported for generation: '+str(agent))
        return {'agent': agent, 'provider': AGENT_BACKENDS[agent]}
    if execution is None:
        return None
    if not isinstance(execution, dict):
        raise ValueError('Invalid execution context.')
    expected = execution_context(execution.get('agent'))
    if expected is None or execution != expected:
        raise ValueError('Invalid execution context.')
    return expected


def execution_settings(settings, request=None, settings_directory=None):
    """Overlay this job's host without writing settings or narrowing session sources."""
    request = request or {}
    execution = execution_context(execution=request.get('execution'))
    result = dict(settings)
    if execution is not None:
        provider = execution['provider']
        result['provider'] = provider
        if provider != settings.get('provider'):
            # A Codex/API model name is not a TraeX model selection (or vice versa).
            result.update(model='', searchModel='')
    if settings_directory is not None:
        result['_settingsDir'] = str(settings_directory)
    return result
