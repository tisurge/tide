"""Delivery composition is cumulative and independent of copy-style scores."""
import unittest
from tide.feed.skill_cache import balanced_inventory, recommendation_class
from tide.sources.content_selection import broad_interests, broadly_related
from tide.sources.social_discovery import CombinedDiscoveryStore
from unittest.mock import Mock

class MixTests(unittest.TestCase):
    def card(self, n, related):
        return {'id':str(n),'references':[{'session_id':'s'}] if related else [],
                'preferenceAssessment':{'score':-3 if related else 3}}

    def test_delivery_preserves_soft_ranking_without_imposing_a_ratio(self):
        state={'exposures':[]};cards=[self.card(i,i<50) for i in range(80)]
        batches=[]
        for _ in range(6):
            selected=balanced_inventory(cards,state,'scope',{})[:5]
            batches.append(sum(recommendation_class(c)=='exploration' for c in selected))
            for c in selected:
                state['exposures'].append({'balanceScope':'scope','recommendationClass':recommendation_class(c)})
                cards.remove(c)
        self.assertEqual(sum(batches),0)
        self.assertIn(0,batches)
        self.assertEqual(len(state['exposures']),30)

    def test_unknown_session_scope_does_not_withhold_public_cards(self):
        self.assertEqual(len(balanced_inventory([self.card(i,False) for i in range(12)],{},'s',{})),12)

    def test_collected_empty_scope_serves_public_cards_then_restores_personalization(self):
        from tide.feed.feed_inventory import personalized_balance
        cards=[self.card(i,False) for i in range(5)]
        state={'sessionAvailability':{'s':{'count':0}}}
        self.assertEqual(balanced_inventory(cards,state,'s',{}),cards)
        self.assertFalse(personalized_balance(state,'s',{}))
        self.assertEqual(balanced_inventory(cards,state,'other',{}),cards)
        state['sessionAvailability']['s']['count']=1
        self.assertTrue(personalized_balance(state,'s',{}))
        self.assertEqual(balanced_inventory(cards,state,'s',{}),cards)

    def test_historical_balance_never_withholds_eligible_cards(self):
        state={'exposures':[{'balanceScope':'s','recommendationClass':'related'} for _ in range(5)]}
        cards=[self.card(i,False) for i in range(12)]
        self.assertEqual(len(balanced_inventory(cards,state,'s',{})),12)
        self.assertEqual(len(balanced_inventory(cards,state,'other',{})),12)
        self.assertEqual(len(balanced_inventory(cards,state,'s',{'history':'off'})),12)

    def test_cold_start_delivery_and_replay_do_not_create_personalization_debt(self):
        from test_skill_cache import CacheTests
        from tide.core.settings import write_json
        fixture=CacheTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        fixture.request['history']='all'
        fixture.seed(12)
        scope=fixture.store.scope(fixture.request)
        state=fixture.store.state()
        state['sessionAvailability']={scope:{'count':0}}
        fixture.store.save(state)
        first=fixture.store.show(fixture.request,request_id='cold',refill=False)
        self.assertEqual(len(first['cards']),5)
        self.assertEqual(fixture.store.show(fixture.request,request_id='cold',refill=False)['cards'],first['cards'])
        state=fixture.store.state()
        self.assertEqual(len(state['exposures']),5)
        self.assertTrue(all('balanceScope' not in e for e in state['exposures']))
        state['sessionAvailability'][scope]['count']=1
        fixture.store.save(state)
        self.assertEqual(fixture.store.status(fixture.request)['available'],7)

    def test_engineering_does_not_imply_all_natural_sciences(self):
        areas=broad_interests([{'theme':'software engineering'}])
        self.assertNotIn('自然科学',areas)

    def test_default_discovery_does_not_run_unpersonalized_web_search(self):
        empty={'items':[],'errors':[],'stale':False}
        rss=Mock();rss.load.return_value=empty
        social=Mock();social.cached.return_value=empty
        CombinedDiscoveryStore(rss,social).load()
        social.load.assert_not_called()
        rss.load.assert_called_once()

    def test_receipts_and_restart_do_not_count_delivery_twice(self):
        from test_skill_cache import CacheTests
        from tide.feed.skill_cache import FeedStore
        from tide.core.settings import write_json
        fixture=CacheTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        fixture.request['history']='project'
        cards=fixture.seed(20)
        for c in cards[:15]:
            c['references']=[{'session_id':'fixture'}]
            c['contextDependencies']={'fixture':None}
        state=fixture.store.state();state['cards']=cards;fixture.store.save(state)
        first=fixture.store.show(fixture.request,request_id='mix-receipt',refill=False)
        store=FeedStore(fixture.root/'state',fixture.root/'settings')
        replay=store.show(fixture.request,request_id='mix-receipt',refill=False)
        self.assertEqual(first['cards'],replay['cards'])
        self.assertEqual(store.status(fixture.request)['recommendationBalance']['related'],5)
        second=store.show(fixture.request,refill=False)
        self.assertEqual(len(second['cards']),5)
        self.assertEqual(store.status(fixture.request)['recommendationBalance']['exploration'],0)

    def test_dedup_preserves_search_provenance_and_feed_body(self):
        rss={'id':'rss','url':'https://example.org/post','text':'Full body','feedId':'fixture'}
        search={'id':'search','url':rss['url'],'text':'Snippet','scope':'connection','evidenceType':'search-snippet'}
        result=CombinedDiscoveryStore.combine(
            {'items':[rss],'errors':[],'stale':False},
            {'items':[search],'errors':[],'stale':False})
        self.assertEqual(result['items'],[{**rss,'scope':'connection','discoveryMethods':['search','subscription']}])
        self.assertNotIn('scope',rss)

    def test_empty_optional_shard_does_not_stop_productive_refill(self):
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        from test_skill_cache import CacheTests
        from tide.core.settings import write_json
        fixture=CacheTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        from tide.core.settings import SettingsStore
        SettingsStore(fixture.store.settings_directory).set('generation.stockTarget',48)
        cards=fixture.seed(48);fixture.store.save({'cards':[]})
        job=fixture.store.refill(fixture.request,launch=lambda _:SimpleNamespace(pid=os.getpid()))
        def wave(store,batch,scope):
            state=store.state();start=len(state['cards'])
            state['cards'].extend(cards[start:start+12]);store.save(state)
            return iter([{'generated':12},{'generated':0,'error':'No eligible optional task'}])
        with patch('tide.recommendation.generation.skill_generation.generate_wave',wave):
            fixture.store.run_job(job['id'])
        status=fixture.store.status(fixture.request)
        self.assertEqual(status['available'],48)
        self.assertEqual(status['refill']['status'],'completed')

    def test_mixed_language_query_keeps_the_specific_interest(self):
        from tide.sources.social_discovery import connection_queries
        self.assertEqual(connection_queries([{'keywords':['coding agent','模型路由','任务分配']}]),
                         ['coding agent 模型路由'])
