"""Continue productive bounded runs strictly out-of-lock without depending on a browser."""
import time

from tide.core.feed_policy import MAX_CONTINUATIONS
from tide.core.ledger import state_lock
from tide.core.settings import DEFAULT_STOCK_TARGET, SettingsStore


def prepare_continue_in_state(store, state, job_id, scope, request, automatic=True):
    """Persist a successor claim inside state_lock; caller launches outside state_lock."""
    old = state.get('jobs', {}).get(store.job_key(scope, request), {})
    if old.get('id') != job_id or old.get('status') not in ('completed', 'partial', 'failed'):
        return None, None
    pending = old.get('pendingRequest')
    empty_sample = old.get('stopReason') == 'sample_empty'
    renewable = empty_sample and (
        request.get('history') != 'off' or
        (request.get('external') != 'off' and SettingsStore(store.settings_directory).get()['external'])
    )
    productive_wave = (
        (old.get('stopReason') == 'wave_limit' or renewable) and old.get('generated', 0) > 0
        and old['status'] != 'failed' and not old.get('refreshOnly')
    )
    can_continue = (
        automatic and (productive_wave or old.get('stopReason') == 'stock_changed')
        and old.get('continuationCount', 0) < MAX_CONTINUATIONS
    )
    if not pending and not can_continue:
        return None, None
    request = pending or request
    primary_channel = old.get('pendingChannel') or old.get('channel', 'skill')
    if store.scope(request) != scope:
        return None, None
    now = time.time()
    check_channels = list(dict.fromkeys([*(old.get('channels') or ()), primary_channel]))
    from tide.feed.feed_inventory import inventory as real_inventory
    target = max(request.get('count', 5), old.get('target', DEFAULT_STOCK_TARGET))
    if getattr(store._inventory, '__func__', store._inventory) is real_inventory:
        channel_counts = [
            (ch, len(real_inventory(store, state, scope, now, request, channel=ch, count_only=True)))
            for ch in check_channels
        ]
    else:
        single_count = len(store._inventory(state, scope, now, request))
        channel_counts = [(ch, single_count) for ch in check_channels]
    channel, count = min(channel_counts, key=lambda pair: pair[1])
    if not pending and count >= target:
        return None, None
    retry_at = old.get('retryAt', 0) if not pending and old.get('stopReason') == 'sample_empty' else 0
    result, claim = store.queue.prepare_enqueue(state, scope, request, now, count, channel=channel, persist=False, continuation=True)
    if result.get('id') and result['id'] != job_id:
        current = state['jobs'][store.job_key(scope, request)]
        hungry_channels = [ch for ch, c in channel_counts if c < target]
        merged_channels = list(dict.fromkeys([channel, *hungry_channels, *([primary_channel] if pending else [])]))
        current.update(
            continuationCount=0 if pending else old.get('continuationCount', 0) + 1,
            predecessorId=job_id,
            channels=merged_channels,
        )
        if retry_at > now:
            current['notBefore'] = retry_at
        for row in state.get('jobHistory', []):
            if row.get('id') == job_id:
                row.update(continuationId=result['id'], continuationStatus=result['status'])
    return result, claim


def continue_refill(store, job_id, scope, request, launch=None, automatic=True):
    with state_lock(store.directory):
        state = store.state()
        result, claim = prepare_continue_in_state(store, state, job_id, scope, request, automatic=automatic)
        if result is not None:
            store.save(state)
    if claim is not None:
        return store.queue.launch_prepared(claim, launch or store.launch)
    return result
