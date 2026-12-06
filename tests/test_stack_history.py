import shutil
import subprocess
import unittest
from pathlib import Path

@unittest.skipUnless(shutil.which('node'),'Node is required for the frontend regression check')
class StackHistoryTests(unittest.TestCase):
    def test_retry_without_session_storage_keeps_uncertain_receipt_until_resolved(self):
        source = (Path(__file__).resolve().parents[1]/'src/tide/web/static/inspirations.js').read_text()
        state = source[source.index('let deliveryBusy='):source.index('let inspirationRevision=')]
        delivery = source[source.index('async function generateInspirations('):source.index('// New cards collect')]
        script = """
const assert=require('node:assert/strict');
const window={tideSetup:{ready:true}}, ids=[];
const crypto={randomUUID:()=>String(ids.length)};
const sessionStorage=new Proxy({}, {get(){throw Error('storage unavailable')}});
const renderInspirationChrome=()=>{},toast=()=>{},loadInspirations=async()=>{};
async function sessionRequest(url,options){
 ids.push(JSON.parse(options.body).requestId);
 if(ids.length===1)throw Error('connection lost after delivery');
 if(ids.length===2)throw Object.assign(Error('settings changed'),{code:'receipt_conflict'});
 return {requestId:ids.at(-1),cards:[{}]};
}
""" + state + delivery + """
(async()=>{
 for(let i=0;i<4;i++)await generateInspirations();
 assert.deepEqual(ids,['0','0','2','3']);
 assert.equal(deliveryBusy,false);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        subprocess.run(['node','-e',script],check=True,capture_output=True,text=True)

    def test_old_browser_memory_is_not_new_inventory(self):
        source=(Path(__file__).resolve().parents[1]/'src/tide/web/static/inspirations.js').read_text()
        function=source[source.index('function collectStackArrivals('):source.index('function saveStackMemory(')]
        script='''const assert=require('node:assert/strict');
let memory,knownInspirationIds=null,currentInspirationIds=[];
const stackIds=new Set(),landingIds=new Set(),STACK_KEY='test';
const readStorage=()=>memory,discoverFeedIds=()=>new Set(currentInspirationIds);
'''+function+'''
const history=Array.from({length:60},(_,i)=>({id:String(i)}));
memory={known:[],ids:history.map(t=>t.id)};
collectStackArrivals({topics:history,generatedAt:''});
assert.equal(stackIds.size,0);
collectStackArrivals({topics:[...history,{id:'fresh'}],generatedAt:'new'});
assert.deepEqual([...stackIds],['fresh']);
knownInspirationIds=null;stackIds.clear();landingIds.clear();
memory={version:2,generatedAt:'old',ids:['0']};
collectStackArrivals({topics:history,generatedAt:'new'});
assert.equal(stackIds.size,0);
knownInspirationIds=null;
memory={version:2,generatedAt:'new',ids:['0']};
collectStackArrivals({topics:history,generatedAt:'new'});
assert.deepEqual([...stackIds],['0']);
'''
        subprocess.run(['node','-e',script],check=True,capture_output=True,text=True)

    def test_skill_first_web_surface_drops_archive_nav_and_raw_prompt_composer(self):
        static_dir = Path(__file__).resolve().parents[1] / 'src/tide/web/static'
        index_html = (static_dir / 'index.html').read_text()
        ui_js = (static_dir / 'ui.js').read_text()
        app_js = (static_dir / 'app.js').read_text()
        feed_data_js = (static_dir / 'feed-data.js').read_text()
        inspirations_js = (static_dir / 'inspirations.js').read_text()
        self.assertNotIn('data-view="archive"', index_html)
        self.assertNotIn('id="archive-count"', index_html)
        self.assertNotIn('data-view="news"', index_html)
        self.assertNotIn('data-view="conversations"', index_html)
        self.assertNotIn('id="topic-dialog"', index_html)
        self.assertNotIn('?demo=1', index_html)
        self.assertIn('id="interest-mixer"', index_html)
        self.assertNotIn('AGGREGATION_ITEMS', feed_data_js)
        self.assertNotIn('DEFAULT_SUBSCRIPTIONS', feed_data_js)
        self.assertNotIn('demoMode', app_js)
        self.assertNotIn('sendMessage', ui_js)
        self.assertNotIn('render();syncSessions();loadInspirations();', ui_js)
        self.assertIn('render();loadInspirations();', ui_js)
        self.assertNotIn('id="handoff-prompt"', inspirations_js)
        self.assertNotIn('id="handoff-reading-level"', inspirations_js)
        self.assertNotIn('/api/inspirations/handoff', inspirations_js)
        self.assertIn('/tide', inspirations_js)
        for js_name in ('feed-data.js', 'app.js', 'sessions.js', 'inspirations.js', 'ui.js', 'setup.js', 'dashboard.js'):
            subprocess.run(['node', '--check', str(static_dir / js_name)], check=True, capture_output=True, text=True)

    def test_interest_mixer_projects_understanding_and_updates_preferences_without_model_calls(self):
        import json
        import tempfile
        from unittest.mock import patch
        from tide.core.providers import ModelClient
        from tide.core.settings import write_json
        from tide.sessions.user_understanding import interest_mixer
        from tide.web.actions import WebActions
        from tide.web.web_runtime import WebRuntime

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_json(root / 'user-understanding.json', {
                'scope-a': {
                    'privateTerms': ['secret-internal-codename'],
                    'items': [
                        {'kind': 'interest', 'subject': 'Rust async runtime', 'supportCount': 3, 'current': True, 'updated': '2026-11-20T00:00:00Z'},
                        {'kind': 'topic', 'subject': 'SQLite WAL tuning', 'supportCount': 2, 'current': True, 'updated': '2026-11-19T00:00:00Z'},
                        {'kind': 'interest', 'subject': 'secret-internal-codename', 'supportCount': 5, 'current': True, 'updated': '2026-11-21T00:00:00Z'},
                    ],
                },
            })
            with patch.object(ModelClient, '__call__', side_effect=AssertionError('Zero model calls expected')):
                runtime = WebRuntime(root)
                actions = WebActions(runtime)
                initial = interest_mixer(root)
                subjects = [item['text'] for item in initial['items']]
                self.assertEqual(subjects, ['Rust async runtime', 'SQLite WAL tuning'])
                self.assertNotIn('secret-internal-codename', json.dumps(initial))

                preferred = actions.set_preference({'text': 'Rust async runtime', 'effect': 'prefer'})
                self.assertEqual(preferred['settings']['recommendationPreferences']['prefer'], ['Rust async runtime'])
                rust_row = next(x for x in preferred['interestMixer']['items'] if x['text'] == 'Rust async runtime')
                self.assertEqual(rust_row['state'], 'prefer')

                muted = actions.set_preference({'text': 'Rust async runtime', 'effect': 'exclude'})
                self.assertEqual(muted['settings']['recommendationPreferences']['prefer'], [])
                self.assertEqual(muted['settings']['recommendationPreferences']['exclude'], ['Rust async runtime'])

                cleared = actions.set_preference({'text': 'Rust async runtime', 'effect': 'neutral'})
                self.assertEqual(cleared['settings']['recommendationPreferences']['exclude'], [])
                rust_row = next(x for x in cleared['interestMixer']['items'] if x['text'] == 'Rust async runtime')
                self.assertEqual(rust_row['state'], 'neutral')

    def test_content_form_label_matches_backend_taxonomy_and_copy_button_renders(self):
        source = (Path(__file__).resolve().parents[1] / 'src/tide/web/static/inspirations.js').read_text()
        header = source[source.index('const directions='):source.index('const PAPER_HOSTS=')]
        taxonomy = source[source.index('const PAPER_HOSTS='):source.index('// Line glyphs')]
        install_fn = source[source.index('function skillInstallHTML('):source.index('function detailSaveButtonHTML(')]
        script = """
