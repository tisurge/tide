import unittest
from tide.recommendation.rules.feed_ranking import feedback_score, rank_discoveries
from tide.recommendation.rules.candidate_rules import rank_candidates

class FeedRankingTests(unittest.TestCase):
    def test_feedback_is_soft_and_new_domains_remain_eligible(self):
        match={'id':'m','title':'Underwater reef photography','domain':'摄影'}
        novel={'id':'n','title':'Medieval archaeology','domain':'考古'}
        history=lambda value:[{'feedback':value,'externalReferences':[match]}]
        self.assertGreater(feedback_score(match,history('saved')),feedback_score(match,history('opened')))
        self.assertLess(feedback_score(match,history('dismissed')),0)
        self.assertEqual(feedback_score(match,history('known')),0)
        self.assertEqual(rank_discoveries([match,novel],history('dismissed')),[novel,match])
        self.assertEqual({m['id'] for m in rank_discoveries([match,novel],history('saved'))},{'m','n'})

    def test_no_fixed_question_bank_and_no_category_allowlist(self):
        source={'id':'s','title':'历史问题','source':'Codex','messages':[{'role':'user','text':'我想了解巴洛克时期的音乐与乐器演变。'}]}
        candidate={'title':'巴洛克时期的乐器如何演变','hook':'从乐器变化理解音乐。','why':'来自历史问题。',
                   'category':'音乐史','direction':'继续深挖','references':[{'session_id':'s','quote':source['messages'][0]['text']}]}
        self.assertEqual(rank_candidates({'candidates':[candidate]},[source],[])[0]['category'],'音乐史')
