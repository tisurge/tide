"""Readiness checks and an allowlisted, payload-free support report."""
import importlib
import os
import platform
import subprocess
import tempfile
from pathlib import Path
from tide import __version__
from tide.core.settings import SettingsStore, DEFAULTS
from tide.core.providers import codex_executable, ModelClient
from tide.core.clients import traex_executable, CLI_PROVIDERS

REQUIRED_FLAGS = ('--ignore-user-config', '--ignore-rules', '--ephemeral', '--output-schema',
                  '--output-last-message', '--sandbox', '--disable', '--json')


def codex_capabilities(cfg):
    return cli_capabilities(cfg, 'codex')


def cli_capabilities(cfg, provider):
    executable = traex_executable(cfg) if provider == 'traex' else codex_executable(cfg)
    result = {'installed': bool(executable), 'compatible': False, 'missingFlags': []}
    if not executable: return result
    try:
        help_result = subprocess.run([executable, 'exec', '--help'], capture_output=True,
                                     text=True, encoding='utf-8', errors='replace', timeout=6)
        flags = (*REQUIRED_FLAGS, '--disallowed-tool') if provider == 'traex' else REQUIRED_FLAGS
        missing = [flag for flag in flags if flag not in help_result.stdout]
        result.update(compatible=help_result.returncode == 0 and not missing, missingFlags=missing)
    except (OSError, subprocess.SubprocessError):
        result['checkFailed'] = True
    return result


def writable(directory):
    parent = Path(directory)
    while not parent.exists() and parent != parent.parent: parent = parent.parent
    try:
        with tempfile.TemporaryFile(dir=parent): pass
        return True
    except OSError: return False


def doctor(settings, state, connect=False, runtime_only=False, agent=None):
    checks = []
    for module in ('tide.app.application', 'tide.app.skill_cli', 'tide.feed.skill_cache',
                   'tide.recommendation.generation.skill_generation',
                   'tide.todos.todo_generation', 'tide.sources.public_words',
                   'tide.sources.article_text'):
        try:
            importlib.import_module(module)
            checks.append({'check': module, 'ok': True})
        except ImportError:
            checks.append({'check': module, 'ok': False})
    result = {'ok': all(c['ok'] for c in checks), 'version': __version__,
              'python': platform.python_version(), 'checks': checks, 'modelCalls': 0,
              'runtime': str(Path(__file__).resolve().parents[1]), 'webServer': False,
              'dataDir': str(state), 'settingsDir': str(settings)}
    if runtime_only:
        result.update(checkMode='runtime_only', generationReady='not_checked')
        return result
    config_ok = True
    try: cfg = SettingsStore(settings).get()
    except (OSError, ValueError, TypeError):
        config_ok = False
        cfg = DEFAULTS
    from tide.core.clients import execution_context, execution_settings
    cfg = execution_settings(cfg, {'execution': execution_context(agent)})
    storage_ok = writable(settings) and writable(state)
    result['ok'] &= config_ok and storage_ok
    result.update(configurationReady=config_ok, storageReady=storage_ok,
                  cacheReady=result['ok'], generationReady='not_verified',
                  searchReady='not_verified' if cfg['provider'] in CLI_PROVIDERS else 'unsupported',
                  publicFeeds=bool(cfg['external']), provider=cfg['provider'])
    recovery = []
    if not config_ok: recovery.append('Restore settings.json from a known-good backup; do not delete it.')
    if not storage_ok: recovery.append('Choose a writable data directory with --data-dir or TIDE_DATA_DIR.')
    if cfg['provider'] in CLI_PROVIDERS:
        provider = cfg['provider']
        result[provider] = cli_capabilities(cfg, provider)
        if not result[provider]['compatible']:
            result['generationReady'] = 'unavailable'
            recovery.append('Install or upgrade TraeX; then run traex login. Cached cards remain usable.' if provider == 'traex' else 'Install or upgrade Codex CLI (tested baseline: 0.162.1); then run codex login. Cached cards remain usable.')
    elif not os.environ.get(cfg['keyEnv']):
        result['generationReady'] = 'unavailable'
        recovery.append('Set the configured API-key environment variable in the launching terminal.')
    if connect and result['ok'] and result['generationReady'] != 'unavailable':
        model = ModelClient({**cfg, '_settingsDir': str(settings)})
        try:
            result['modelCalls'] = 1
            raw, _ = model('Return {"ready":true}. No user data is included.',
                           {'type':'object','properties':{'ready':{'type':'boolean'}},
                            'required':['ready'],'additionalProperties':False}, 'doctor')
            result['generationReady'] = 'verified' if raw.get('ready') is True else 'failed'
        except (OSError, RuntimeError, ValueError):
            result['generationReady'] = 'failed'
        if result['generationReady'] != 'verified':
            recovery.append('Check login/key, model access, network and API parameter capabilities; rerun doctor --connect.')
    if result['generationReady'] == 'not_verified':
        recovery.append('Run doctor --connect for one billable model probe; offline checks do not verify account access.')
    result['recovery'] = recovery
    return result


def support_report(settings, state):
    """Do not include prompts, sources, IDs, paths, hosts, keys or raw errors."""
    report = {'formatVersion': 1, 'tideVersion': __version__, 'python': platform.python_version(),
              'platform': platform.system(), 'configurationReadable': False, 'ledgerReadable': False}
    try:
        cfg = SettingsStore(settings).get()
        report.update(configurationReadable=True, provider=cfg['provider'],
                      explicitModel=bool(cfg['model']), external=cfg['external'],
                      sourceCount=len(cfg['sources']), generation=cfg['generation'])
    except (OSError, ValueError, TypeError): pass
    try:
        from tide.core.ledger import LedgerStore
        data = LedgerStore(state, settings).state()
        statuses = ('queued','running','completed','partial','failed','cancelled')
        jobs = [*data.get('jobs', {}).values(), *data.get('todoJobs', {}).values()]
        report.update(ledgerReadable=True, cards=len(data['cards']), receipts=len(data.get('deliveries',{})),
                      jobCounts={s:sum(j.get('status') == s for j in jobs) for s in statuses})
    except (OSError, ValueError, TypeError, KeyError): pass
    return report
