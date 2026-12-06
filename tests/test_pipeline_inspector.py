from contextlib import closing
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tide.app.pipeline_inspector import PipelineInspector
from tide.core.settings import write_json

class PipelineInspectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.state=self.root/'skill';self.state.mkdir()
        self.inspector=PipelineInspector(self.root,self.state)

    def test_json_drill_search_pagination_and_no_mutation(self):
        path=self.root/'material-quality.json'
        write_json(path,{str(i):{'title':'Finding '+str(i),'summary':'evidence'} for i in range(60)})
        before=path.read_bytes()
        page=self.inspector.inspect('shared:material-quality.json',offset=25)
        self.assertEqual(page['total'],60);self.assertEqual(page['rows'][0]['key'],'25')
        result=self.inspector.inspect('shared:material-quality.json',query='Finding 59')
        self.assertEqual(result['total'],1)
        value=self.inspector.inspect('shared:material-quality.json',['59','summary'])
        self.assertEqual(value['text'],'evidence')
        self.assertEqual(before,path.read_bytes())

    def test_ledger_fields_and_sensitive_keys(self):
        from tide.core.ledger import LedgerStore
        LedgerStore(self.state, self.root).save({'cards':[{'id':'idea-'+'a'*24,'title':'Kept','apiKey':'secret-value'}]})
        entry=self.inspector.inspect('ledger:cards',[0])
        self.assertNotIn('secret-value',json.dumps(entry))
        self.assertEqual(self.inspector.inspect('ledger:cards',[0,'apiKey'])['text'],'[redacted]')

    def test_sqlite_read_only_and_drill(self):
        folder=self.root/'session-context';folder.mkdir();path=folder/'sessions.sqlite3'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE transcripts (path TEXT PRIMARY KEY, signature TEXT, sid TEXT, data TEXT)')
            db.execute('INSERT INTO transcripts VALUES (?,?,?,?)',('/fixture','v1','s1',json.dumps({'title':'Sample','messages':[{'text':'hello'}]})))
        before=path.read_bytes()
        result=self.inspector.inspect('sqlite:transcripts',query='Sample')
        self.assertEqual(result['total'],1)
        self.assertEqual(self.inspector.inspect('sqlite:transcripts',['/fixture','data','messages',0,'text'])['text'],'hello')
        self.assertEqual(before,path.read_bytes())
        with self.inspector._db(path) as db:
            with self.assertRaises(sqlite3.OperationalError):db.execute('DELETE FROM transcripts')

    def test_batches_allowlist_and_symlink_escape(self):
        folder=self.state/'batches';folder.mkdir();write_json(folder/'a.json',{'jobId':'job-a','context':{'text':'fixture'}})
        row=self.inspector.inspect('skill:batches')['rows'][0]
        self.assertEqual(row['key'],'a.json')
        self.assertEqual(self.inspector.inspect('skill:batches',['a.json','jobId'])['text'],'job-a')
        with tempfile.TemporaryDirectory() as external:
            secret=Path(external)/'x.json';secret.write_text('{"secret":"hidden"}')
            (self.root/'discoveries.json').symlink_to(secret)
            self.assertNotIn('shared:discoveries.json',self.inspector.registry())
            (folder/'outside.json').symlink_to(secret)
            self.assertEqual(self.inspector.inspect('skill:batches')['total'],1)
        for dataset in ('../../etc/passwd','settings.json','shared:settings.json'):
            with self.assertRaises(ValueError):self.inspector.inspect(dataset)
        with self.assertRaises(ValueError):self.inspector.inspect('skill:batches',['../profiles.json'])

    def test_missing_corrupt_and_long_text(self):
        write_json(self.root/'material-quality.json',{'body':'x'*24010})
        text=self.inspector.inspect('shared:material-quality.json',['body'],offset=12000)
        self.assertEqual(len(text['text']),12000);self.assertEqual(text['total'],24010)
        (self.root/'discoveries.json').write_text('{invalid')
        overview=self.inspector.overview()
        statuses={d['id']:d['status'] for d in overview['datasets']}
        self.assertEqual(statuses['shared:discoveries.json'],'unreadable')
        self.assertEqual(statuses['shared:material-pool.json'],'missing')
        with self.assertRaises(ValueError):self.inspector.inspect('shared:discoveries.json')
        for args in ({'offset':-1},{'limit':51},{'limit':True},{'path':'not-list'},{'query':'x'*201}):
            with self.assertRaises(ValueError):self.inspector.inspect('shared:material-quality.json',**args)

    def test_no_network_model_or_session_scan(self):
        with patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('model')),patch('tide.sessions.session_store.SessionStore.scan',side_effect=AssertionError('scan')):
            self.inspector.overview()

    def test_reading_view_uses_record_counts_and_safe_bounded_fields(self):
        write_json(self.root/'discoveries.json',{'catalogVersion':1,'items':[{'title':'Article','url':'https://example.com','text':'x'*2000,'apiKey':'hidden'}],'errors':[]})
        item=next(x for x in self.inspector.overview()['datasets'] if x['id']=='shared:discoveries.json')
        self.assertEqual(item['count'],1);self.assertEqual(item['entryPath'],['items'])
        row=self.inspector.inspect(item['id'],item['entryPath'])['rows'][0]
        self.assertEqual(row['view']['kind'],'article');self.assertEqual(len(row['view']['text']),1200)
        self.assertNotIn('hidden',json.dumps(row))
        self.assertEqual(self.inspector.inspect(item['id'],['items',0,'text'])['total'],2000)

    def test_type_presentations_keep_distinct_content(self):
        from tide.app.pipeline_inspector import presentation
        profile=presentation({'profile':{'theme':'Robotics','keywords':['Motion'],'facts':['Concrete evidence']}})
        self.assertEqual(profile['kind'],'profile');self.assertEqual(profile['facts'],['Concrete evidence'])
        self.assertEqual(presentation({'status':'running','requested':12})['kind'],'task')
        self.assertEqual(presentation({'messages':[],'title':'Session'})['kind'],'session')
        self.assertEqual(presentation({'channel':'feedback','at':1,'value':'saved'})['kind'],'event')
        self.assertEqual(presentation([{'subject':'An interest','type':'interest'}])['kind'],'insight')

    def test_reading_record_unwraps_without_changing_raw_access(self):
        folder=self.root/'session-context';folder.mkdir();path=folder/'sessions.sqlite3'
        observations=[{'kind':'preference','subject':'Concise replies','text':'Keep answers short.',
                       'evidence':[{'quote':'Please keep it short.','messageId':'m1'}], 'apiKey':'hidden'}]
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE analyses (key TEXT PRIMARY KEY, data TEXT)')
            db.execute('INSERT INTO analyses VALUES (?,?)',('record-key',json.dumps(observations)))
        before=path.read_bytes()
        result=self.inspector.inspect('sqlite:analyses',['record-key'],reading=True)
        self.assertEqual(result['record']['data'][0]['evidence'][0]['quote'],'Please keep it short.')
        self.assertEqual(result['record']['data'][0]['apiKey'],'[redacted]')
        self.assertFalse(result['truncated'])
        self.assertEqual(self.inspector.inspect('sqlite:analyses',['record-key','data',0,'text'])['text'],'Keep answers short.')
        self.assertEqual(before,path.read_bytes())
        with self.assertRaises(ValueError):self.inspector.inspect('sqlite:analyses',reading=True)
        with self.assertRaises(ValueError):self.inspector.inspect('sqlite:analyses',['record-key'],reading='true')

    def test_reading_preview_is_bounded_and_raw_text_remains_complete(self):
        text='x'*50000
        write_json(self.root/'material-quality.json',{'record':{'text':text,'items':[{'text':'y'*12000} for _ in range(100)]}})
        result=self.inspector.inspect('shared:material-quality.json',['record'],reading=True)
        self.assertTrue(result['truncated'])
        self.assertLess(len(json.dumps(result)),65000)
        self.assertEqual(result['record']['text'],'x'*12000)
        chunks=[self.inspector.inspect('shared:material-quality.json',['record','text'],offset=n)['text'] for n in range(0,50000,12000)]
        self.assertEqual(''.join(chunks),text)

    def test_reading_mode_uses_existing_allowlist_and_redaction(self):
        write_json(self.root/'material-quality.json',{'entry':{'title':'A topic','password':'hidden','summary':'Useful content'}})
        with patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('model')),patch('tide.sessions.session_store.SessionStore.scan',side_effect=AssertionError('scan')):
            self.assertEqual(self.inspector.inspect('shared:material-quality.json',['entry'],reading=True)['record']['password'],'[redacted]')
        with self.assertRaises(ValueError):self.inspector.inspect('settings.json',['entry'],reading=True)

    def test_bootstrap_stage_and_stat_cache_invalidation(self):
        write_json(self.root/'user-understanding.json',{'scope-a':{'items':[{'id':'i1','subject':'Compilers','updated':'2026-11-24T00:00:00Z'}]}})
        first=self.inspector.overview(bootstrap_stage='understanding')
        self.assertEqual(first['initialDataset'],'shared:user-understanding.json')
        self.assertEqual(first['initialPage']['total'],1)
        write_json(self.root/'user-understanding.json',{'scope-a':{'items':[
            {'id':'i1','subject':'Compilers','updated':'2026-11-24T00:00:00Z'},
            {'id':'i2','subject':'Distributed systems','updated':'2026-11-24T01:00:00Z'},
        ]}})
        second=self.inspector.overview(bootstrap_stage='understanding')
        self.assertEqual(second['initialPage']['total'],2)

    def test_user_synthesis_flattens_readable_cards_and_registers_skills_and_selections(self):
        write_json(self.root/'user-synthesis.json',{
            'scope-hash-0001':{
                'version':1,'updatedAt':1700000000,
                'workflows':[{'id':'wf-1','name':'Weekly release check','description':'Run release validation before publishing.','cadence':'event_driven','distinctSessions':4,'distinctDays':3,'publicTerms':['release validation']}],
                'themes':[{'id':'th-1','name':'Agent evaluation','description':'Evaluating autonomous coding agents.','activity':'high','distinctSessions':7,'distinctDays':5,'publicTerms':['agent evaluation']}],
                'activeProjects':[{'id':'pr-1','project':'Tide','summary':'Local recommendation feed.','currentStage':'active','distinctSessions':6,'lastSeen':'2026-11-30'}],
            }
        })
        write_json(self.root/'skills-sh-discoveries.json',{'items':[{'id':'sk-1','title':'Skill A','url':'https://skills.sh/a/b','text':'Helpful skill'}]})
        from tide.core.ledger import LedgerStore
        LedgerStore(self.state, self.root).save({'cards':[],'selectionEvents':[{'id':'c1','at':1700000001,'channel':'skill','value':'selected'}]})
        overview=self.inspector.overview(bootstrap_stage='understanding')
        by_id={d['id']:d for d in overview['datasets']}
        self.assertIn('shared:skills-sh-discoveries.json',by_id)
        self.assertEqual(by_id['shared:skills-sh-discoveries.json']['count'],1)
        self.assertIn('ledger:selectionEvents',by_id)
        self.assertEqual(by_id['ledger:selectionEvents']['count'],1)
        synth=by_id['shared:user-synthesis.json']
        self.assertEqual(synth['count'],3)
        self.assertEqual(synth['entryPath'],['items'])
        page=self.inspector.inspect('shared:user-synthesis.json',synth['entryPath'])
        self.assertEqual([r['view']['kind'] for r in page['rows']],['insight','insight','insight'])
        self.assertEqual(page['rows'][0]['view']['title'],'Agent evaluation')
        self.assertEqual(page['rows'][0]['view']['stats']['distinctSessions'],7)

if __name__=='__main__':unittest.main()
