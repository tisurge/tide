import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from tide.sources.content_selection import ContentIndex, usable, select_index_materials
from tide.recommendation.rules.diversity import allowed_material, spread_materials, publisher, material_block
from tide.sources.social_discovery import OpenDiscoveryStore, search_materials
from tide.core.settings import DEFAULTS


def material(uid,topic='game engines',entity='godot',concept=None,host='example.com',area='技术与工程'):
    return {'id':uid,'web_id':uid,'title':uid,'url':f'https://{host}/{uid}','text':'The engine skips rendering when nothing on screen changes.',
            'content':{'area':area,'topic':topic,'entities':[entity] if entity else [],'concept':concept or uid,
                       'kind':'explanation','gain':'不变的画面可以跳过渲染。','quote':'skips rendering when nothing on screen changes','quality':.8}}


class ContentTests(unittest.TestCase):
    def setUp(self):
        patcher=patch("tide.sources.content_selection.ArticleStore.enrich",lambda self,items,limit=12:items)
        patcher.start();self.addCleanup(patcher.stop)

    def test_broad_relevance_follows_each_users_interests(self):
        from tide.sources.content_selection import broad_interests, broadly_related
        history = material('rome', topic='Roman roads', entity='Rome', area='历史与考古')
        tech = material('chip', topic='semiconductor fabrication', entity='chip')
        politics = material('election', topic='election campaign', entity='candidate', area='社会与行为')
        mixed = broad_interests([{'theme': 'programming'}, {'theme': 'ancient history'}])
        self.assertTrue(broadly_related(history, mixed))
        self.assertTrue(broadly_related(tech, mixed))
        self.assertFalse(broadly_related(politics, mixed))
        self.assertTrue(broadly_related(history, broad_interests([])))
        self.assertTrue(broadly_related(tech, broad_interests([{'theme': 'unknown specialty'}])))
        policy = material('policy', topic='AI regulation', entity='AI', area='社会与行为')
        self.assertTrue(broadly_related(policy, broad_interests([{'theme': '编程'}])))
        self.assertTrue(broadly_related(material('unknown', area='new category'), mixed))

    def test_targeted_new_supply_gets_a_turn_without_overriding_novelty(self):
        items=[{'id':str(i),'title':f'Distinct {i}','url':f'https://example.com/{i}'} for i in range(30)]
        preferred={items[-1]['id']}
        chosen=select_index_materials(items,1,priority_ids=preferred)
        self.assertEqual(chosen[0]['id'],items[-1]['id'])
        chosen=select_index_materials(items,1,[{'externalReferences':[items[-1]]}],preferred)
        self.assertNotEqual(chosen[0]['id'],items[-1]['id'])
        # Polling a feed later never grants this explicit replenishment priority.
        plain=select_index_materials(items,1)
        for item in items:item['fetchedAt']='2099-01-01'
        self.assertEqual(select_index_materials(items,1),plain)

    def test_fetch_time_and_transport_do_not_determine_index_sampling(self):
        items=[{**material(str(i)), 'title':f'Unique subject {i}', 'fetchedAt':'2026-09-01T00:00:00Z'} for i in range(80)]
        expected=[m['id'] for m in select_index_materials(items,20)]
        changed=[{**m,'fetchedAt':'2026-09-27T12:00:00Z' if int(m['id'])%2 else '2026-01-01T00:00:00Z',
                  'source':'Narrow feed' if int(m['id'])%2 else 'Broad search','evidenceType':'feed-body' if int(m['id'])%2 else 'search-snippet'} for m in items]
        self.assertEqual([m['id'] for m in select_index_materials(changed,20)],expected)
        self.assertEqual([m['id'] for m in select_index_materials(list(reversed(changed)),20)],expected)
        # Recent polling cannot push all older, unseen materials behind a feed.
        self.assertTrue(any(int(i)%2 for i in expected))
        self.assertTrue(any(not int(i)%2 for i in expected))

    def test_index_sampling_still_avoids_seen_articles_and_repeated_titles(self):
        seen=material('seen');a={**material('a',topic='fermentation',entity=''),'title':'Sourdough fermentation process'}
        b={**material('b',topic='fermentation',entity=''),'title':'Sourdough fermentation process'}
        c={**material('c',topic='ceramic pigments',entity=''),'title':'Ancient ceramic pigments'}
        selected=select_index_materials([seen,a,b,c],2,[{'externalReferences':[seen]}])
        self.assertNotIn(seen,selected)
        self.assertIn(c,selected)
        self.assertEqual(len(selected),2)

    def test_event_updates_are_cached_as_ineligible_not_classification_failures(self):
        calls=[]
        def model(prompt,schema,stage):
            calls.append(stage)
            self.assertIn('event_update',schema['properties']['rejected']['items']['properties']['kind']['enum'])
            return {'items':[], 'rejected':[{'id':'notice','kind':'event_update'}]},'fake'
        with tempfile.TemporaryDirectory() as tmp:
            index=ContentIndex(Path(tmp),model,DEFAULTS)
            first,stats=index.enrich([material('notice')])
            self.assertFalse(usable(first[0]));self.assertEqual(stats['failed'],0)
            second,stats=index.enrich([material('notice')])
            self.assertEqual(second,first);self.assertEqual(stats['cached'],1)
            self.assertEqual(len(calls),1)

    def test_same_product_different_urls_sites_and_crossposts_share_limit(self):
        a=material('a');b=material('b',host='reddit.com');c=material('c',topic='image tools',entity='other project')
        for candidate in (a,b):
            self.assertFalse(allowed_material(candidate,[{'externalReferences':[a]}],exploration=True))
        self.assertEqual(spread_materials([a,b,c],[],12),[a,c])
        # This is not a hard-coded Godot rule.
        x=material('x',entity='copilot',topic='assistant tools')
        y=material('y',entity='copilot',topic='programming workflow',host='another.org')
        self.assertFalse(allowed_material(y,[],[x]))
        same_fact=material('z',topic='other topic',entity='different name',concept='x')
        self.assertFalse(allowed_material(same_fact,[{'externalReferences':[x]}]))

    def test_topic_plural_and_product_suffix_do_not_create_new_subjects(self):
        a=material('a',topic='urban heat islands',entity='city project')
        b=material('b',topic='urban heat island',entity='unrelated object')
        self.assertFalse(allowed_material(b,[{'externalReferences':[a]}],exploration=True))
        a=material('a',entity='github copilot')
        b=material('b',topic='new topic',entity='github copilot runtime')
        self.assertFalse(allowed_material(b,[],[a]))

    def test_cross_chunk_subject_wording_does_not_escape_novelty(self):
        for first,second in [('cast iron seasoning','cookware seasoning'),
                             ('food fermentation','sourdough fermentation')]:
            a=material('a',topic=first,entity='')
            b=material('b',topic=second,entity='')
            self.assertFalse(allowed_material(b,[],[a]))
            self.assertFalse(allowed_material(b,[{'externalReferences':[a]}],exploration=True))
        a=material('a',topic='quantum measurement',entity='')
        b=material('b',topic='software uncertainty',entity='')
        self.assertTrue(allowed_material(b,[],[a]))
        a['content']['topic']='software design'; b['content']['topic']='garden design'
        self.assertTrue(allowed_material(b,[],[a]))

    def test_feedback_scope_and_organic_interest_do_not_make_exploration_repetition(self):
        old=material('a');new=material('b');unrelated=material('c',topic='volcanoes',entity='etna',area='geology')
        for feedback in ('dismissed','known','saved','opened',''):
            past=[{'feedback':feedback,'externalReferences':[old]}]
            self.assertTrue(allowed_material(unrelated,past,exploration=True))
            self.assertFalse(allowed_material(new,past,exploration=True))
        # Deep/bridge can revisit a subject with a different knowledge point.
        self.assertTrue(allowed_material(new,[{'externalReferences':[old]}]))
        self.assertTrue(allowed_material(new,[{'feedback':'dismissed','externalReferences':[old]}]))
        self.assertTrue(allowed_material(new,[{}]*48+[{'externalReferences':[old]}],exploration=True))
        self.assertFalse(allowed_material(old,[{}]*100+[{'externalReferences':[old]}],exploration=True))
        self.assertFalse(allowed_material(new,[{}]*48+[{'externalReferences':[old]}]*2,exploration=True))

    def test_platform_is_not_a_subject_and_subdomain_not_new_publisher(self):
        self.assertEqual(publisher({'url':'https://science.nasa.gov/foo'}),publisher({'url':'https://www.nasa.gov/bar'}))
        a=material('r/physics/comments/aaa',topic='optics',entity='prisms',host='reddit.com',area='physics')
        b=material('r/AskHistorians/comments/bbb',topic='roman roads',entity='rome',host='reddit.com',area='history')
        self.assertNotEqual(publisher(a),publisher(b))
        self.assertTrue(allowed_material(b,[{'feedback':'dismissed','externalReferences':[a]}],exploration=True))

    def test_classification_is_cached_grounded_and_failure_closed(self):
        a=material('a')
        model=Mock(return_value=({'items':[{'id':'a',**a['content']}]},'model'))
        with tempfile.TemporaryDirectory() as tmp:
            idx=ContentIndex(Path(tmp),model,DEFAULTS)
            first,stats=idx.enrich([a]);self.assertTrue(usable(first[0]));self.assertEqual(stats['classified'],1)
            props=model.call_args.args[1]['properties']['items']['items']['properties']
            self.assertEqual(props['id']['enum'],['a'])
            for field in ('topic','gain','concept','quote'):
                self.assertNotIn('enum',props[field])
            self.assertNotIn('enum',props['entities']['items'])
            idx.enrich([a]);self.assertEqual(model.call_count,1)
            # Changed evidence invalidates cache; invented quote can't pass.
            changed={**a,'text':'A new article without the claimed rendering mechanism.'}
            result,_=idx.enrich([changed]);self.assertFalse(usable(result[0]))
            self.assertEqual(model.call_count,2)
            model.side_effect=RuntimeError('transport failed')
            result,stats=idx.enrich([{**a,'id':'b'}]);self.assertEqual(result,[]);self.assertEqual(stats['failed'],1)

    def test_release_promotion_and_teasers_never_pass_quality_gate(self):
        for kind in ('release','promotion','roundup','insufficient'):
            m=material('a');m['content']['kind']=kind
            self.assertFalse(usable(m))
        m=material('a');m['content']['quality']=.3
        self.assertFalse(usable(m))

    def test_new_screening_policy_retries_old_negatives_with_a_bounded_budget(self):
        from tide.core.settings import read_json, write_json
        items = [material('good'), material('release'), material('thin')]
        def classify(prompt, schema, stage):
            rows = json.loads(prompt.split('\n')[-1])['materials']
            return {'items': [{'id': 'good', **items[0]['content']}] if any(m['id'] == 'good' for m in rows) else [],
                    'rejected': [{'id': m['id'], 'kind': 'release' if m['id'] == 'release' else 'insufficient'}
                                 for m in rows if m['id'] != 'good']}, 'fake'
        with tempfile.TemporaryDirectory() as tmp:
            model = Mock(side_effect=classify)
            index = ContentIndex(Path(tmp), model, DEFAULTS)
            index.enrich(items)
            cache = read_json(index.path, {})
            for entry in cache.values(): entry.pop('screeningPolicy')
            write_json(index.path, cache)
            model.reset_mock()
            out, stats = index.enrich(items, budget=0)
            self.assertEqual([m['id'] for m in out], ['good'])
            model.assert_not_called()
            _, stats = index.enrich(items, budget=1, ordered=True)
            self.assertEqual((stats['cached'], stats['classified'], stats['deferred']), (1, 1, 1))
            index.enrich(items, budget=1, ordered=True)
            self.assertEqual(model.call_count, 2)
            _, stats = index.enrich(items)
            self.assertEqual(stats['cached'], 3)
            self.assertEqual(model.call_count, 2)

    def test_rejected_rows_are_cached_without_fabricated_knowledge(self):
        model=Mock(return_value=({'items':[], 'rejected':[{'id':'a','kind':'promotion'}]},'model'))
        with tempfile.TemporaryDirectory() as tmp:
            index=ContentIndex(Path(tmp),model,DEFAULTS)
            result,stats=index.enrich([material('a')])
            self.assertEqual(stats['classified'],1)
            self.assertEqual(result[0]['content']['kind'],'promotion')
            self.assertFalse(usable(result[0]))
            index.enrich([material('a')]);model.assert_called_once()

    def test_broad_area_diversity_is_soft_but_subject_repetition_is_hard(self):
        assigned=[material(str(i),topic=f'subject {i}',entity=f'object {i}') for i in range(3)]
        fourth=material('fourth',topic='new subject',entity='new object',host='another.example')
        other=material('art',topic='paper sculpture',entity='sculptor',host='third.example',area='艺术与创作')
        self.assertTrue(allowed_material(fourth,[],assigned))
        self.assertEqual(spread_materials([fourth,other],[],1,assigned)[0]['id'],'art')
        self.assertEqual(len(spread_materials([fourth,other],[],2,assigned)),2)
        repeated=material('repeat',topic='subject 0',entity='object 0',area='艺术与创作')
        self.assertEqual(material_block(repeated,[],assigned),'same_subject_in_batch')
        distinct=[material(str(i),topic=f'subject {i}',entity=f'object {i}') for i in range(12)]
        self.assertEqual(len(spread_materials(distinct,[],12)),12)

    def test_open_search_keeps_later_results_up_to_shared_pool_capacity(self):
        results=[{'url':'https://museum.example/optics','title':'Prisms',
                  'snippet':'Prisms separate colors because the refractive index depends on wavelength.'}]
        results += [{'url':f'https://reddit.com/r/science/comments/abc{i}/topic',
                     'title':f'Article {i}', 'snippet':'A sufficiently detailed public description of a scientific observation.'}
                    for i in range(110)]
        items=search_materials(results,2000000000,open_web=True)
        self.assertEqual(len(items),111)
        self.assertEqual(items[0]['url'],'https://museum.example/optics')
        self.assertIn('abc109',items[-1]['url'])
        many=[{'url':f'https://public.example/{i}','title':f'Item {i}','snippet':'A sufficiently detailed public description of a scientific observation.'} for i in range(450)]
        self.assertEqual(len(search_materials(many,2000000000,open_web=True)),400)

    def test_open_search_is_not_restricted_to_platform_or_topic_whitelist(self):
        search=Mock(return_value={'searchCount':6,'queries':['documented optical phenomenon'], 'results':[
            {'url':'https://museum.example/optical-experiment','title':'A documented experiment',
             'snippet':'The prism separates light into different colors because refraction varies with wavelength.'}]})
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp)
            from tide.core.ledger import LedgerStore
            LedgerStore(directory/'skill', directory).save({'cards':[{'id':'idea-'+'a'*24,'hook':'PRIVATE SECRET','externalReferences':[material('a')]}]})
            store=OpenDiscoveryStore(directory,search,clock=lambda:2000000000)
            result=store.load()
            request=search.call_args.args[0]
            self.assertEqual(request['mode'],'open');self.assertIn('godot',request['recentSubjects'])
            self.assertNotIn('PRIVATE SECRET',json.dumps(request))
            self.assertEqual(len(result['items']),1);self.assertEqual(result['queries'],['documented optical phenomenon'])
            store.load();search.assert_called_once()
            store.load(refresh=True,excluded=['roman roads']);self.assertEqual(search.call_count,2)
        for url in ('http://127.0.0.1/a','http://localhost/a','https://host.internal/a','https://x.com/search?q=foo'):
            self.assertEqual(search_materials([{'url':url,'title':'title','snippet':'x'*60}],2000000000,open_web=True),[])
    def test_public_pool_retains_unused_articles_and_expires_old_ones(self):
        stamp=[2000000000]
        result=lambda suffix:{'searchCount':1,'queries':[suffix],'results':[{
            'url':f'https://museum.example/{suffix}', 'title':suffix,'snippet':'A sufficiently detailed description of the historical mechanism and material evidence.'}]}
        search=Mock(side_effect=[result('first'),result('second'),result('third')])
        with tempfile.TemporaryDirectory() as tmp:
            store=OpenDiscoveryStore(Path(tmp),search,clock=lambda:stamp[0])
            store.load();stamp[0]+=3600
            second=store.load(refresh=True)
            self.assertEqual(len(second['items']),2)
            stamp[0]+=8*86400
            third=store.load(refresh=True)
            self.assertEqual(len(third['items']),1)
            self.assertEqual(third['items'][0]['title'],'third')



