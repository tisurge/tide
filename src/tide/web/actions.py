"""Web operations over shared application/state services; no HTTP request or response objects."""
import re
import threading

from tide.core.settings import write_json
from tide.sessions.session_evidence import source_snapshot
from tide.sessions.session_scope import visible_in_settings


class BusyConfiguration(ValueError):
    pass


class WebActions:
    def __init__(self, runtime):
        self.runtime = runtime
        self._config_lock = threading.Lock()

    def configure(self, body):
        from tide.sessions.user_understanding import interest_mixer
        with self._config_lock:
            if self.runtime.recommendations.busy():
                raise BusyConfiguration('Wait for the current batch before changing settings. Queued batches can be cancelled first.')
            patch = dict(body)
            expected = patch.pop('expectedRevision', None)
            cfg = self.runtime.recommendations.settings.update(patch, expected_revision=expected)
            self.runtime.recommendations.notify()
        return {
            'settings': cfg,
            'interestMixer': interest_mixer(self.runtime.recommendations.directory, cfg['recommendationPreferences']),
        }

    def set_preference(self, body):
        from tide.sessions.user_understanding import interest_mixer
        text = body.get('text', '')
        effect = body.get('effect', '')
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 300:
            raise ValueError('Invalid recommendation preferences.')
        if effect not in ('prefer', 'less', 'exclude', 'neutral', ''):
            raise ValueError('Invalid recommendation preferences.')
        remove = effect in ('neutral', '')
        target = 'prefer' if remove else effect
        cfg = self.runtime.recommendations.settings.preference(target, text, remove=remove)
        self.runtime.recommendations.notify()
        return {
            'settings': cfg,
            'interestMixer': interest_mixer(self.runtime.recommendations.directory, cfg['recommendationPreferences']),
        }

    def generate(self, body, locale=None):
        if 'sessionIds' not in body and not body.get('imported'):
            return self.runtime.generate_from_history(request={'locale': locale})
        ids, imported = body.get('sessionIds', []), body.get('imported', [])
        if not isinstance(ids, list) or not isinstance(imported, list) or len(ids) + len(imported) > 18:
            raise ValueError('Select at most 18 sessions per request.')
        if any(not isinstance(sid, str) for sid in ids):
            raise ValueError('Invalid session ID.')
        self.runtime.sessions.scan(120)
        with self.runtime.sessions.lock:
            if any(sid not in self.runtime.sessions.details for sid in ids):
                raise ValueError('The selected session is not in the local index. Refresh sessions and try again.')
            cfg = self.runtime.recommendations.settings.get()
            local_items = [self.runtime.sessions.details[sid] for sid in dict.fromkeys(ids)]
            if any(not visible_in_settings(s, cfg) for s in local_items):
                raise ValueError('Some sessions are excluded in settings. Select permitted sources.')
            selected = [source_snapshot(s) for s in local_items]
        for item in imported:
            if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not re.fullmatch(r'(?:import|session)-[\w-]+', item['id']):
                raise ValueError('Invalid import record.')
            if item.get('source') not in ['Codex', 'Claude Code', 'Cursor', 'Trae', 'TraeX', 'Claude', '豆包工作']:
                raise ValueError('Unknown source.')
            snapshot = source_snapshot(item)
            if snapshot['messages'] and snapshot['id'] not in [s['id'] for s in selected]:
                selected.append(snapshot)
        write_json(self.runtime.recommendations.directory / 'selected_imports.json', [s for s in selected if s['id'] not in ids])
        interests = body.get('interests', [])
        interests = [s[:50] for s in interests[:10] if isinstance(s, str)] if isinstance(interests, list) else []
        job = self.runtime.application.refill({'context': {'sessions': selected}, 'history': 'off', 'topics': interests, 'locale': locale})
        return {**self.runtime.recommendations.public({'locale': locale}), 'submittedJob': job}

    def inspiration(self, action, body, locale=None):
        if action == 'generate':
            return 202, self.generate(body, locale)
        if action == 'queue/clear':
            return 200, self.runtime.recommendations.clear_queue({'locale': locale})
        topic_id = body.get('id')
        if not isinstance(topic_id, str):
            raise ValueError('Invalid topic ID.')
        if action == 'handoff':
            result = self.runtime.recommendations.handoff(topic_id, body.get('readingLevel'))
            self.runtime.application.get(topic_id)
            self.runtime.mark_topic(topic_id, 'opened')
            return 200, result
        if action == 'feedback':
            result = self.runtime.recommendations.feedback(topic_id, body.get('value'), {'locale': locale})
            if body.get('value') == 'opened':
                self.runtime.mark_topic(topic_id, 'handedOff')
            return 200, result
        if action == 'rating':
            value = body.get('value', '')
            ids = self.runtime.recommendations.rate(topic_id, value, body.get('reasons', []), body.get('note', ''))
            try:
                self.runtime.stats.rate(ids, value)
            except (OSError, ValueError, TypeError, KeyError):
                pass
        else:
            return 404, {'error': 'Not found'}
        return 200, self.runtime.recommendations.public({'locale': locale})
