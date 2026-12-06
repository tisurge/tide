"""Publication uses local checks only; source taste and factual checks precede storage."""
from tide.core.settings import SettingsStore
from tide.recommendation.quality.preference_policy import current_policy, compatible, PolicyChanged


def checked_publish(store, batch_id, raw, policy, model, request, materials, scope, prepared=None, prepared_evidence=None, require_reviews=False):
    active=current_policy(store.state(),scope,SettingsStore(store.settings_directory).get()['recommendationPreferences'])
    if active and not compatible(policy, active):
        raise PolicyChanged('Recommendation preferences changed. Regenerate with the current constraints.')
    return store.publish(batch_id,raw,policy,preference_assessments=prepared,evidence_assessments=prepared_evidence,require_reviews=require_reviews)
