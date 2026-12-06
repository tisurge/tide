"""Local configuration and atomic private storage; never stores API credentials."""
import copy
import json
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from tide.core.clients import SESSION_SOURCES, default_provider, CLI_PROVIDERS

DEFAULT_STOCK_TARGET = 100
WARMUP_READY_TARGET = 10

DEFAULTS = {
    'schemaVersion': 2, 'revision': 0,
    'recommendationPreferences': {'prefer': [], 'less': [], 'exclude': []},
    'defaults': {'count': 5, 'types': ['knowledge', 'artifact', 'todo'], 'topics': [],
                 'excludeTopics': [], 'language': 'auto', 'history': 'all', 'project': ''},
    'onboarded': False, 'provider': 'codex', 'model': '', 'reasoningEffort': 'low',
    'codexExecutable': '', 'traexExecutable': '', 'searchModel':'', 'searchConcurrency':6,
    'apiReasoningEffort': True, 'apiTokenParameter': 'max_completion_tokens', 'apiMaxTokens': 6000,
    'generation': {'stockTarget': DEFAULT_STOCK_TARGET, 'maxWaves': 24, 'maxCallsPerJob': 300},
    'baseUrl': 'https://api.openai.com/v1', 'keyEnv': 'TIDE_API_KEY',
    'structuredOutput': True, 'sources': list(SESSION_SOURCES), 'excludedProjects': [],
    'offeredSources': list(SESSION_SOURCES),
    'selectedIds': None, 'mode': 'auto', 'focus': '', 'external': True,
    'socialSearch': True, 'siteMining': False, 'disabledFeeds': [], 'sourcePreferences': {},
    'remoteSessions': False, 'remoteHosts': [],
    'autoGenerate': False, 'dailyLimit': None,
}


def data_directory():
    explicit = os.environ.get('TIDE_DATA_DIR') or os.environ.get('ZHIGENG_DATA_DIR')
    if explicit:
        return Path(explicit).expanduser().resolve()
    current = Path.home()/'.local/share/tide'
    legacy = Path.home()/'.local/share/zhigeng'
    if (legacy/'settings.json').is_file() and not (current/'settings.json').is_file():
        return legacy.resolve()
    # An installation/release folder alone is not a configured data directory.
    def configured(root):
        return (root/'settings.json').is_file() or (root/'skill/tide.db').is_file()
    return (legacy if configured(legacy) and not configured(current) else current).resolve()


def read_json(path, fallback):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return copy.deepcopy(fallback)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    raw = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    fd, temp = tempfile.mkstemp(prefix=path.name, suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(raw)
        for attempt in range(8 if os.name == 'nt' else 1):
            try:
                os.replace(temp, path)
                break
            except PermissionError:
                if os.name != 'nt' or attempt == 7:
                    raise
                time.sleep(0.015 * (attempt + 1))
    finally:
        if os.path.exists(temp):
            try: os.unlink(temp)
            except OSError: pass
    return raw


SOURCES = SESSION_SOURCES


class ConfigConflict(ValueError):
    pass


class LockBusyError(ValueError):
    """A short local transaction can be retried without restarting model work."""
    pass


@contextmanager
def file_lock(directory, name='.settings.lock'):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory/name).open('a+b') as stream:
        try: os.chmod(stream.name, 0o600)
        except OSError: pass
        if not Path(stream.name).stat().st_size:
            stream.write(b'0'); stream.flush()
        deadline = time.monotonic()+5
        while True:
            try:
                stream.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise LockBusyError('Another Tide process is saving. Try again shortly.')
                time.sleep(.025)
        try:
            yield
        finally:
            if os.name == 'nt':
                stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def validate_defaults(raw):
    if not isinstance(raw, dict) or set(raw)-set(DEFAULTS['defaults']):
        raise ValueError('Invalid recommendation-default field.')
    value = {**copy.deepcopy(DEFAULTS['defaults']), **raw}
    if type(value['count']) is not int or not 1 <= value['count'] <= 20:
        raise ValueError('Card count must be between 1 and 20.')
    if (not isinstance(value['types'], list) or not value['types'] or
            any(t not in ('knowledge', 'artifact', 'todo') for t in value['types'])):
        raise ValueError('Invalid card type.')
    value['types'] = list(dict.fromkeys(value['types']))
    for key in ('topics', 'excludeTopics'):
        terms = value[key]
        if (not isinstance(terms, list) or len(terms)>12 or
                any(not isinstance(t,str) or not t.strip() or len(t)>120 for t in terms)):
            raise ValueError('Provide at most 12 nonempty topic phrases.')
        value[key] = list(dict.fromkeys(t.strip() for t in terms))
    if value['language'] not in ('auto', 'zh-CN', 'en') or value['history'] not in ('project','all','off'):
        raise ValueError('Invalid language or history scope. Language must be auto, zh-CN or en; history must be project, all or off.')
    if not isinstance(value['project'], str) or len(value['project'])>2048 or '\x00' in value['project']:
        raise ValueError('Invalid project path.')
    return value