class PersistenceTests(unittest.TestCase):
    def test_exposure_survives_card_window_and_feedback_is_updated(self):
        from tide.app.application import Application
        from tide.app.web_feed import WebFeedService
        with tempfile.TemporaryDirectory() as tmp:
            app=Application(tmp)
            old={'id':'idea-'+'a'*24,'title':'old','direction':'自由探索','externalReferences':[material('old')],
                 'references':[],'hook':'h','why':'w','deliveredAt':100}
            app.feed.save({'cards':[old],'exposures':[{'id':old['id'],'title':'old','externalReferences':[material('old')]}]})
            web=WebFeedService(app)
            web.feedback(old['id'],'dismissed')
            self.assertEqual(app.feed.get_card(old['id'])['feedback'],'dismissed')
            reopened=WebFeedService(Application(tmp))
            self.assertEqual(reopened.public()['topics'][0]['feedback'],'dismissed')
            self.assertFalse(allowed_material(material('another'),reopened.ledger.state()['exposures'],exploration=True))

    def test_old_unindexed_card_can_block_same_named_product_across_publishers(self):
        old={'title':'Godot 4.7 rendering improvements','url':'https://blog.example/old'}
        self.assertFalse(allowed_material(material('new'),[{'externalReferences':[old]}],exploration=True))
        self.assertTrue(allowed_material(material('new',entity='other product',topic='another subject'),[{'externalReferences':[old]}],exploration=True))

    def test_screening_calls_are_small_and_a_failed_call_is_retried_once_as_halves(self):
        from tide.sources.content_selection import SCREEN_ITEMS, SCREEN_BATCH_CHARS, screen_chunks
        from tide.core.providers import CallTimeout
        self.assertEqual([len(c) for c in screen_chunks([(material(str(i)),'d') for i in range(23)])],[SCREEN_ITEMS,SCREEN_ITEMS,3])
        # Text and title are counted as sent (capped), so ten full-length articles need two calls.
        long=[({**material(str(i)),'title':'t'*1000,'text':'x'*SCREEN_BATCH_CHARS},'d') for i in range(SCREEN_ITEMS)]
        self.assertEqual([len(c) for c in screen_chunks(long)],[SCREEN_ITEMS-1,1])
        calls=[]
        def model(prompt,schema,stage):
            rows=json.loads(prompt.split('\n')[-1])['materials'];ids=[r['id'] for r in rows];calls.append(ids)
            if len(calls)==1: raise CallTimeout('stalled')
            if 'bad' in ids: raise RuntimeError('bad row')
            return {'items':[{'id':i,**material(i)['content']} for i in ids]},'fake'
        with tempfile.TemporaryDirectory() as tmp:
            index=ContentIndex(Path(tmp),model,DEFAULTS)
            index.articles.fetcher=lambda _: {}
            mats=[material(i,topic=f'topic {i}',entity=i) for i in ['a','b','c','bad','d','e','f','g']]
            result,stats=index.enrich(mats)
        # The stalled call is retried once as two halves; the half with a broken row then fails,
        # the other half is screened.
        self.assertEqual([len(c) for c in calls],[8,4,4])
        clean=next(c for c in calls[1:] if 'bad' not in c)
        self.assertEqual(sorted(m['id'] for m in result),sorted(clean))
        self.assertEqual((stats['calls'],stats['timeouts'],stats['retried'],stats['failed']),(3,1,8,4))

    def test_first_batch_chunks_preserve_every_article_and_evidence_window(self):
        from tide.sources.content_selection import screen_chunks
        pairs=[({'id':str(i),'title':'t'*300,'text':'evidence '*600},str(i)) for i in range(13)]
        chunks=screen_chunks(pairs,max_items=5,max_chars=20000)
        self.assertEqual([p for chunk in chunks for p in chunk],pairs)
        self.assertTrue(all(len(chunk)<=5 for chunk in chunks))
        seen=[]
        def model(prompt,schema,stage):
            rows=json.loads(prompt.split('\n')[-1])['materials'];seen.extend(rows)
            return {'items':[{'id':m['id'],**material(m['id'])['content']} for m in rows]},'fixture'
        with tempfile.TemporaryDirectory() as tmp:
            inputs=[material(str(i),topic=f'topic {i}',entity=str(i)) for i in range(13)]
            wide=ContentIndex(Path(tmp)/'wide',model,DEFAULTS);wide.article_budget=0
            expected,_=wide.enrich(inputs)
            original=list(seen);seen.clear()
            compact=ContentIndex(Path(tmp)/'compact',model,DEFAULTS);compact.article_budget=0
            compact.screen_items,compact.screen_chars=5,20000
            actual,_=compact.enrich(inputs)
            self.assertEqual(actual,expected)
            self.assertEqual(sorted(seen,key=lambda x:x['id']),sorted(original,key=lambda x:x['id']))

    def test_screening_and_pairing_calls_have_short_deadlines(self):
        from tide.core.providers import ModelClient, CODEX_SECONDS
        seen=[]
        client=ModelClient({**DEFAULTS,'provider':'codex'})
        with patch.object(ModelClient,'_codex',lambda self,prompt,schema,seconds: seen.append(seconds) or ({},'m',{})):
            for stage in ('content-index','anchor-pairing','topics','card-1','card-8-refill','card-1-early','card-1-review'):
                client('p',{},stage)
        self.assertEqual(seen,[150,120,CODEX_SECONDS,180,180,180,CODEX_SECONDS])

    def test_timeout_records_queue_and_execution_separately(self):
        from tide.core.providers import ModelClient, CallTimeout, CODEX_SECONDS
        self.assertEqual(CODEX_SECONDS, 600)
        client = ModelClient({**DEFAULTS, 'provider':'codex'})
        with patch.object(ModelClient, '_codex', side_effect=CallTimeout('timeout')):
            with self.assertRaises(CallTimeout):
                client('p', {}, 'todo-extract')
        self.assertEqual(client.calls[-1]['status'], 'timeout')
        self.assertIn('queuedSeconds', client.calls[-1])
        self.assertIn('executionSeconds', client.calls[-1])

    def test_index_budget_and_empty_probe_do_not_call_model(self):
        calls=[]
        def model(prompt,schema,stage):
            rows=json.loads(prompt.split('\n')[-1])['materials'];calls.append(len(rows))
            return {'items':[{'id':r['id'],**material(r['id'])['content']} for r in rows]},'fake'
        with tempfile.TemporaryDirectory() as tmp:
            index=ContentIndex(Path(tmp),model,DEFAULTS)
            index.articles.fetcher=lambda _: {}
            mats=[material(str(i)) for i in range(100)]
            result,stats=index.enrich(mats,budget=0)
            self.assertEqual(result,[]);self.assertEqual(calls,[])
            result,stats=index.enrich(mats,budget=40)
            self.assertEqual(sum(calls),40);self.assertEqual(stats['deferred'],60)
            self.assertEqual(len(result),40)
            index.enrich(mats,budget=0);self.assertEqual(sum(calls),40)

