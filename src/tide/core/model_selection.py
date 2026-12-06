"""Install-time and self-healing lightweight model selection with deterministic fallback."""
import json
import os
import signal
import subprocess
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from tide.core.clients import CLI_PROVIDERS, codex_executable, traex_executable, traex_home
from tide.core.settings import file_lock, read_json, write_json
from tide.core.traex_search import DISABLED_FEATURES

AUTO_MODELS_FILE = 'auto-models.json'
SELECTION_POLICY_VERSION = 3
_ATTEMPTED_LOCK = threading.Lock()
_ATTEMPTED_KEYS = set()
PROBE_PROMPT = 'Return {"ok":true}. No user data is included.'
PROBE_SCHEMA = {
    'type': 'object',
    'properties': {'ok': {'type': 'boolean'}},
    'required': ['ok'],
    'additionalProperties': False,
}
SELECTION_INSTRUCTIONS = """Select up to 3 models from the catalog below, ordered from best (#1) to #3, for Tide's background recommendation pipeline (batch reading comprehension, short multilingual recommendation writing in Chinese and English, and factual quote verification).

Selection criteria (in priority order):
1. Prefer lightweight, low-cost, fast general-purpose models (for example Flash, Turbo, Mini, Nano, Lite, Luna, Haiku, Fast, or descriptions mentioning fast, affordable, low cost, or efficient).
2. Strongly prefer models that support low or disabled reasoning (defaultReasoningEffort is "none", "minimal", or "low", or supportedReasoningEfforts explicitly includes "low", "minimal", or "none"). Avoid models whose defaultReasoningEffort is "high", "xhigh", or "max" without an explicit low/minimal/none option in supportedReasoningEfforts, because they burn excessive hidden reasoning tokens on batch JSON tasks.
3. Prefer stable current-generation models over Legacy, Previous generation, deprecated, beta, or dogfooding models when a stable current-generation lightweight model exists.
4. Prefer natural general-purpose prose models over narrow code-only models (such as *-Code) unless no general lightweight model is available; avoid expensive slow flagship reasoning models (such as Pro, Astra, Opus, Ultra, Max, or Evolving).
5. Avoid heavily congested models when loadPercent is above 100.

Return ONLY a strict JSON object {"candidates": [...]} with no extra prose or markdown.

Available catalog:
"""


def _supports_light_reasoning(entry):
    """Return False when a catalog model defaults to heavy reasoning without advertising a light effort."""
    if not isinstance(entry, dict):
        return True
    default_effort = str(entry.get('defaultReasoningEffort') or '').strip().lower()
    if default_effort not in ('high', 'xhigh', 'max'):
        return True
    efforts = {str(e).strip().lower() for e in (entry.get('supportedReasoningEfforts') or ()) if e}
    return bool(efforts & {'none', 'minimal', 'low'})


def _is_beta_or_legacy(entry):
    """Return True when catalog metadata marks a model as beta, preview, dogfooding, or legacy."""
    if not isinstance(entry, dict):
        return False
    blob = ' '.join(str(entry.get(k) or '') for k in ('id', 'displayName', 'description', 'hint')).lower()
    return any(tok in blob for tok in ('beta', 'legacy', 'previous generation', 'deprecated', 'dogfooding', 'preview', 'experimental'))


def _is_lightweight_tier(entry):
    """Return True when catalog metadata signals a fast/lightweight model tier."""
    if not isinstance(entry, dict):
        return False
    blob = ' '.join(str(entry.get(k) or '') for k in ('id', 'displayName', 'description')).lower()
    return any(tok in blob for tok in ('flash', 'mini', 'nano', 'lite', 'luna', 'haiku', 'fast', 'turbo', 'affordable', 'low cost', 'efficient'))


def _catalog_preference_key(entry):
    """Deterministic tie-break favoring light-reasoning, stable, fast-tier, uncongested models."""
    load = entry.get('loadPercent') if isinstance(entry, dict) else None
    congested = isinstance(load, (int, float)) and load > 100
    return (
        not _supports_light_reasoning(entry),
        _is_beta_or_legacy(entry),
        not _is_lightweight_tier(entry),
        congested,
    )


def _store_path(settings_directory):
    return Path(settings_directory) / AUTO_MODELS_FILE


def _attempt_key(settings_directory, provider):
    try:
        resolved = str(Path(settings_directory).resolve())
    except OSError:
        resolved = str(settings_directory)
    return (resolved, provider)


