import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tide.core.settings import DEFAULTS, read_json, write_json
from tide.sources.social_discovery import PRIVATE_NAMES, QueryGuard, build_query_guard, connection_queries, private_names

PUBLIC = ['GPT-4o beats the baseline.', 'We compare GPT-4o and Llama.', 'The Codex CLI and macOS apps.',
          'Install the Codex CLI on macOS.', 'Benchmarks for vLLM serving.']


def profile(*keywords, **extra):
    return {'session_id': 's', 'keywords': list(keywords), **extra}


class QueryGuardTests(unittest.TestCase):
    def test_reviewed_ordinary_words_survive_case_and_compounds(self):
        guard=QueryGuard()
        queries=['retrieval-augmented generation multi-turn multi-hop RAG',
                 'large language model agents strong planner weak executor',
                 'Intelligent UI generation','Causal intervention empirical research']
        for query in queries:self.assertEqual(guard.search_phrase(query),query)
        # The vocabulary never overrides an explicit local name, even a common word.
        guard=QueryGuard(names=['intelligent','strong-planner'])
        self.assertEqual(guard.search_phrase('Intelligent UI generation'),'')
        self.assertEqual(guard.search_phrase('strong planner weak executor'),'')
        self.assertEqual(guard.search_phrase('UnpublishedCodename planning'),'')

    def test_capitalised_or_alphanumeric_terms_leave_only_when_public_articles_use_them(self):
        guard = QueryGuard(PUBLIC)
        self.assertEqual(guard.keyword('GPT-4o 评测'), 'GPT-4o')
        self.assertEqual(guard.keyword('CLI 认证 CLI authentication'), 'CLI authentication')
        self.assertEqual(guard.keyword('macOS 通知 macOS notifications'), 'macOS notifications')
        for private in ('SamplePlanner 框架', 'SampleGateway 网关', 'SampleFusion cascade', 'SampleEval 评测', 'SampleRouter 路由'):
            with self.subTest(private=private):
                self.assertEqual(guard.keyword(private), '')

    def test_coined_lowercase_names_are_not_words(self):
        guard = QueryGuard(PUBLIC)
        self.assertEqual(guard.keyword('sampleagent 调度'), '')
        self.assertEqual(guard.keyword('sampleagent routing'), '')
        self.assertEqual(guard.keyword('prefix caching reuse'), 'prefix caching reuse')
        self.assertEqual(guard.keyword('model routing'), 'model routing')

    def test_local_names_block_any_spelling(self):
        names = ['/Users/me/code/sample-router', 'sampleagent', 'build-host-7', 'sampleteam · agent_eval', 'router', '潮汐实验',
                 'online_user_query_judge']
        guard = QueryGuard(PUBLIC*3+['sample router notes', 'router design'], names)
        for keyword in ('sample router', 'SampleRouter', 'sample-router v2 设计', 'sampleagent', 'agent eval harness',
                        'build-host-7 latency', 'router latency', 'sample-router-v2', '潮汐实验 路由', 'online user query judge'):
            with self.subTest(keyword=keyword):
                self.assertEqual(guard.keyword(keyword), '')
        self.assertEqual(guard.keyword('agent evaluation'), 'agent evaluation')
        self.assertNotIn('users', private_names(names))
        self.assertNotIn('code', private_names(names))

    def test_queries_use_the_guard_and_chinese_only_keywords_stay_local(self):
        guard = QueryGuard(PUBLIC, ['sampleagent'])
        self.assertEqual(connection_queries([profile('sampleagent 路由', 'GPT-4o', 'model routing')], guard=guard), ['GPT-4o model routing'])
        self.assertEqual(connection_queries([profile('SampleFusion')], guard=guard), [])

    def test_pipeline_guard_collects_local_names_and_profile_private_terms(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            write_json(directory/'profiles.json', {'s': {'key': 'k', 'profile': profile('model routing', privateTerms=['Zephyrine'])}})
            write_json(directory/'user-understanding.json', {'scope-a': {'privateTerms': ['NebulaInternal']}})
            write_json(directory/'recommendations.json', {'sources': {'x': {'project': '/work/quokka-gateway'}}})
            settings = {**DEFAULTS, 'excludedProjects': ['/work/secret-ledger'], 'remoteHosts': ['devbox-alpha']}
            with patch('tide.core.providers.ModelClient', side_effect=AssertionError('must not instantiate ModelClient')), \
                 patch('tide.sources.discovery.DiscoveryStore', side_effect=AssertionError('must not instantiate DiscoveryStore')):
                guard = build_query_guard(directory, settings, [{'project': 'markone', 'hostName': 'lab-mac-01'}])
            for keyword in ('Zephyrine routing', 'NebulaInternal routing', 'quokka gateway', 'secret ledger', 'devbox alpha', 'markone', 'lab-mac-01'):
                with self.subTest(keyword=keyword):
                    self.assertEqual(guard.keyword(keyword), '')
            # Session projects persist for later batches whose sources no longer include them.
            self.assertIn('markone', read_json(directory/PRIVATE_NAMES, []))
            self.assertEqual(build_query_guard(directory, settings).keyword('markone'), '')
            with patch('tide.sources.social_discovery.DICTIONARY', '/nonexistent'), patch('tide.sources.social_discovery._WORDS', None):
                self.assertEqual(QueryGuard([]).keyword('routing cache'), 'routing cache')

    def test_domain_free_generic_metrics_and_editorial_terms_do_not_escape_as_bare_queries(self):
        from tide.recommendation.generation.material_pool import interest_terms, relevance
        guard = QueryGuard(PUBLIC)
        for generic in ('coverage rate', 'ground truth', 'accuracy', 'typo correction',
                        'punctuation formatting', 'weighted average', '校对', '覆盖率'):
            with self.subTest(generic=generic):
                self.assertEqual(guard.keyword(generic), '')
        self.assertEqual(
            connection_queries([profile('online trajectory reward', 'reward assignment', 'ground truth', 'coverage rate', 'accuracy')], guard=guard),
            ['online trajectory reward reward assignment'],
        )
        terms = interest_terms([{'kind': 'interest', 'searchEligible': True,
                                 'keywords': ['online trajectory reward', 'coverage rate', 'accuracy']}])
        off_domain = {
            'title': 'Vitamin A supplementation coverage in Sub-Saharan Africa',
            'text': 'Administrative coverage rate was higher than household survey accuracy.',
        }
        self.assertEqual(relevance(off_domain, terms), 0)


if __name__ == '__main__':
    unittest.main()
