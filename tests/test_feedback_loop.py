import json
import tempfile
import unittest
from datetime import timezone
from pathlib import Path

from tide.sources.discovery import FEEDS, CONNECTION_FEEDS, cross_disciplinary, parse_feed
from tide.recommendation.rules.diversity import material_block
from tide.recommendation.reading.engagement import session_engagement, card_engagement, summary
from tide.recommendation.rules.feed_ranking import card_signal, feedback_priors, feedback_score, rejecting, PRIOR_SHRINK
from tide.app.application import Application
from tide.app.web_feed import WebFeedService
from tide.sources.catalog import is_research
from tide.recommendation.rules.candidate_rules import rank_candidates
from tide.sessions.session_parser import parse_session
from tide.sessions.snapshots import user_chars
from test_cursor_sessions import CURSOR, assistant, user
from test_recommendations import ARTICLE, SOURCES, candidate
from test_sessions import CODEX, message, stream

TOPIC = 'idea-' + 'a' * 24
OPENING = f'我想先了解这个话题：鱼群怎样一起转向\n首轮请先给我一段有实质信息的科普。\n[tide-topic:{TOPIC}]'


def said(role, text, when):
    return {'role': role, 'text': text, 'timestamp': when}


def handed_off(*followups, updated='2026-09-28T10:30:00+00:00', **extra):
    messages = [said('user', OPENING, '2026-09-28T10:00:00+00:00'), said('assistant', '科普', '2026-09-28T10:01:00+00:00')]
    for text, when in followups:
        messages += [said('user', text, when), said('assistant', '解释', when)]
    return {'id': 'codex-s1', 'source': 'Codex', 'updated': updated, 'messages': messages,
            'origin': 'recommendation', 'originTopicId': TOPIC, 'userTurnCount': 1 + len(followups), **extra}


def material(uid, topic='fish schooling', entity='fish', kind='explanation', source='Quanta Magazine', area='自然科学', **extra):
    return {'id': uid, 'web_id': uid, 'title': uid, 'url': f'https://example.org/{uid}', 'source': source,
            'text': 'Fish in a school turn together because each one follows a few neighbours.',
            'content': {'area': area, 'topic': topic, 'entities': [entity], 'concept': uid, 'kind': kind,
                        'gain': '每条鱼只看附近几条鱼。', 'quote': 'each one follows a few neighbours', 'quality': .8}, **extra}