def reset_selection_attempts():
    """Clear in-process negative selection cache (used by tests and explicit retries)."""
    with _ATTEMPTED_LOCK:
        _ATTEMPTED_KEYS.clear()


@contextmanager
def _selection_lock(directory, timeout=60):
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / '.auto-model.lock').open('a+b') as stream:
        os.chmod(stream.name, 0o600)
        if not Path(stream.name).stat().st_size:
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        deadline = time.monotonic() + timeout
        while True:
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(.05)
        try:
            yield True
        finally:
            if os.name == 'nt':
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _valid_model_name(value):
    return (isinstance(value, str) and 0 < len(value.strip()) <= 120
            and '\x00' not in value and '\n' not in value and '\r' not in value)


def read_auto_model(settings_directory, provider):
    if not settings_directory or provider not in CLI_PROVIDERS:
        return None
    data = read_json(_store_path(settings_directory), {})
    if not isinstance(data, dict):
        return None
    providers = data.get('providers')
    if not isinstance(providers, dict):
        return None
    entry = providers.get(provider)
    if not isinstance(entry, dict) or not _valid_model_name(entry.get('model')):
        return None
    if int(entry.get('policyVersion') or 1) < SELECTION_POLICY_VERSION:
        return None
    return {**entry, 'model': entry['model'].strip()}


def save_auto_model(settings_directory, provider, entry):
    if not settings_directory or provider not in CLI_PROVIDERS:
        return None
    persisted = {**entry, 'policyVersion': int(entry.get('policyVersion') or SELECTION_POLICY_VERSION)}
    root = Path(settings_directory)
    with file_lock(root):
        path = _store_path(root)
        data = read_json(path, {})
        if not isinstance(data, dict):
            data = {}
        providers = data.get('providers') if isinstance(data.get('providers'), dict) else {}
        providers = {**providers, provider: persisted}
        write_json(path, {'formatVersion': 1, 'providers': providers})
    return persisted


def invalidate_auto_model(settings_directory, provider):
    if not settings_directory or provider not in CLI_PROVIDERS:
        return
    with _ATTEMPTED_LOCK:
        _ATTEMPTED_KEYS.discard(_attempt_key(settings_directory, provider))
    root = Path(settings_directory)
    path = _store_path(root)
    if not path.exists():
        return
    with file_lock(root):
        data = read_json(path, {})
        providers = data.get('providers') if isinstance(data, dict) else None
        if isinstance(providers, dict) and provider in providers:
            updated = {k: v for k, v in providers.items() if k != provider}
            write_json(path, {'formatVersion': 1, 'providers': updated})


def eligible_catalog_models(raw_items):
    """Filter raw app-server model/list rows down to usable text generation models."""
    seen = set()
    catalog = []
    for row in raw_items or []:
        if not isinstance(row, dict) or row.get('hidden') is True:
            continue
        if 'configName' in row and not row.get('configName'):
            continue
        if str(row.get('modelFamily') or '').lower() == 'generic':
            continue
        modalities = row.get('inputModalities')
        if isinstance(modalities, list) and modalities and 'text' not in modalities:
            continue
        bm = row.get('businessMetadata') if isinstance(row.get('businessMetadata'), dict) else {}
        if bm.get('is_internal_usage_limit') is True or bm.get('is_l4_repo_restricted') is True:
            continue
        model_id = str(row.get('configName') or row.get('id') or row.get('model') or '').strip()
        if not _valid_model_name(model_id) or model_id in seen:
            continue
        seen.add(model_id)
        efforts = [str(item.get('reasoningEffort'))
                   for item in (row.get('supportedReasoningEfforts') or [])
                   if isinstance(item, dict) and item.get('reasoningEffort')]
        nux = row.get('availabilityNux') if isinstance(row.get('availabilityNux'), dict) else {}
        load = bm.get('load') if isinstance(bm.get('load'), dict) else {}
        entry = {
            'id': model_id,
            'displayName': str(row.get('displayName') or model_id)[:80],
            'description': str(row.get('description') or '')[:200],
            'isDefault': bool(row.get('isDefault') or bm.get('backend_is_default')),
        }
        if row.get('modelFamily'):
            entry['family'] = str(row['modelFamily'])[:40]
        if nux.get('message'):
            entry['hint'] = str(nux['message'])[:160]
        if row.get('defaultReasoningEffort'):
            entry['defaultReasoningEffort'] = str(row['defaultReasoningEffort'])[:20]
        if efforts:
            entry['supportedReasoningEfforts'] = efforts[:8]
        if isinstance(load.get('load_percent'), (int, float)):
            entry['loadPercent'] = load['load_percent']
        catalog.append(entry)
        if len(catalog) >= 40:
            break
    return catalog


