"""Behavioral invariants of the request-local scoring index."""
import unittest

from tide.recommendation.reading.behavior_feedback import FeedbackIndex, history, rank, report, signal


class FeedbackIndexTests(unittest.TestCase):
    def test_repeated_source_references_count_one_vote_and_self_is_excluded(self):
        old = {'id': 'idea-old', 'title': 'robot motion', 'behaviorSignal': 1,
               'externalReferences': [{'source': 'Lab'}, {'source': 'Lab'}, {'source': 'Museum'}]}
        negative = {'id': 'idea-negative', 'title': 'soil ecology', 'behaviorSignal': -.8,
                    'externalReferences': [{'source': 'Field notes'}]}
        target = {'id': 'idea-next', 'title': 'robot motion',
                  'externalReferences': [{'source': 'Lab'}, {'source': 'Museum'}]}
        index = FeedbackIndex([old, negative])
        self.assertEqual(index.adjustment(target)['parts'], {'topic': .025, 'type': .0012, 'source': .005})
        self.assertEqual(index.adjustment(old)['parts'], {'topic': 0, 'type': -.006, 'source': 0})

    def test_new_snapshot_reflects_clear_without_reusing_old_votes(self):
        old = {'id': 'idea-old', 'title': 'robot motion', 'createdAt': 100}
        target = {'id': 'idea-next', 'title': 'robot motion', 'createdAt': 100}
        state = {'cards': [old, target]}
        signal(state, old['id'], 'feedback', 'saved', 100)
        first = FeedbackIndex(history(state, 100)).adjustment(target)['score']
        self.assertGreater(first, 0)
        signal(state, old['id'], 'feedback', '', 100)
        self.assertEqual(FeedbackIndex(history(state, 100)).adjustment(target)['score'], 0)
        self.assertEqual(report(state, 100)['candidates'][1]['score'], 0)

    def test_negative_feedback_and_preference_tiers_keep_all_candidate_ids(self):
        old = {'id': 'idea-old', 'title': 'robot motion', 'createdAt': 100}
        candidates = [{'id': 'idea-'+str(i), 'title': 'robot motion' if i%2 else 'ocean ecology'} for i in range(15)]
        state = {'cards': [old]}
        signal(state, old['id'], 'feedback', 'dismissed', 100)
        result = rank(candidates, state, lambda c: int(c['id'] == 'idea-14'), 100)
        self.assertEqual(result[0]['id'], 'idea-14')
        self.assertEqual({c['id'] for c in result}, {c['id'] for c in candidates})
        self.assertEqual(len(result), len(candidates))


if __name__ == '__main__':
    unittest.main()