class ArticleEvidenceIntegrationTests(unittest.TestCase):
    def test_legacy_thin_rejection_is_reconsidered_once_without_resetting_good_cache(self):
        from tide.core.settings import read_json, write_json
        thin={**material('thin'),'text':'A short discovery excerpt.'}
        good=material('good')
        def initial(prompt,schema,stage):
            return {'items':[{'id':'good',**good['content']}],
                    'rejected':[{'id':'thin','kind':'insufficient'}]},'fake'
        with tempfile.TemporaryDirectory() as tmp:
            index=ContentIndex(Path(tmp),initial,DEFAULTS);index.articles.fetcher=Mock(return_value={})
            index.enrich([thin,good])
            cache=read_json(index.path,{})
            for entry in cache.values():entry.pop('articleFetchVersion',None)
            write_json(index.path,cache)
            def retry(prompt,schema,stage):
                rows=json.loads(prompt.split('\n')[-1])['materials']
                self.assertEqual([row['id'] for row in rows],['thin'])
                return {'items':[],'rejected':[{'id':'thin','kind':'insufficient'}]},'fake'
            index.model=Mock(side_effect=retry)
            _,stats=index.enrich([thin,good]);self.assertEqual(stats['cached'],1)
            _,stats=index.enrich([thin,good]);self.assertEqual(stats['cached'],2)
            index.model.assert_called_once()

    def test_article_request_budget_is_shared_across_refill_rounds(self):
        def model(prompt,schema,stage):
            rows=json.loads(prompt.split('\n')[-1])['materials']
            return {'items':[], 'rejected':[{'id':m['id'],'kind':'insufficient'} for m in rows]},'fake'
        fetch=Mock(return_value={})
        with tempfile.TemporaryDirectory() as tmp:
            index=ContentIndex(Path(tmp),model,DEFAULTS);index.articles.fetcher=fetch
            for offset,size,expected in ((0,40,40),(40,40,40),(80,40,40),(120,8,0)):
                mats=[{**material(str(i)),'text':'thin excerpt'} for i in range(offset,offset+size)]
                _,stats=index.enrich(mats)
                self.assertEqual(stats['articleRequests'],expected)
            self.assertEqual(fetch.call_count,120)
            self.assertEqual(index.article_budget,0)

    def test_fetched_evidence_and_quote_survive_index_cache_hit(self):
        original=material('article');original['text']='A short discovery excerpt without the explanation.'
        body='A meaningful body explains why the phenomenon occurs. '*20
        fetch=Mock(return_value={'text':body,'url':original['url']})
        def model(prompt,schema,stage):
            data=json.loads(prompt.split('\n')[-1]);self.assertIn(body[:50],data['materials'][0]['text'])
            return {'items':[{'id':'article',**original['content'],'quote':body[:50]}],'rejected':[]},'fake'
        model=Mock(side_effect=model)
        with tempfile.TemporaryDirectory() as tmp:
            index=ContentIndex(Path(tmp),model,DEFAULTS);index.articles.fetcher=fetch
            first,stats=index.enrich([original])
            self.assertEqual(stats['articleExcerpts'],1)
            self.assertTrue(usable(first[0]));self.assertIn(first[0]['content']['quote'],first[0]['text'])
            second,_=index.enrich([original],budget=0)
            self.assertEqual(second,first)
            model.assert_called_once();fetch.assert_called_once()


if __name__=='__main__':unittest.main()