def list_catalog_models(executable, provider, timeout=35):
    """Query live model/list over app-server stdio without making any model call."""
    if not executable or provider not in CLI_PROVIDERS:
        return []
    try:
        help_probe = subprocess.run(
            [executable, 'app-server', '--help'],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=5,
        )
        if help_probe.returncode != 0:
            return []
    except (OSError, subprocess.TimeoutExpired):
        return []
    with tempfile.TemporaryDirectory(prefix='tide-models-') as tmp:
        tmp_path = Path(tmp)
        env = dict(os.environ)
        if provider == 'traex':
            (tmp_path / 'resources').mkdir(mode=0o700)
            env.update(TRAECLI_HOME=str(traex_home()), TRAE_HOME=str(tmp_path / 'resources'))
            args = [executable, 'app-server', '--stdio',
                    '-c', 'sqlite_home=' + json.dumps(str(tmp_path / 'state'))]
            for feature in DISABLED_FEATURES:
                args += ['--disable', feature]
        else:
            args = [executable, 'app-server']
            if b'--stdio' in (help_probe.stdout or b''):
                args.append('--stdio')
            args += ['-c', 'sqlite_home=' + json.dumps(str(tmp_path / 'state'))]
        deadline = time.monotonic() + timeout
        raw_rows = []
        cursors = set()
        finished = threading.Event()
        lines = []
        cond = threading.Condition()
        with ExitStack() as stack:
            process = subprocess.Popen(
                args, cwd=tmp, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
                start_new_session=(os.name != 'nt'),
            )
            stack.callback(process.stderr.close)

            def reader():
                try:
                    while not finished.is_set():
                        line = process.stdout.readline()
                        if not line:
                            break
                        with cond:
                            lines.append(line)
                            cond.notify_all()
                except (OSError, ValueError):
                    pass
                finally:
                    with cond:
                        lines.append(None)
                        cond.notify_all()

            thread = threading.Thread(target=reader, daemon=True)
            thread.start()

            def send(method, params, req_id=None):
                payload = {'method': method, 'params': params}
                if req_id is not None:
                    payload['id'] = req_id
                process.stdin.write(json.dumps(payload) + '\n')
                process.stdin.flush()

            try:
                send('initialize', {'clientInfo': {'name': 'tide', 'version': '1'},
                                    'capabilities': {'experimentalApi': True}}, 1)
                init_done = False
                idx = 0
                while True:
                    phase_deadline = deadline if init_done else min(deadline, time.monotonic() + 8)
                    if time.monotonic() >= phase_deadline:
                        break
                    with cond:
                        while idx >= len(lines):
                            remaining = phase_deadline - time.monotonic()
                            if remaining <= 0:
                                break
                            cond.wait(min(.2, remaining))
                        if idx >= len(lines):
                            break
                        line = lines[idx]
                        idx += 1
                    if line is None:
                        break
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    if event.get('error'):
                        return []
                    if event.get('id') == 1:
                        init_done = True
                        send('initialized', {})
                        send('model/list', {'includeHidden': False}, 2)
                    elif event.get('id') == 2:
                        result = event.get('result') if isinstance(event.get('result'), dict) else {}
                        data = result.get('data')
                        if isinstance(data, list):
                            raw_rows.extend(data)
                        cursor = result.get('nextCursor')
                        if cursor and isinstance(cursor, str) and cursor not in cursors and len(cursors) < 10:
                            cursors.add(cursor)
                            send('model/list', {'includeHidden': False, 'cursor': cursor}, 2)
                            continue
                        break
            except (OSError, ValueError):
                return []
            finally:
                finished.set()
                if process.poll() is None:
                    try:
                        if os.name != 'nt':
                            os.killpg(process.pid, signal.SIGTERM)
                        else:
                            process.terminate()
                        process.wait(timeout=2)
                    except (ProcessLookupError, subprocess.TimeoutExpired, OSError):
                        if process.poll() is None:
                            try:
                                if os.name != 'nt':
                                    os.killpg(process.pid, signal.SIGKILL)
                                else:
                                    process.kill()
                                process.wait(timeout=1)
                            except (ProcessLookupError, subprocess.TimeoutExpired, OSError):
                                pass
                thread.join(timeout=1)
                for stream in (process.stdin, process.stdout):
                    try:
                        stream.close()
                    except OSError:
                        pass
        return eligible_catalog_models(raw_rows)


