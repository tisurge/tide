"""Detached refill worker lifecycle; delivery and generation communicate through the ledger."""
import os
import time
from concurrent.futures import ThreadPoolExecutor

from tide.core.capacity import BudgetExhaustedError, remaining_calls
from tide.core.feed_policy import LOW_WATER, MAX_REFILL_BATCHES, REFILL_SIZE
from tide.core.generation_budget import reserve
from tide.core.job_registry import WorkerHeartbeat
from tide.core.job_state import RETRY_SECONDS
from tide.core.ledger import state_lock
from tide.core.settings import LockBusyError, SettingsStore


def _channel_available(store, state, scope, job, *, balance=True):
    return len(store.job_inventory(state, scope, job, balance=balance))


def run_job(store, job_id, generator=None):
    """Executed only in the detached worker; tests may inject a model transport."""
    claimed = store.job_update(job_id, expected='queued', status='running', pid=os.getpid(), startedAt=time.time(), stage='preparing')
    if not claimed:
        return
    scope, job = claimed
    heartbeat = WorkerHeartbeat(lambda: store.job_update(job_id), 2)
    stop = heartbeat.__enter__()
    understanding_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='tide-understanding-update')
    store.understanding_executor = understanding_executor
    store._background_analysis_models = []
    progress = {'generated': 0, 'waves': 0, 'rounds': 0, 'calls': [], 'rejections': {}, 'warnings': []}

    def lost_claim():
        if generator is None:
            from tide.core.providers import stop_models
            stop_models()

    def collect_analysis_calls():
        for client in store._background_analysis_models:
            for call in client.calls:
                if call.get('startedAt') is not None and any(
                    old.get('startedAt') == call['startedAt'] and old.get('stage') == call.get('stage')
                    for old in progress['calls']
                ):
                    continue
                progress['calls'].append(call)

    prepared_parts = None
    cont_claim = None
    cont_handled = False
    try:
        delay = job.get('notBefore', 0) - time.time()
        if delay > 0:
            if not store.job_update(job_id, stage='cooldown') or stop.wait(delay):
                return
            if not store.job_update(job_id, stage='preparing'):
                return
        from tide.recommendation.generation.material_pool import MaterialPool
        from tide.recommendation.generation.skill_generation import generate_shards, generate_wave, prepare_batches
        if generator is None:
            from tide.core.clients import execution_settings
            from tide.core.providers import ModelClient
            exec_cfg = execution_settings(SettingsStore(store.settings_directory).get(), job['request'], store.settings_directory)
            ModelClient(exec_cfg).require_cli()
        target = job.get('target', SettingsStore(store.settings_directory).get()['generation']['stockTarget'])
        stock_target = target
        stop_reason = None
        first_batch = max(1, min(20, job['request'].get('count', 5)))
        recovery_attempts = 0
        tried_sessions = set()
        tried_materials = set()
        if job.get('refreshOnly'):
            store.understanding_executor = None
            prepared_parts = prepare_batches(store, job, scope, [first_batch])
            store.understanding_executor = understanding_executor
            version = prepared_parts[0].get('understanding', {}).get('version') if prepared_parts else None
            state = store.state()
            live_job = state.get('jobs', {}).get(store.job_key(scope, job['request']), job)
            if not isinstance(live_job, dict) or live_job.get('id') != job_id:
                live_job = job
            available = _channel_available(store, state, scope, live_job)
            previous = state.get('stockUnderstanding', {}).get(scope)
            if version == previous and live_job.get('refreshOnly') and available >= stock_target:
                for part in prepared_parts:
                    MaterialPool(store.settings_directory).finish(part['materials'], part.get('poolOwner'), failed=True)
                prepared_parts = []
                target = stock_target
                stop_reason = 'interests_unchanged'
            elif live_job.get('refreshOnly'):
                target = max(stock_target, available + first_batch)
            else:
                target = stock_target
            store.job_update(job_id, message='Checking new interests; saved recommendations remain available.')

        for wave in range(min(MAX_REFILL_BATCHES, SettingsStore(store.settings_directory).get()['generation']['maxWaves'])):
            if store.scope(job['request']) != scope:
                raise ValueError('Source or project scope changed. This refill was cancelled.')
            loop_state = store.state()
            live_job = loop_state.get('jobs', {}).get(store.job_key(scope, job['request']), job)
            if not isinstance(live_job, dict) or live_job.get('id') != job_id:
                live_job = job
            available = _channel_available(store, loop_state, scope, live_job)
            if not live_job.get('refreshOnly'):
                target = stock_target
            if available >= target:
                stop_reason = stop_reason or 'stock_filled'
                break
            rem_calls = remaining_calls()
            if rem_calls is not None and rem_calls < 3:
                stop_reason = 'budget_reached'
                progress['error'] = 'This run reached its per-job model request budget. Existing cards remain available.'
                break
            stop_reason = None
            progress['waves'] = wave + 1
            if not store.job_update(job_id, stage='preparing', waves=wave + 1):
                lost_claim()
                return
            reserve(store, job_id + ':' + str(wave), 'cards')
            batch_request = {**job['request'], '_triedSessionIds': sorted(tried_sessions), '_triedMaterialIds': sorted(tried_materials)}
            bootstrap = available < first_batch
            low_stock = available < LOW_WATER
            bootstrap_count = min(REFILL_SIZE, (first_batch * 3 + 1) // 2)
            batch_count = min(bootstrap_count if bootstrap else REFILL_SIZE, target - available)
            batch_job = {**job, 'request': batch_request, 'count': batch_count, 'bootstrap': bootstrap, 'lowStock': low_stock}
            if not store.job_update(job_id, productionPhase='first_batch' if bootstrap else 'reserve', firstBatchTarget=first_batch):
                lost_claim()
                return
            if not store.job_update(job_id, stage='generating', available=available):
                lost_claim()
                return
            if prepared_parts:
                results = generate_shards(store, batch_job, scope, parts=prepared_parts)
                prepared_parts = None
            else:
                results = [generator(store, batch_job, scope)] if generator else generate_wave(store, batch_job, scope)
            wave_error = None
            wave_generated = 0
            selection_shortfall = False
            review_shortfall = False
            understanding_retry = False
            fresh_materials = False
            for result in results:
                if result.get('sessionSelectionRestarted'):
                    tried_sessions.clear()
                tried_sessions.update(result.get('sessionIds', []))
                fresh_materials |= bool(set(result.get('materialIds', [])) - tried_materials)
                tried_materials.update(result.get('materialIds', []))
                if result.get('generated') and result.get('understandingVersion'):
                    try:
                        with state_lock(store.directory):
                            state = store.state()
                            if any(j.get('id') == job_id and j.get('status') == 'running' for j in state.get('jobs', {}).values()):
                                state.setdefault('stockUnderstanding', {})[scope] = result['understandingVersion']
                                store.save(state)
                    except LockBusyError:
                        pass
                if result.get('supply'):
                    progress['supply'] = result['supply']
                selection_shortfall |= result.get('shortfallCode') in ('no_session_anchors', 'no_related_materials', 'candidates_exhausted', 'batch_empty')
                review_shortfall |= bool(result.get('reviewShortfall'))
                understanding_retry |= bool(result.get('understandingRetry'))
                if result.get('diagnostics'):
                    progress.setdefault('waveDiagnostics', []).append({'wave': wave + 1, **result['diagnostics']})
                progress['waves'] = wave + 1
                progress['rounds'] += 1
                progress['generated'] += result.get('generated', 0)
                wave_generated += result.get('generated', 0)
                progress['calls'].extend(result.get('calls', []))
                if result.get('model'):
                    progress['model'] = result['model']
                progress['warnings'] = list(dict.fromkeys([*progress['warnings'], *result.get('warnings', [])]))[:6]
                for reason, count in result.get('rejections', {}).items():
                    progress['rejections'][reason] = progress['rejections'].get(reason, 0) + count
                try:
                    if not store.job_update(job_id, **progress):
                        lost_claim()
                        return
                except LockBusyError:
                    pass
                if not result.get('generated'):
                    wave_error = result.get('error', 'No more cards are available in the permitted scope. Published results are preserved.')
                    if result.get('failure'):
                        progress['failure'] = result['failure']
            if wave_generated:
                recovery_attempts = 0
                if job.get('refreshOnly'):
                    live_state = store.state()
                    live_job = live_state.get('jobs', {}).get(store.job_key(scope, job['request']), job)
                    if not isinstance(live_job, dict) or live_job.get('id') != job_id:
                        live_job = job
                    ready = _channel_available(store, live_state, scope, live_job)
                    if live_job.get('refreshOnly') and ready >= stock_target:
                        stop_reason = 'interests_updated'
                        break
                    target = stock_target
            if wave_error and wave_generated:
                continue
            if wave_error:
                if (selection_shortfall or review_shortfall) and fresh_materials:
                    continue
                recoverable = understanding_retry or selection_shortfall or review_shortfall or any(
                    reason in wave_error.lower() for reason in (
                        'preference', 'editorial review', 'source support', 'structured result',
                        'candidates did not pass validation', 'candidates failed validation',
                        '偏好检查', '偏好排除', '当前偏好检查', '偏好已变化', '候选未通过校验',
                    )
                )
                if recoverable and recovery_attempts < 2:
                    recovery_attempts += 1
                    delay = max(
                        2 ** recovery_attempts,
                        min(60, progress.get('supply', {}).get('searchRetryAt', 0) - time.time()),
                        min(120, progress.get('supply', {}).get('understandingRetryAt', 0) - time.time()),
                    )
                    try:
                        if not store.job_update(
                            job_id, recoveryAttempts=recovery_attempts,
                            message='This wave did not fill the inventory; retrying with a fresh bounded selection.',
                        ):
                            lost_claim()
                            return
                    except LockBusyError:
                        pass
                    if stop.wait(delay):
                        return
                    continue
                progress['error'] = wave_error
                if 'model request budget exhausted' in wave_error.lower():
                    stop_reason = 'budget_reached'
                else:
                    stop_reason = 'sample_empty' if selection_shortfall else 'generation_error'
                break
        else:
            stop_reason = 'wave_limit'

        understanding_executor.shutdown(wait=True)
        collect_analysis_calls()
        heartbeat.__exit__()
        with store.transaction() as state:
            live_job = state.get('jobs', {}).get(store.job_key(scope, job['request']), job)
            if not isinstance(live_job, dict) or live_job.get('id') != job_id:
                live_job = job
            available = _channel_available(store, state, scope, live_job)
            stored = _channel_available(store, state, scope, live_job, balance=False)
            progress.update(storedAvailable=stored, heldForBalance=max(0, stored - available), sourcePolicyVersion=2)
            success = available >= stock_target and (
                not live_job.get('refreshOnly') or stop_reason in ('interests_updated', 'interests_unchanged', 'stock_filled')
            )
            status = 'completed' if success else 'partial' if (available or progress['generated']) else 'failed'
            if success:
                stop_reason = stop_reason if stop_reason in ('interests_updated', 'interests_unchanged') else 'stock_filled'
                progress.pop('error', None)
                progress.pop('failure', None)
            elif stop_reason in ('stock_filled', 'interests_updated', 'interests_unchanged'):
                stop_reason = 'stock_changed'
            if not success and stop_reason == 'wave_limit' and 'error' not in progress:
                progress['error'] = 'This run reached its preparation wave limit. Existing cards remain available; a later attempt can continue.'
            progress.update(target=stock_target, stopReason=stop_reason, stage='finished')
            store.queue.registry.update_in_transaction(
                state, job_id, **progress, status=status, available=available,
                finishedAt=time.time(), retryAt=0 if status == 'completed' else time.time() + RETRY_SECONDS,
            )
            if generator is None:
                from tide.feed.refill_continuation import prepare_continue_in_state
                _, cont_claim = prepare_continue_in_state(store, state, job_id, scope, job['request'], automatic=True)
                cont_handled = True
        if cont_claim is not None:
            store.queue.launch_prepared(cont_claim, store.launch)
            cont_claim = None
    except Exception as error:
        understanding_executor.shutdown(wait=True, cancel_futures=True)
        collect_analysis_calls()
        heartbeat.__exit__()
        from tide.core.job_state import failure_details
        is_budget = (
            isinstance(error, BudgetExhaustedError)
            or 'model request budget exhausted' in str(error).lower()
        )
        end_reason = 'budget_reached' if is_budget else 'generation_error'
        end_fields = (
            {'error': 'This run reached its per-job model request budget. Existing cards remain available.'}
            if is_budget else failure_details(error, 'refill')
        )
        for attempt in range(3):
            try:
                store.job_update(
                    job_id,
                    **{**progress, **end_fields, 'stopReason': end_reason, 'stage': 'finished'},
                    status='partial' if progress['generated'] else 'failed',
                    finishedAt=time.time(), retryAt=time.time() + RETRY_SECONDS,
                )
                break
            except LockBusyError:
                if attempt < 2:
                    time.sleep(0.25)
    finally:
        if prepared_parts:
            try:
                from tide.recommendation.generation.material_pool import MaterialPool
                pool = MaterialPool(store.settings_directory)
                for part in prepared_parts:
                    pool.finish(part.get('materials', []), part.get('poolOwner'), failed=True)
            except Exception:
                pass
            prepared_parts = []
        understanding_executor.shutdown(wait=True, cancel_futures=True)
        store.understanding_executor = None
        heartbeat.__exit__()
        if not cont_handled:
            from tide.feed.refill_continuation import continue_refill
            try:
                continue_refill(store, job_id, scope, job['request'], automatic=generator is None)
            except LockBusyError:
                pass
