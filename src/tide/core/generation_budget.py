"""Cross-process reservations for bounded generation batches (failed attempts count)."""
import time
from datetime import datetime, timezone
from tide.core.ledger import state_lock
from tide.core.settings import SettingsStore, write_json


def public(state, cfg):
    day=datetime.now(timezone.utc).date().isoformat()
    used=sum(x.get('day')==day for x in state.get('budgetReservations',{}).values())
    # Preserve usage already incurred by the old Web pipeline on migration day.
    used+=sum(x.get('day')==day for x in state.get('web',{}).get('attempts',[]))
    return {'used':used,'limit':cfg['dailyLimit'],'reset':'UTC 00:00'}


def automatic_gate(state, cfg, now, replenishing=False):
    """Periodic interest checks share a cadence; shortages use the job retry cooldown."""
    if not cfg['autoGenerate']:
        return {'status':'not_needed','reason':'automatic_disabled'}
    jobs=[*state.get('jobs',{}).values(),*state.get('todoJobs',{}).values()]
    if any(j.get('status') in ('queued','running') for j in jobs):
        return {'status':'not_needed','reason':'active_job'}
    usage=public(state,cfg)
    if usage['limit'] is not None and usage['used']>=usage['limit']:
        return {'status':'not_needed','reason':'daily_limit','budget':usage}
    attempts=[*jobs,*state.get('jobHistory',[])]
    last=max([state.get('web',{}).get('lastAttemptAt',0),
              *(j.get('createdAt',0) for j in attempts)])
    if not replenishing and last and now-last<1800:
        return {'status':'not_needed','reason':'automatic_interval','nextAt':last+1800}
    return None


def reserve(store, token, kind):
    with state_lock(store.directory):
        state=store.state(); rows=state.setdefault('budgetReservations',{})
        if token in rows:return
        cfg=SettingsStore(store.settings_directory).get()
        usage=public(state,cfg)
        if usage['limit'] is not None and usage['used']>=usage['limit']:
            raise ValueError("Today's generation batch limit has been reached. Cached cards remain available; you can adjust the limit in Settings.")
        day=datetime.now(timezone.utc).date().isoformat()
        rows={k:v for k,v in rows.items() if v.get('day')==day}
        rows[token]={'day':day,'at':time.time(),'kind':kind}
        state['budgetReservations']=rows
        store.save(state)
