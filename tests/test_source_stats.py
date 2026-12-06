import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tide.sources.source_stats as source_stats
from tide.sources.source_stats import SourceStats, source_key


def item(wid, source='Quanta Magazine', **extra):
    return {'id': wid, 'source': source, **extra}


class SourceStatsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.now = [1000]
        self.stats = SourceStats(Path(self.tmp.name), clock=lambda: self.now[0])

    def test_source_keys(self):
        self.assertEqual(source_key(item('a', 'Hacker News', supplySource='hn')), 'Hacker News')
        self.assertEqual(source_key(item('a', 'arXiv', supplySource='s2')), 'Semantic Scholar')
        self.assertEqual(source_key(item('a', 'nature.com', evidenceType='search-snippet')), '网页搜索')
        self.assertEqual(source_key(item('a', 'Reddit', evidenceType='search-snippet')), '网页搜索（Reddit）')
        self.assertEqual(source_key({'id': 'a'}), 'Unknown source.')

    def test_funnel_counts_distinct_articles_across_batches_and_user_actions(self):
        materials = {'q1': item('q1'), 'q2': item('q2'), 'h1': item('h1', 'Hacker News', supplySource='hn')}
        batch = self.stats.record(materials, {'pool': materials, 'screened': ['q1', 'q2', 'h1'], 'qualified': ['q1', 'h1'],
                                              'paired': ['h1'], 'planned': ['q1', 'h1'], 'accepted': ['q1', 'missing']})
        self.assertEqual(batch['Quanta Magazine'], {'pool': 2, 'screened': 2, 'qualified': 1, 'paired': 0, 'planned': 1,
                                                    'accepted': 1, 'opened': 0, 'handedOff': 0, 'engaged': 0})
        self.now[0] += 60
        # The same articles in the next batch's pool are not counted twice.
        self.stats.record(materials, {'pool': materials, 'screened': ['q1', 'q2', 'h1']})
        self.stats.mark(['q1'], 'opened'); self.stats.mark(['q1'], 'opened'); self.stats.mark(['q1'], 'handedOff')
        self.stats.mark(['unknown'], 'opened'); self.stats.mark(['h1'], 'pool')
        rows = {r['source']: r for r in self.stats.table()}
        self.assertEqual({k: rows['Quanta Magazine'][k] for k in source_stats.STAGES},
                         {'pool': 2, 'screened': 2, 'qualified': 1, 'paired': 0, 'planned': 1, 'accepted': 1, 'opened': 1, 'handedOff': 1,
                          'engaged': 0})
        self.assertEqual(rows['Quanta Magazine']['effectiveness'], round((1+1+2)/2, 3))
        self.assertEqual(rows['Hacker News']['effectiveness'], 0.0)
        self.assertEqual([r['source'] for r in self.stats.table()], ['Quanta Magazine', 'Hacker News'])

    def test_follow_ups_and_ratings_are_their_own_columns_and_ratings_can_be_undone(self):
        materials = {'q1': item('q1'), 'q2': item('q2')}
        self.stats.record(materials, {'pool': materials, 'screened': ['q1', 'q2'], 'accepted': ['q1', 'q2']})
        self.stats.mark(['q1'], 'engaged'); self.stats.mark(['q1'], 'engaged')
        self.stats.rate(['q1'], 'useful'); self.stats.rate(['q2'], 'notUseful'); self.stats.rate(['nope'], 'useful')
        [row] = self.stats.table()
        self.assertEqual((row['engaged'], row['useful'], row['notUseful']), (1, 1, 1))
        # accepted 2 + engaged 3 + useful 2 - notUseful 2, per screened article.
        self.assertEqual(row['effectiveness'], round(5/2, 3))
        self.stats.rate(['q2'], '')
        [row] = self.stats.table()
        self.assertEqual((row['useful'], row['notUseful'], row['effectiveness']), (1, 0, round(7/2, 3)))
        with patch('tide.sources.source_stats.LIMIT', 1):
            self.stats.record({'q3': item('q3')}, {'pool': ['q3']})
            [row] = self.stats.table()
        self.assertEqual((row['useful'], row['engaged']), (1, 1))

    def test_the_ledger_is_bounded_and_evicted_articles_stay_counted(self):
        with patch('tide.sources.source_stats.LIMIT', 3):
            for i in range(5):
                self.now[0] += 1
                self.stats.record({f'a{i}': item(f'a{i}')}, {'pool': [f'a{i}'], 'screened': [f'a{i}']})
            self.assertEqual(len(source_stats.read_json(self.stats.path, {})['articles']), 3)
            [row] = self.stats.table()
            self.assertEqual((row['pool'], row['screened']), (5, 5))


if __name__ == '__main__':
    unittest.main()
