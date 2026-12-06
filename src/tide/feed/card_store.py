"""Saved recommendation access, exposure-aware history, feedback and selected workspaces."""
from tide.core.feed_policy import CARD_ID
from tide.core.ledger import LedgerStore
from tide.recommendation.quality.preference_policy import card_excluded
from tide.recommendation.reading.behavior_feedback import history, record, record_selection, signal
from tide.recommendation.reading.card_presentation import clean_cached_presentation
from tide.recommendation.reading.small_tasks import OUTCOMES


def visible_history_cards(state, *, predicate=None):
    """Authoritative visible card history from an in-memory state snapshot."""
    cards = [
        c for c in state.get('cards', [])
        if isinstance(c, dict) and not c.get('review') and (c.get('deliveredAt') or c.get('webShownAt'))
        and (predicate is None or predicate(c))
    ]
    cards.sort(
        key=lambda c: (
            max(
                float(c.get('webShownAt') or 0) if isinstance(c.get('webShownAt'), (int, float)) else 0.0,
                float(c.get('deliveredAt') or 0) if isinstance(c.get('deliveredAt'), (int, float)) else 0.0,
            ),
            str(c.get('createdAt', '')),
        ),
        reverse=True,
    )
    return cards


class CardStore(LedgerStore):
    def cards(self):
        return [c for c in self.state()['cards'] if not c.get('review')]

    def visible_history(self, *, request=None, configured=None, limit=None):
        """Authoritative visible card history shared across Web, Dashboard, and CLI list."""
        return self.visible_cards(
            limit=limit,
            predicate=lambda c: not c.get('review') and not card_excluded(c, request, configured),
        )

    def past(self, cards):
        state = self.state()
        enriched = {c['id']: c for c in history(state)}
        merged = [
            *[enriched.get(e['id'], {**e, 'behaviorSignal': 0}) for e in state.get('exposures', []) if isinstance(e, dict) and e.get('id')],
            *[enriched.get(c['id'], {**c, 'behaviorSignal': 0}) for c in cards if isinstance(c, dict) and c.get('id')],
        ]
        unique = list({c['id']: c for c in merged}.values())
        return [
            {
                **t,
                'externalIds': [r['web_id'] for r in t.get('externalReferences', [])],
                **({'taskPurpose': t['task']['purpose'], 'taskFeedback': t.get('outcome', '')} if t.get('task') else {}),
            }
            for t in reversed(unique)
        ]

    def get(self, card_id):
        if not CARD_ID.fullmatch(card_id):
            raise ValueError('Invalid card ID.')
        card = self.get_card(card_id)
        if card is None or card.get('review'):
            raise ValueError('Recommendation not found. Run list to see delivered cards.')
        pres = card.get('presentation')
        if isinstance(pres, str) and pres:
            cleaned = clean_cached_presentation(pres)
            if cleaned != pres:
                card = {**card, 'presentation': cleaned}
        return card

    def feedback(self, card_id, value):
        if not CARD_ID.fullmatch(card_id):
            raise ValueError('Invalid card ID.')
        with self.transaction() as state:
            card = next((c for c in reversed(state['cards']) if c['id'] == card_id), None)
            if card is None or card.get('review'):
                raise ValueError('Recommendation not found. Run list to see delivered cards.')
            valid = ('liked', 'dismissed', 'known', 'later', 'resume', 'clear', 'tried', 'engaged', 'deep')
            outcomes = OUTCOMES.get((card.get('task') or {}).get('purpose'), ()) if card.get('task') else ()
            if value not in (*valid, *outcomes):
                raise ValueError('This feedback is not valid for this card type.')
            if value in ('later', 'resume'):
                card['deferred'] = value == 'later'
            elif value in ('liked', 'dismissed', 'known', 'clear'):
                card['feedback'] = {'liked': 'saved', 'clear': ''}.get(value, value)
            elif value not in ('engaged', 'deep'):
                card['outcome'] = value
            channel = (
                'feedback' if value in ('liked', 'dismissed', 'known', 'clear')
                else 'engagement' if value in ('engaged', 'deep')
                else 'outcome'
            )
            if value not in ('later', 'resume'):
                signal(state, card_id, channel, {'liked': 'saved', 'clear': ''}.get(value, value))
        return card

    def start(self, card_id, *, agent=None, project=None):
        card = self.get(card_id)
        record_selection(self, card_id, 'started', agent=agent, project=project)
        workspace = self.directory / 'tasks' / card_id
        workspace.mkdir(parents=True, exist_ok=True, mode=0o700)
        english = card.get('language') == 'en'
        return {
            'card': card, 'workspace': str(workspace), 'status': 'ready',
            'selectionRef': f'[tide-card:{card_id}]',
            'next': (
                'Complete the selected task, verify it and deliver the result. This command has not executed code.'
                if english else '由当前 AI 完成用户选中的任务，验证并交付实际结果；本命令没有执行代码。'
            ),
        }