def validate_settings(values):
    if not isinstance(values, dict):
        raise ValueError('Configuration must be a JSON object.')
    values = dict(values)
    values.pop('reviewSnippets', None)
    if isinstance(values.get('defaults'), dict) and isinstance(values['defaults'].get('types'), list) and 'review' in values['defaults']['types']:
        values['defaults'] = {**values['defaults'], 'types':[t for t in values['defaults']['types'] if t != 'review'] or ['knowledge','artifact','todo']}
    value = copy.deepcopy(DEFAULTS)
    if 'provider' not in values:
        value['provider'] = default_provider()
    if 'sources' in values and 'offeredSources' not in values:
        # Saved before a source existed: offer it once, then respect the user's choice.
        value['offeredSources'] = ['Codex', 'Claude Code']
    value.update({k: v for k, v in values.items() if k in value})
    value['defaults'] = validate_defaults(value['defaults'])
    generation = value['generation']
    bounds = {'stockTarget': (1,None), 'maxWaves': (1,24), 'maxCallsPerJob': (1,1000)}
    if not isinstance(generation, dict) or set(generation) != set(bounds):
        raise ValueError('generation requires stockTarget, maxWaves and maxCallsPerJob.')
    for key, (low, high) in bounds.items():
        if type(generation[key]) is not int or generation[key] < low or (high is not None and generation[key] > high):
            raise ValueError('Invalid generation limit: '+key)
    if type(value['apiReasoningEffort']) is not bool or value['apiTokenParameter'] not in ('max_completion_tokens','max_tokens','omit'):
        raise ValueError('Invalid API parameter capabilities.')
    if type(value['apiMaxTokens']) is not int or not 1 <= value['apiMaxTokens'] <= 128000:
        raise ValueError('apiMaxTokens must be between 1 and 128000.')
    # Older defaults accidentally scoped Web requests to the server's cwd.
    if value['defaults']['history'] == 'project' and not value['defaults']['project']:
        value['defaults']['history'] = 'all'
    preferences = value['recommendationPreferences']
    if not isinstance(preferences, dict) or set(preferences) != {'prefer','less','exclude'}:
        raise ValueError('Recommendation preferences require prefer, less and exclude lists.')
    for effect, rows in preferences.items():
        if not isinstance(rows, list) or len(rows)>20 or any(not isinstance(t,str) or not t.strip() or len(t)>300 for t in rows):
            raise ValueError('Each preference list accepts up to 20 entries of 1–300 characters.')
        preferences[effect] = list(dict.fromkeys(t.strip() for t in rows))
    all_preferences = [t.casefold() for rows in preferences.values() for t in rows]
    if len(set(all_preferences)) != len(all_preferences):
        raise ValueError('A recommendation preference cannot appear in multiple lists.')
    if type(value['revision']) is not int or value['revision'] < 0:
        raise ValueError('Invalid settings revision.')
    if value['schemaVersion'] != 2:
        raise ValueError('Incompatible configuration version. Use a matching Tide version.')
    offered = value['offeredSources'] if isinstance(value['offeredSources'], list) else []
    if isinstance(value['sources'], list) and value['sources']:
        value['sources'] = list(dict.fromkeys([*value['sources'], *(s for s in SOURCES if s not in offered)]))
    value['offeredSources'] = list(SOURCES)
    if value['provider'] not in (*CLI_PROVIDERS, 'api') or value['mode'] not in ('auto', 'focused', 'balanced', 'explore'):
        raise ValueError('Choose a valid model provider and exploration mode.')
    for k, maximum in [('searchModel',120), ('model', 120), ('baseUrl', 500), ('keyEnv', 80), ('focus', 600), ('codexExecutable', 2048), ('traexExecutable', 2048)]:
        if not isinstance(value[k], str) or len(value[k]) > maximum:
            raise ValueError('A configuration field is too long or has an invalid format.')
        value[k] = value[k].strip()
    if type(value['searchConcurrency']) is not int or not 1 <= value['searchConcurrency'] <= 6:
        raise ValueError('searchConcurrency must be between 1 and 6.')
    if '\x00' in value['traexExecutable']:
        raise ValueError('The TraeX CLI path cannot contain a null character.')
    if '\x00' in value['codexExecutable']:
        raise ValueError('The Codex CLI path cannot contain a null character.')
    if value['reasoningEffort'] not in ('low', 'medium', 'high'):
        raise ValueError('Choose a valid reasoning effort.')
    if value['provider'] == 'codex' and not value['model']:
        value['model'] = DEFAULTS['model']
    u = urlsplit(value['baseUrl'])
    if not u.hostname or u.username or u.password or u.query or u.fragment or not (u.scheme == 'https' or (u.scheme == 'http' and u.hostname in ('localhost', '127.0.0.1', '::1'))):
        raise ValueError('Use an HTTPS API URL (HTTP is allowed for localhost). Do not include credentials in the URL.')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}', value['keyEnv']):
        raise ValueError('Enter the name of the environment variable containing your API key.')
    if value['provider'] == 'api' and not value['model']:
        raise ValueError('Enter a model name for the API connection.')
    if not isinstance(value['sources'], list) or any(x not in SOURCES for x in value['sources']):
        raise ValueError('Invalid session source.')
    for key, limit in [('excludedProjects', 150), ('selectedIds', 18)]:
        xs = value[key]
        if key == 'selectedIds' and xs is None:
            continue
        if not isinstance(xs, list) or len(xs) > limit or any(not isinstance(x, str) or len(x) > 500 for x in xs):
            raise ValueError('Invalid source selection. Select at most 18 sessions.')
    if (not isinstance(value['remoteHosts'], list) or len(value['remoteHosts']) > 8
            or any(not isinstance(alias, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', alias)
                   for alias in value['remoteHosts'])):
        raise ValueError('Select at most eight valid SSH aliases.')
    value['remoteHosts'] = list(dict.fromkeys(value['remoteHosts']))
    for key in ('onboarded', 'external', 'socialSearch', 'siteMining', 'remoteSessions', 'autoGenerate', 'structuredOutput'):
        if not isinstance(value[key], bool):
            raise ValueError('A configuration switch must be a boolean.')
    if not isinstance(value['sourcePreferences'],dict) or len(value['sourcePreferences'])>500 or any(not isinstance(k,str) or len(k)>253 or v not in ('enabled','disabled','removed') for k,v in value['sourcePreferences'].items()):
        raise ValueError('Invalid discovered-source preferences.')
    if not isinstance(value['disabledFeeds'],list) or len(value['disabledFeeds'])>300 or any(not isinstance(x,str) or not re.fullmatch(r'[a-z0-9-]{1,100}',x) for x in value['disabledFeeds']):
        raise ValueError('Invalid public source selection.')
    value['disabledFeeds']=list(dict.fromkeys(value['disabledFeeds']))
    if value['dailyLimit'] is not None and (type(value['dailyLimit']) is not int or value['dailyLimit'] < 1):
        raise ValueError('Choose unlimited or enter a positive whole number of batches.')
    # Retired per-session pins must not keep restricting the automatic feed.
    value['selectedIds'] = None
    return value


class SettingsStore:
    """One authoritative file; every read is fresh, every patch merges under a process lock."""
    def __init__(self, directory=None):
        self.directory = Path(directory) if directory else data_directory()
        self.lock = threading.RLock()

    def get(self):
        with self.lock:
            path = self.directory/'settings.json'
            if not path.exists():
                return validate_settings({})
            try:
                return validate_settings(json.loads(path.read_text(encoding='utf-8')))
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise ValueError('The settings file is corrupted. Preserve it and restore a backup.') from None

    def update(self, patch, expected_revision=None):
        if not isinstance(patch, dict):
            raise ValueError('The settings patch must be a JSON object.')
        if expected_revision is not None and type(expected_revision) is not int:
            raise ValueError('Invalid settings revision.')
        with self.lock, file_lock(self.directory):
            current = self.get()
            if expected_revision is not None and current['revision'] != expected_revision:
                raise ConfigConflict('Settings changed elsewhere. Reload before saving.')
            patch = {k: v for k, v in patch.items() if k not in ('revision', 'schemaVersion', 'starterTopics')}
            if 'defaults' in patch:
                if not isinstance(patch['defaults'], dict):
                    raise ValueError('Invalid recommendation defaults.')
                patch['defaults'] = {**current['defaults'], **patch['defaults']}
            if 'generation' in patch:
                if not isinstance(patch['generation'], dict): raise ValueError('generation must be an object.')
                patch['generation'] = {**current['generation'], **patch['generation']}
            if 'sourcePreferences' in patch:
                if not isinstance(patch['sourcePreferences'],dict): raise ValueError('Invalid discovered-source preferences.')
                patch['sourcePreferences']={**current['sourcePreferences'],**patch['sourcePreferences']}
            value = validate_settings({**current, **patch})
            value['revision'] = current['revision']+1
            write_json(self.directory/'settings.json', value)
            return copy.deepcopy(value)

    def preference(self, effect, text, remove=False):
        if effect not in ('prefer', 'less', 'exclude') or not isinstance(text, str) or not text.strip():
            raise ValueError('Invalid recommendation preferences.')
        text = text.strip()
        for _ in range(3):
            current = self.get()
            preferences = current['recommendationPreferences']
            # Re-adding the same subject at another strength replaces the previous choice.
            for rows in preferences.values():
                rows[:] = [t for t in rows if t.casefold() != text.casefold()]
            if not remove: preferences[effect].append(text)
            try: return self.update({'recommendationPreferences': preferences}, current['revision'])
            except ConfigConflict: continue
        raise ConfigConflict('The configuration version changed. Retry the request.')

    def set(self, key, value, expected_revision=None):
        parts = key.split('.')
        if parts[0] not in DEFAULTS or parts[0] in ('revision','schemaVersion') or len(parts)>2:
            raise ValueError('Unknown or read-only setting.')
        if len(parts)==2:
            if parts[0] not in ('defaults','generation') or parts[1] not in DEFAULTS[parts[0]]:
                raise ValueError('Unknown setting.')
            return self.update({parts[0]:{parts[1]:value}}, expected_revision)
        return self.update({key:value}, expected_revision)


def permitted_sources(request, cfg):
    requested = request.get('sources')
    return [source for source in cfg['sources'] if requested is None or source in requested]