def select_lightweight_model(settings_directory, settings, provider, cli_runner, force=False, executable=None):
    """Select and persist a verified lightweight model, returning None to trigger default fallback."""
    if not settings_directory or provider not in CLI_PROVIDERS:
        return None
    key = _attempt_key(settings_directory, provider)
    if not force:
        existing = read_auto_model(settings_directory, provider)
        if existing:
            return existing
        with _ATTEMPTED_LOCK:
            if key in _ATTEMPTED_KEYS:
                return None
    with _selection_lock(settings_directory) as locked:
        if not locked:
            return read_auto_model(settings_directory, provider)
        if not force:
            existing = read_auto_model(settings_directory, provider)
            if existing:
                return existing
            with _ATTEMPTED_LOCK:
                if key in _ATTEMPTED_KEYS:
                    return None
        selected = _perform_selection(settings_directory, settings, provider, cli_runner, executable=executable)
        with _ATTEMPTED_LOCK:
            if selected:
                _ATTEMPTED_KEYS.discard(key)
            else:
                _ATTEMPTED_KEYS.add(key)
        return selected


def _perform_selection(settings_directory, settings, provider, cli_runner, executable=None):
    executable = executable or (traex_executable(settings) if provider == 'traex' else codex_executable(settings))
    if not executable:
        return None
    catalog = list_catalog_models(executable, provider)
    if not catalog:
        return None
    valid_ids = [item['id'] for item in catalog]
    if len(valid_ids) == 1:
        ranked = valid_ids
    else:
        catalog_by_id = {item['id']: item for item in catalog}
        selector_model = next((item['id'] for item in catalog if item.get('isDefault')), '')
        alt_selector = next(
            (item['id'] for item in sorted(catalog, key=_catalog_preference_key)
             if item['id'] != selector_model),
            '',
        )
        selector_models = [selector_model] + ([alt_selector] if alt_selector else [])
        schema = {
            'type': 'object',
            'properties': {
                'candidates': {
                    'type': 'array',
                    'items': {'type': 'string', 'enum': valid_ids},
                    'minItems': 1,
                    'maxItems': min(3, len(valid_ids)),
                },
            },
            'required': ['candidates'],
            'additionalProperties': False,
        }
        prompt = SELECTION_INSTRUCTIONS + json.dumps(catalog, ensure_ascii=False)
        ranked = []
        for sel in selector_models:
            try:
                raw, _, _ = cli_runner(sel, prompt, schema, 50)
            except (RuntimeError, OSError, ValueError):
                continue
            candidates = raw.get('candidates') if isinstance(raw, dict) else None
            if isinstance(candidates, list):
                ranked = list(dict.fromkeys(c for c in candidates if c in valid_ids))[:3]
                if ranked:
                    break
        if not ranked:
            return None
        ranked = sorted(ranked, key=lambda cid: _catalog_preference_key(catalog_by_id.get(cid)))
    fallback_heavy = None
    for candidate in ranked:
        probe_started = time.monotonic()
        try:
            probe_out, _, usage = cli_runner(candidate, PROBE_PROMPT, PROBE_SCHEMA, 35)
        except (RuntimeError, OSError, ValueError):
            continue
        probe_seconds = round(time.monotonic() - probe_started, 2)
        if not isinstance(probe_out, dict) or probe_out.get('ok') is not True:
            continue
        reasoning_tokens = (usage or {}).get('reasoning_output_tokens', 0) if isinstance(usage, dict) else 0
        if ((isinstance(reasoning_tokens, (int, float)) and reasoning_tokens > 1500)
                or probe_seconds > 25.0) and len(ranked) > 1:
            if fallback_heavy is None:
                fallback_heavy = candidate
            continue
        entry = {
            'model': candidate,
            'selectedAt': round(time.time(), 3),
            'source': 'catalog_llm',
            'candidates': ranked,
            'policyVersion': SELECTION_POLICY_VERSION,
            'probeSeconds': probe_seconds,
        }
        return save_auto_model(settings_directory, provider, entry)
    if fallback_heavy is not None:
        entry = {
            'model': fallback_heavy,
            'selectedAt': round(time.time(), 3),
            'source': 'catalog_llm',
            'candidates': ranked,
            'policyVersion': SELECTION_POLICY_VERSION,
        }
        return save_auto_model(settings_directory, provider, entry)
    return None