class EngagementTests(unittest.TestCase):
    def test_the_opening_is_not_the_users_words_and_later_turns_are(self):
        row = session_engagement(handed_off(('为什么只看附近几条鱼就够了？', '2026-09-28T10:05:00+00:00')))
        self.assertEqual((row['topicId'], row['followups'], row['userChars'], row['level']), (TOPIC, 1, user_chars([said('user', '为什么只看附近几条鱼就够了？', '')]), 'engaged'))
        self.assertEqual(row['minutes'], 30)  # ends at the file time within the slack after the last message
        self.assertFalse(row['returned'])
        glance = session_engagement(handed_off())
        self.assertEqual((glance['followups'], glance['userChars'], glance['level']), (0, 0, 'glance'))
        self.assertIsNone(session_engagement({**handed_off(), 'origin': 'organic', 'originTopicId': '',
                                              'messages': [said('user', '普通问题', '2026-09-28T10:00:00+00:00')]}))

    def test_coming_back_on_a_later_day_and_long_sessions_are_deep(self):
        later = handed_off(('那鸟群呢？', '2026-09-28T10:05:00+00:00'), ('昨天那个问题我又想了想', '2026-09-30T09:00:00+00:00'),
                           updated='2026-10-05T00:00:00+00:00')
        row = session_engagement(later, timezone.utc)
        self.assertEqual((row['returned'], row['activeDays'], row['level']), (True, 2, 'deep'))
        # A file touched days after the last message does not stretch the session.
        self.assertEqual(row['lastActive'], '2026-09-30T09:00:00+00:00')
        many = handed_off(*[(f'追问 {i}', '2026-09-28T10:0%d:00+00:00' % i) for i in range(5)])
        self.assertEqual(session_engagement(many)['level'], 'deep')

    def test_card_summary_line(self):
        rows = {'a': session_engagement(handed_off(('为什么只看附近几条鱼就够了？' * 3, '2026-09-28T10:05:00+00:00'), codeEdits=2)),
                'b': {**session_engagement(handed_off()), 'sessionId': 'b', 'source': 'Cursor', 'lastActive': '2026-09-27T00:00:00+00:00'}}
        card = card_engagement(rows)
        self.assertEqual((card['sessionCount'], card['followups'], card['codeEdits'], card['level']), (2, 1, 2, 'engaged'))
        self.assertEqual(summary(card), f"你在 Codex、Cursor 里追问了 1 轮 · 写了 {card['userChars']} 字 · 动手改了代码 · 2 段会话")
        self.assertEqual(summary(card_engagement({'b': rows['b']})), '在 Cursor 里打开过，还没有追问')
        self.assertEqual(summary(None), '')

    def test_code_edits_are_counted_for_codex_and_cursor(self):
        patch = {'type': 'response_item', 'payload': {'type': 'custom_tool_call', 'name': 'exec',
                                                      'input': '*** Begin Patch\n*** Update File: a.py\n*** End Patch'}}
        shell = {'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'exec', 'arguments': '{"cmd":"ls"}'}}
        codex = parse_session(stream([*CODEX, patch, shell, patch]))
        self.assertEqual(codex['codeEdits'], 2)
        edit = {'role': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': 'StrReplace', 'input': {'path': '/tmp/a.py'}}]}}
        cursor = parse_session(stream([*CURSOR, edit]), 'Cursor', 'x/agent-transcripts/s.jsonl', '2026-09-28T10:00:00+00:00')
        self.assertEqual(cursor['codeEdits'], 1)  # CURSOR's own Shell call is not an edit
        self.assertEqual(parse_session(stream(CODEX))['codeEdits'], 0)


class RatingStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.app = Application(self.tmp.name)
        ranked = rank_candidates({'candidates': [candidate()]}, SOURCES, [])
        ranked[0]['deliveredAt'] = 1000
        self.app.feed.save({'cards': ranked})
        self.store = WebFeedService(self.app)
        self.id = ranked[0]['id']

    def test_rating_with_reasons_persists_and_undoes(self):
        self.store.rate(self.id, 'notUseful', ['太浅', '编的', '看过了'], '  讲得  太浅了 ' + '长' * 200)
        rating = WebFeedService(Application(self.tmp.name)).public()['topics'][0]['rating']
        self.assertEqual((rating['value'], rating['reasons']), ('notUseful', ['太浅', '看过了']))
        self.assertTrue(rating['note'].startswith('讲得 太浅了')); self.assertLessEqual(len(rating['note']), 80)
        self.store.rate(self.id, 'useful', ['太浅'], 'ignored')
        self.assertEqual(self.store.public()['topics'][0]['rating']['reasons'], [])
        self.store.rate(self.id, '')
        self.assertIsNone(WebFeedService(Application(self.tmp.name)).public()['topics'][0]['rating'])
        for bad in (('great', []), ('useful', '太浅')):
            with self.assertRaises(ValueError): self.store.rate(self.id, *bad)
        with self.assertRaises(ValueError): self.store.rate('idea-' + 'f' * 24, 'useful')

    def test_sessions_from_a_card_fold_into_its_engagement(self):
        session = {**handed_off(('为什么只看附近几条鱼就够了？', '2026-09-28T10:05:00+00:00')), 'originTopicId': self.id, 'project': 'p'}
        organic = {'id': 'other', 'source': 'Codex', 'messages': [said('user', '普通问题', '2026-09-28T10:00:00+00:00')]}
        unknown = {**session, 'id': 'codex-s2', 'originTopicId': 'idea-' + 'e' * 24}
        engaged = self.store.observe_sessions([session, organic, unknown])
        self.assertEqual(list(engaged), [self.id])
        topic = self.store.public()['topics'][0]
        self.assertEqual((topic['engagement']['followups'], topic['engagementText']), (1, '你在 Codex 里追问了 1 轮'))
        # Unchanged sessions are not news; a session that left the scan keeps its reading.
        self.assertEqual(self.store.observe_sessions([session]), {})
        self.assertEqual(self.store.observe_sessions([]), {})
        self.assertEqual(WebFeedService(Application(self.tmp.name)).public()['topics'][0]['engagement']['followups'], 1)
        excluded = {**session, 'id': 'codex-s3', 'originTopicId': self.id, 'cwd': '/secret'}
        self.store.observe_sessions([excluded], {'sources': ['Codex'], 'excludedProjects': ['/secret']})
        self.assertEqual(self.store.public()['topics'][0]['engagement']['sessionCount'], 1)


class FeedbackRankingTests(unittest.TestCase):
    def test_card_signal_combines_the_strongest_positive_and_negative(self):
        self.assertEqual(card_signal({'feedback': 'opened'}), .1)
        self.assertEqual(card_signal({'feedback': 'opened', 'engagement': 'deep'}), .9)
        self.assertEqual(card_signal({'rating': 'useful'}), .6)
        self.assertEqual(card_signal({'rating': 'notUseful'}), -.5)
        self.assertEqual(card_signal({'rating': 'notUseful', 'reasons': ['太浅', '不相关']}), -.8)
        self.assertEqual(card_signal({'engagement': 'engaged', 'rating': 'notUseful', 'reasons': ['太浅']}), .2)

    def test_priors_are_shrunk_so_one_vote_moves_little(self):
        past = [{'id': 'c1', 'direction': '自由探索', 'rating': 'notUseful', 'reasons': ['不相关'],
                 'externalReferences': [material('old', source='Aeon')]}]
        priors = feedback_priors(past)
        self.assertEqual(priors['source']['Aeon'], (round(-.8/(1+PRIOR_SHRINK), 3), 1))
        self.assertEqual(priors['direction']['自由探索'][1], 1)
        other = material('new', topic='volcanoes', entity='magma', source='Aeon')
        self.assertAlmostEqual(feedback_score(other, past), .15*priors['source']['Aeon'][0] + .1*priors['kind']['explanation'][0])
        self.assertEqual(feedback_score(other, []), 0)
        liked = [{'id': f'u{i}', 'direction': '自由探索', 'engagement': 'deep', 'externalReferences': [material(f'u{i}', topic=f't{i}', entity=f'e{i}', source='Aeon')]} for i in range(9)]
        self.assertGreater(feedback_score(other, liked), 0)
        self.assertLessEqual(abs(feedback_score(other, liked)), .75)

    def test_ratings_do_not_block_related_subjects(self):
        old = material('old')
        filler = [{'externalReferences': [material(f'f{i}', topic=f'topic {i}', entity=f'thing {i}')]} for i in range(40)]
        similar = material('similar', entity='fish')
        for reasons, blocked in ((['看过了'], 'rated_not_useful_subject'), (['不相关'], 'rated_not_useful_subject'), (['太浅'], '')):
            card = {'rating': 'notUseful', 'reasons': reasons, 'externalReferences': [old]}
            self.assertFalse(rejecting(card))
            self.assertEqual(material_block(similar, filler + [card]), '')
        self.assertEqual(material_block(material('volcano', topic='volcanoes', entity='magma'),
                                        [{'rating': 'notUseful', 'reasons': ['看过了'], 'externalReferences': [old]}]), '')

    def test_ratings_reach_the_card_writer(self):
        from tide.core.settings import write_json
        from tide.recommendation.reading.behavior_feedback import history as behavior_history
        from tide.feed.card_store import CardStore
        state = {
            'cards': [{'id': 'c1', 'title': '旧卡', 'direction': '自由探索', 'externalReferences': []},
                      {'id': 'c2', 'title': '另一张', 'direction': '自由探索', 'externalReferences': []}],
            'exposures': [{'id': 'c3', 'title': '已投递卡片', 'direction': '继续深挖', 'externalReferences': []}],
            'behavior': {
                'c1': {'rating': {'value': 'notUseful', 'at': 1000}},
                'c3': {'rating': {'value': 'useful', 'at': 1000}},
            },
        }
        signaled = {c['id']: c['behaviorSignal'] for c in behavior_history(state, now=1000)}
        self.assertLess(signaled['c1'], 0)
        self.assertGreater(signaled['c3'], 0)
        self.assertNotIn('c2', signaled)
        with tempfile.TemporaryDirectory() as tmp:
            store = CardStore(Path(tmp), Path(tmp))
            store.save(state)
            writer_past = {c['id']: c['behaviorSignal'] for c in store.past(store.cards())}
        self.assertLess(writer_past['c1'], 0)
        self.assertEqual(writer_past['c2'], 0)
        self.assertGreater(writer_past['c3'], 0)


ATOM = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">'
        '<entry><title>Statistical Physics of Fish Collective Motion</title><link rel="alternate" href="http://arxiv.org/abs/2609.01234v1"/>'
        '<published>2026-09-20T00:00:00Z</published><summary>{summary}</summary>'
        '<arxiv:primary_category term="{primary}"/><category term="{primary}"/><category term="{other}"/></entry></feed>')
ABSTRACT = 'We track thousands of fish and find that each responds to only a few neighbours, which is enough for the school to turn together. ' * 3


def paper(uid, primary='q-bio.PE', other='physics.bio-ph', area='生物学', topic='collective motion'):
    feed = ('arxiv-x-evolution', 'arXiv', 'Biology', 'https://export.arxiv.org/api/query')
    [item] = parse_feed(ATOM.format(summary=ABSTRACT, primary=primary, other=other).encode(), feed, 1790000000)
    content = {'area': area, 'topic': topic, 'entities': [uid], 'concept': uid, 'kind': 'research',
               'gain': '每条鱼只看附近几条鱼。', 'quote': 'each responds to only a few neighbours', 'quality': .9}
    return {**item, 'id': uid, 'web_id': uid, 'url': f'https://arxiv.org/abs/{uid}', 'content': content}


class CrossDisciplinaryTests(unittest.TestCase):
    def test_default_catalog_is_small_and_does_not_subscribe_to_paper_streams(self):
        from tide.sources.catalog import EN_FEEDS, ZH_FEEDS
        self.assertEqual((len(ZH_FEEDS), len(EN_FEEDS)), (19, 21))
        self.assertEqual(len({row[0] for row in FEEDS}), 40)
        self.assertEqual(len({row[3] for row in FEEDS}), 40)
        self.assertFalse(any(f[0].startswith('arxiv') for f in FEEDS))
        self.assertTrue({'quanta', '36kr', 'latepost', 'founder-park', 'mit-tech-review'} <= {f[0] for f in FEEDS})

    def test_only_papers_outside_the_users_work_fields_qualify(self):
        fish = paper('fish')
        self.assertEqual((fish['field'], fish['categories']), ('q-bio.PE', ['q-bio.PE', 'physics.bio-ph']))
        self.assertTrue(cross_disciplinary(fish))
        self.assertFalse(cross_disciplinary(paper('cs', other='cs.LG')))
        self.assertFalse(cross_disciplinary(paper('ml', other='stat.ML')))
        self.assertFalse(cross_disciplinary(paper('ai', topic='neural network models of fish')))
        self.assertFalse(cross_disciplinary(paper('work', area='生物信息学'), ['生物信息学']))
        self.assertFalse(cross_disciplinary({**fish, 'field': ''}))
        self.assertFalse(cross_disciplinary(material('blog')))

    def test_accept_keeps_one_cross_disciplinary_paper_per_batch(self):
        fish, cs = paper('fish'), paper('cs', other='cs.LG')
        def card(p, title):
            return {**candidate(title, '自由探索', refs=[]), 'references': [],
                    'externalReferences': [{'web_id': p['id'], 'quote': 'each responds to only a few neighbours'}]}
        ranked = rank_candidates({'candidates': [card(fish, '鱼群只看邻居就能一起转向')]}, [], [], materials=[fish])
        self.assertTrue(ranked and ranked[0]['externalReferences'][0]['categories'])
        self.assertTrue(is_research(ranked[0]['externalReferences'][0]))
        self.assertTrue(cross_disciplinary(ranked[0]['externalReferences'][0]))
        self.assertFalse(cross_disciplinary(rank_candidates({'candidates': [card(cs, '机器学习怎样模拟鱼群')]}, [], [], materials=[cs])[0]['externalReferences'][0]))


if __name__ == '__main__':
    unittest.main()
