"""Publisher fatigue is local ranking, never a delivery quota or extra model call."""
import unittest
from tide.recommendation.rules.diversity import spread_cards


def card(i, host='one.org'):
    return {'id':str(i),'externalReferences':[{'url':f'https://{host}/{i}'}]}


class PublisherDeliveryTests(unittest.TestCase):
    def test_consecutive_articles_are_spread_without_losing_stock(self):
        cards=[card(i) for i in range(5)]+[card(5,'two.org'),card(6,'three.org')]
        selected=spread_cards(cards)
        self.assertEqual([c['id'] for c in selected[:3]],['0','5','6'])
        self.assertCountEqual(selected,cards)

    def test_recent_delivery_and_subdomains_are_counted(self):
        selected=spread_cards([card(1,'blog.one.org'),card(2,'two.org')],[card(0,'tech.one.org')]*4)
        self.assertEqual(selected[0]['id'],'2')

    def test_preference_and_recent_interest_tiers_stay_ahead(self):
        preferred=[card(i) for i in range(5)]
        other=card(5,'two.org')
        selected=spread_cards([*preferred,other],[card(0)]*20,lambda c:.25 if c in preferred else 0)
        self.assertEqual(selected[:5],preferred)

    def test_single_publisher_and_projects_are_not_blocked(self):
        cards=[card(i) for i in range(10)]
        self.assertEqual(spread_cards(cards),cards)
        projects=[{'id':str(i),'externalReferences':[]} for i in range(5)]
        self.assertEqual(spread_cards(projects),projects)

    def test_paper_fatigue_promotes_diverse_sources_in_leading_batch(self):
        from tide.sources.source_identity import is_paper_item
        papers = [
            {'id': 'p1', 'externalReferences': [{'url': 'https://arxiv.org/abs/2601.00001'}]},
            {'id': 'p2', 'externalReferences': [{'url': 'https://huggingface.co/papers/2601.00002'}]},
            {'id': 'p3', 'externalReferences': [{'url': 'https://openreview.net/forum?id=abc'}]},
            {'id': 'p4', 'externalReferences': [{'url': 'https://aclanthology.org/2026.acl-long.1/'}]},
        ]
        diverse = [
            {'id': 'g1', 'externalReferences': [{'url': 'https://github.com/acme/agent-tool'}]},
            {'id': 'h1', 'externalReferences': [{'url': 'https://news.ycombinator.com/item?id=101'}]},
            {'id': 'b1', 'externalReferences': [{'url': 'https://openai.com/index/new-agent'}]},
            {'id': 's1', 'externalReferences': [{'url': 'https://www.infoq.cn/article/ops'}]},
        ]
        selected = spread_cards([*papers, *diverse])
        self.assertEqual(len(selected), 8)
        self.assertLessEqual(sum(is_paper_item(c) for c in selected[:5]), 2)

    def test_recent_entity_and_interest_fatigue_prevents_back_to_back_repeats(self):
        exposures = [
            {
                'id': 'exp-1',
                'interestIds': ['int-moutai'],
                'editorialReview': {'entity': 'Kweichow Moutai Group', 'topic': 'Moutai strategy'},
                'externalReferences': [{'url': 'https://a.example.org/1'}],
            },
            {
                'id': 'exp-2',
                'interestIds': ['int-gta'],
                'editorialReview': {'entity': 'GTA 6', 'topic': 'Open-world wildlife'},
                'externalReferences': [{'url': 'https://b.example.org/1'}],
            },
        ]
        cards = [
            {
                'id': 'repeat-interest',
                'interestIds': ['int-moutai'],
                'editorialReview': {'entity': 'Gen Z Drinkers', 'topic': 'Baijiu demand', 'priority': 'useful'},
                'externalReferences': [{'url': 'https://c.example.org/1'}],
            },
            {
                'id': 'repeat-entity',
                'interestIds': [],
                'editorialReview': {'entity': 'gta6-clipper', 'topic': 'Clip automation', 'priority': 'useful'},
                'externalReferences': [{'url': 'https://d.example.org/1'}],
            },
            {
                'id': 'fresh-standout',
                'interestIds': ['int-llm'],
                'editorialReview': {'entity': 'KV Cache', 'topic': 'LLM Inference Cost', 'priority': 'standout'},
                'externalReferences': [{'url': 'https://e.example.org/1'}],
            },
            {
                'id': 'fresh-useful',
                'interestIds': ['int-agent'],
                'editorialReview': {'entity': 'Tool Trajectory', 'topic': 'Agent diagnostics', 'priority': 'useful'},
                'externalReferences': [{'url': 'https://f.example.org/1'}],
            },
        ]
        selected = spread_cards(cards, exposures)
        self.assertEqual([c['id'] for c in selected[:2]], ['fresh-standout', 'fresh-useful'])
        self.assertEqual(len(selected), 4)