const assert=require('node:assert/strict');
const window={tideI18n:{language:'zh-CN'}};
const E=s=>String(s??''),safeURL=u=>/^https?:\\/\\//.test(u)?u:'';
""" + header + taxonomy + install_fn + """
assert.equal(directions.includes('自由探索'),false);
assert.equal(inspirationLabel('自由探索'),'延伸阅读');
assert.equal(contentFormLabel({direction:'自由探索',externalReferences:[]}),'延伸阅读');
assert.equal(contentFormLabel({direction:'继续深挖',externalReferences:[{url:'https://example.org/spec.pdf'}]}),'论文研究');
assert.equal(contentFormLabel({direction:'连接新发现',externalReferences:[{url:'https://new.reddit.com/r/rust/comments/abc/post'}]}),'社区讨论');
assert.equal(contentFormLabel({direction:'连接新发现',externalReferences:[{url:'https://simonwillison.net/2026/Nov/1/',feedId:'simon',evidenceType:'feed-body'}]}),'精选订阅');
assert.equal(contentFormLabel({cardKind:'artifact',title:'Mini game'}),'');
window.tideI18n.language='en';
assert.equal(inspirationLabel('自由探索'),'Reading');
assert.equal(contentFormLabel({direction:'自由探索',externalReferences:[]}),'Reading');
const html=skillInstallHTML({skillMeta:{installCommand:'npx skills add acme/tools --skill lint',repositoryUrl:'https://github.com/acme/tools',installs:1200}});
assert.match(html,/data-copy-skill-cmd="npx skills add acme\\/tools --skill lint"/);
"""
        subprocess.run(['node', '-e', script], check=True, capture_output=True, text=True)


