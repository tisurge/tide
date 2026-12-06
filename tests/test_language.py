import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tide.core.language import LanguageStore, vote, original_text
from tide.core.settings import SettingsStore,DEFAULTS
from tide.app.application import Application

class LanguageTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.app=Application(self.root);self.cfg=copy.deepcopy(DEFAULTS);self.store=LanguageStore(self.root)
 def sessions(self,texts):return [{'messages':[{'role':'user','text':x} for x in texts]}]
 def test_prose_not_code_quotes_or_technical_terms(self):
  self.assertEqual(vote('帮我分析这个 error，看看 retry 为什么没生效'),'zh-CN')
  self.assertEqual(vote('Please help me understand why this request keeps failing.'),'en')
  for text in ['```python\nprint("please help me understand this error")\n```','> Please help me understand this request','https://example.com/please/help/me','{"message": "please help me understand this error"}','OK','<document>Please help me understand why this request fails</document>']:
   self.assertIsNone(vote(text))
 def test_stable_switch_ignores_one_foreign_message_and_duplicates(self):
  texts=['我想了解这个项目为什么没有完成','帮我检查这个功能还有什么问题','请解释一下这个设计有什么优点']
  self.store.observe(self.sessions(texts),{},self.cfg)
  self.assertEqual(self.store.resolve({'locale':'en-US'},self.cfg)['language'],'zh-CN')
  one='Please help me find the next useful thing to do.'
  for _ in range(12):self.store.observe(self.sessions([one]),{},self.cfg)
  self.assertEqual(self.store.resolve({},self.cfg)['language'],'zh-CN')
  for i in range(12):self.store.observe(self.sessions([f'Please explain this interesting example number {i} in detail.']),{},self.cfg)
  self.assertEqual(self.store.resolve({},self.cfg)['language'],'en')
  self.assertNotIn('interesting',self.store.path.read_text())
 def test_explicit_settings_and_request_take_precedence(self):
  self.app.settings.set('defaults.language','zh-CN')
  self.assertEqual(self.app.request({'locale':'en-US'})['language'],'zh-CN')
  self.assertEqual(self.app.request({'language':'en'})['language'],'en')
  self.assertEqual(self.app.settings.get()['defaults']['language'],'zh-CN')
 def test_auto_uses_browser_locale_and_original_message(self):
  self.assertEqual(self.app.request({'locale':'en-GB'})['language'],'en')
  self.assertEqual(self.app.request({'locale':'zh-TW'})['language'],'zh-CN')
  self.assertEqual(self.app.request({'locale':'en-US','userMessage':'给我推荐一些好玩的科学实验'})['language'],'zh-CN')
 def test_assistant_and_excluded_scope_do_not_establish_preference(self):
  self.store.observe([{'messages':[{'role':'assistant','text':'我想了解这个项目的所有具体信息'}]*5}],{},self.cfg)
  self.assertFalse(self.store.path.exists())
 def test_resolution_does_not_scan_or_call_model(self):
  with patch('tide.sessions.session_store.SessionStore.scan',side_effect=AssertionError('scan')),patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('model')):
   self.assertEqual(self.app.request({'locale':'en-US','history':'off'})['language'],'en')

 def test_duplicate_messages_in_one_batch_do_not_create_confidence(self):
  self.store.observe(self.sessions(['Please explain how this interesting system works.']*10),{},self.cfg)
  state=self.store.state({},self.cfg)
  self.assertIsNone(state['language'])
  self.assertEqual(len(state['votes']),1)
 def test_generated_opening_is_not_user_language_evidence(self):
  self.store.observe([{'messages':[{'role':'user','text':'Explain this interesting topic in clear English. [tide-topic:abc]'}]}],{},self.cfg)
  self.assertFalse(self.store.path.exists())
 def test_legacy_explicit_language_is_preserved(self):
  from tide.core.settings import write_json
  write_json(self.root/'settings.json',{'defaults':{'language':'zh-CN'}})
  self.assertEqual(self.app.language({'locale':'en-US'})['language'],'zh-CN')
 def test_english_knowledge_handoff_preserves_reading_and_evidence_rules(self):
  from tide.recommendation.reading.handoff import handoff_prompt,handoff_context
  from tide.recommendation.reading.reading import reading_instruction
  topic={'id':'idea-'+'a'*24,'language':'en','title':'A curious mechanism','hook':'See how it works.','references':[],'externalReferences':[]}
  prompt=handoff_prompt(topic,{'intent':'Understand it','questions':['How does it work?'],'notes':[]},reading_instruction('advanced',False,'en'),handoff_context(topic))
  self.assertIn('counterexamples',prompt)
  self.assertIn('Do not modify files',prompt)
  self.assertIn('[tide-topic:',prompt)
  self.assertNotRegex(prompt,'[\u3400-\u9fff]')
 def test_web_job_status_uses_browser_locale(self):
  import os
  from types import SimpleNamespace
  from tide.app.web_feed import WebFeedService as SharedRecommendationStore
  request=self.app.request({'locale':'en-US'})
  job=self.app.feed.refill(request,lambda _:SimpleNamespace(pid=os.getpid()))
  web=SharedRecommendationStore(self.root)
  self.assertEqual(web.public({'locale':'en-US'})['job']['id'],job['id'])
  self.assertNotEqual(web.public({'locale':'zh-CN'})['job'].get('id'),job['id'])
 def test_invalid_language_is_rejected_before_resolution(self):
  with self.assertRaises(ValueError):self.app.request({'language':'fr'})
 def test_language_stock_isolated_and_settings_unchanged(self):
  zh=self.app.request({'language':'zh-CN','history':'off','external':'off'})
  en=self.app.request({'language':'en','history':'off','external':'off'})
  self.assertNotEqual(self.app.feed.scope(zh),self.app.feed.scope(en))
  self.assertEqual(self.app.settings.get()['defaults']['language'],'auto')
 def test_bare_invocation_keeps_codex_and_trae_language_consistent(self):
  texts=['我想了解这个项目为什么没有完成','帮我检查这个功能还有什么问题','请解释一下这个设计有什么优点']
  self.store.observe(self.sessions(texts),{},self.cfg)
  codex_bare=self.app.request({'agent':'codex','conversationLanguage':'en','locale':'en-US'})
  trae_bare=self.app.request({'agent':'trae','conversationLanguage':'zh-CN','locale':'zh-CN'})
  self.assertEqual(codex_bare['language'],'zh-CN')
  self.assertEqual(trae_bare['language'],'zh-CN')
  # Active chat prose or currentContext still honors the current conversation language.
  active_en=self.app.request({'agent':'codex','conversationLanguage':'en','currentContext':'distributed consensus'})
  self.assertEqual(active_en['language'],'en')
  msg_en=self.app.request({'agent':'codex','userMessage':'Please show me interesting distributed systems papers.'})
  self.assertEqual(msg_en['language'],'en')
  # Cold-start without established history still honors conversationLanguage.
  with tempfile.TemporaryDirectory() as cold_dir:
   cold_app=Application(Path(cold_dir))
   self.assertEqual(cold_app.request({'conversationLanguage':'zh-CN','locale':'en-US'})['language'],'zh-CN')
   self.assertEqual(cold_app.request({'conversationLanguage':'en','locale':'zh-CN'})['language'],'en')
 def test_english_mode_blocks_cjk_queries_materials_and_cached_cards(self):
  import time
  from tide.core.settings import write_json
  from tide.recommendation.reading.card_presentation import card_display
  from tide.sources.social_discovery import connection_queries
  from tide.sources.source_identity import is_cjk_material
  profiles=[{'searchQueries':['python 茅台酒桌消费','python memory profiler']},
            {'searchQueries':['茅台酒桌 微醺消费']}]
  self.assertEqual(connection_queries(profiles,latin_required=False),['python 茅台酒桌消费','茅台酒桌 微醺消费','python memory profiler'])
  self.assertEqual(connection_queries(profiles,latin_required=True),['python memory profiler'])
  cjk_ref={'url':'https://m.thepaper.cn/newsDetail_forward_31582681',
           'title':'不应酬、不敬酒、不喝醉，00后的酒桌真“不登”了?_澎湃号·湃客_澎湃新闻-The Paper',
           'web_id':'w-cjk','seed':False,'discoveryMethods':['search']}
  en_ref={'url':'https://example.org/low-abv-report',
          'title':'Youth Beverage Trends Report',
          'web_id':'w-en','seed':False,'discoveryMethods':['search']}
  en_ref_2={'url':'https://example.org/fermentation-notes',
            'title':'Fermentation Chemistry Notes',
            'web_id':'w-en-2','seed':False,'discoveryMethods':['search']}
  self.assertTrue(is_cjk_material(cjk_ref))
  self.assertFalse(is_cjk_material(en_ref))
  rendered=card_display({'title':'Low-ABV Beverage Shifts','hook':'A concise look at beverage fermentation.',
                         'language':'en','externalReferences':[en_ref,en_ref_2]})
  self.assertIn('Source: [Youth Beverage Trends Report](https://example.org/low-abv-report); [Fermentation Chemistry Notes](https://example.org/fermentation-notes)',rendered)
  self.assertNotIn('；',rendered)
  raw={'history':'off','external':'off','types':['knowledge'],'language':'en'}
  req=self.app.request(raw)
  scope=self.app.feed.scope(req)
  polluted={'id':'idea-'+'1'*24,'title':'Young Chinese are replacing drink until drunk',
            'hook':'A 2025 youth drinking insight report found low-ABV growth.','category':'Reading',
            'direction':'自由探索','cacheScope':scope,'baseScope':scope,'validUntil':time.time()+3600,
            'presentation':'Polluted card','createdAt':'2026-11-26T00:00:00Z','language':'en',
            'references':[],'externalReferences':[cjk_ref],'acquisition':['search']}
  clean={'id':'idea-'+'2'*24,'title':'Low-ABV Fermentation Shifts',
         'hook':'How low-alcohol beverage chemistry preserves aromatics.','category':'Reading',
         'direction':'自由探索','cacheScope':scope,'baseScope':scope,'validUntil':time.time()+3600,
         'presentation':'Clean card','createdAt':'2026-11-26T00:00:00Z','language':'en',
         'references':[],'externalReferences':[en_ref],'acquisition':['search']}
  state=self.app.feed.state();state['cards']=[polluted,clean];self.app.feed.save(state)
  inv=self.app.feed._inventory(self.app.feed.state(),scope,time.time(),req,balance=False)
  self.assertEqual([c['id'] for c in inv],[clean['id']])
  # Explicit Chinese topic in English output still permits matching Chinese sources.
  explicit_cjk_req=self.app.request({**raw,'topics':['澎湃新闻 微醺']})
  explicit_scope=self.app.feed.scope(explicit_cjk_req)
  polluted_explicit={**polluted,'id':'idea-'+'3'*24,'cacheScope':explicit_scope,'baseScope':explicit_scope}
  state=self.app.feed.state();state['cards'].append(polluted_explicit);self.app.feed.save(state)
  inv_explicit=self.app.feed._inventory(self.app.feed.state(),explicit_scope,time.time(),explicit_cjk_req,balance=False)
  self.assertEqual([c['id'] for c in inv_explicit],[polluted_explicit['id']])
 def test_english_task_limits_and_commonmark_safe_source_titles(self):
  from tide.recommendation.reading.card_presentation import clean_cached_presentation
  from tide.recommendation.reading.card_presentation import clean_source_title
  from tide.recommendation.reading.small_tasks import validate_task
  en_task={
   'purpose':'fun','format':'webpage','materials':'sample',
   'deliverable':'A self-contained browser Texas Hold\'em pot-odds trainer that deals realistic draw scenarios, records Call or Fold decisions, and grades EV across 10 hands with an interactive odds breakdown.',
   'curiosity':'Compare intuitive call/fold instincts against exact combinatoric draw equity and pot odds in real time.',
   'firstStep':'Build the single-page deck, draw state generator, and exact out-counting evaluator in index.html.',
   'doneWhen':'Ten playable draw hands render cleanly, accept Call/Fold choices, and show exact draw equity vs pot odds.',
   'steps':[
    'Implement standard 52-card dealing and realistic flop/turn draw scenarios with pot and bet sizing in index.html.',
    'Compute exact turn/river outs, equity percentage, required pot odds, and +EV/-EV verdict after each player action.',
   ],
  }
  self.assertGreater(len(en_task['deliverable']),180)
  self.assertIsNone(validate_task(en_task,[],[],[],language='zh-CN'))
  self.assertIsNotNone(validate_task(en_task,[],[],[],language='en'))
  hn_title='Show HN: Langy, an automated AI engineer (we gave it a robot body) [video]'
  self.assertEqual(clean_source_title(hn_title),'Show HN: Langy, an automated AI engineer (we gave it a robot body) (video)')
  gh_trunc='GitHub - mkurup27/cold-start-latency-on-serverless-inference: A reproducible measurement of LLM cold start latency, decomposed phase by phase on self-hosted vLLM and observed on pooled serverless. Har'
  cleaned_gh=clean_source_title(gh_trunc)
  self.assertTrue(cleaned_gh.startswith('mkurup27/cold-start-latency-on-serverless-inference — '))
  self.assertFalse(cleaned_gh.endswith('Har'))
  cached='**Title**\n\nBody\n\n来源：[Show HN: Langy [video]](https://example.org/x)'
  self.assertIn('[Show HN: Langy (video)](https://example.org/x)',clean_cached_presentation(cached))
  self.assertEqual(clean_source_title("Don&#x27;t trust &amp; verify"),"Don't trust & verify")
 def test_east_asian_prose_filter_github_discussion_pill_and_unique_en_catalog(self):
  import json
  from tide.recommendation.reading.card_presentation import card_type_label
  from tide.sources.source_identity import is_cjk_card_prose, is_cjk_material
  self.assertTrue(is_cjk_material({'title':'東京大学の新しい研究','url':'https://example.jp/a'}))
  self.assertTrue(is_cjk_material({'title':'한국어 인공지능 모델 분석','url':'https://example.kr/b'}))
  self.assertTrue(is_cjk_card_prose({'title':'为什么本地缓存需要幂等锁','hook':'English hook'}))
  self.assertFalse(is_cjk_card_prose({'title':'Why Idempotent Locks Matter','hook':'Pure English hook for readers.'}))
  gh_issue={'language':'en','category':'knowledge','externalReferences':[{'url':'https://github.com/openai/codex/issues/123','title':'Issue 123'}]}
  self.assertEqual(card_type_label(gh_issue,language='en'),'Discussion')
  gh_repo={'language':'en','category':'knowledge','externalReferences':[{'url':'https://github.com/openai/codex','title':'openai/codex'}]}
  self.assertEqual(card_type_label(gh_repo,language='en'),'Open Source')
  catalog_path=Path(__file__).resolve().parents[1]/'src/tide/app/messages-en.json'
  seen=set();dupes=[]
  def check_pairs(pairs):
   for k,_ in pairs:
    if k in seen:dupes.append(k)
    seen.add(k)
   return dict(pairs)
  catalog=json.loads(catalog_path.read_text(encoding='utf-8'),object_pairs_hook=check_pairs)
  self.assertEqual(dupes,[])
  self.assertEqual(catalog['工程实践'],'Engineering')
  self.assertEqual(catalog['猜错了我'],'Misread my interest')

if __name__=='__main__':unittest.main()
