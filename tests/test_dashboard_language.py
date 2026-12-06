"""Regression coverage for asynchronous interface language initialization."""
import shutil
import subprocess
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / 'src/tide/web/static'


@unittest.skipUnless(shutil.which('node'), 'Node is required for frontend checks')
class DashboardLanguageTests(unittest.TestCase):
    def run_js(self, script):
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_refresh_notifies_after_resolving_language_and_only_on_change(self):
        self.run_js("""
const assert=require('node:assert/strict');
const events=[];
const window={addEventListener(){},dispatchEvent(event){events.push([event.type,window.tideI18n.language]);}};
const navigator={language:'zh-CN'},Node={TEXT_NODE:3,ELEMENT_NODE:1},NodeFilter={SHOW_TEXT:4};
class CustomEvent{constructor(type){this.type=type;}}
const document={readyState:'loading',addEventListener(){},querySelector(){return null;},
 documentElement:{isConnected:true,querySelectorAll(){return [];},nodeType:1,hasAttribute(){return false;},closest(){return null;}},
 createTreeWalker(){return {nextNode(){return null;}};}};
""" + (STATIC / 'i18n.js').read_text() + """
(async()=>{
 let language={language:'en',preference:'en'};
 window.tideFetchConfig=async()=>({language});
 await window.tideI18n.refresh();
 assert.equal(document.documentElement.lang,'en');
 assert.deepEqual(events,[['tide-language-change','en']]);
 await window.tideI18n.refresh();
 assert.equal(events.length,1);
 language={language:'zh-CN',preference:'zh-CN'};
 await window.tideI18n.refresh();
 assert.deepEqual(events.at(-1),['tide-language-change','zh-CN']);
 language={language:'zh-CN',preference:'auto'};
 await window.tideI18n.refresh();
 assert.equal(events.length,3);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")

    def test_delayed_config_and_switches_update_navigation_without_losing_selection(self):
        source = (STATIC / 'dashboard.js').read_text()
        load = source[source.index('async function load(event)'):source.index("let historyTab=")]
        language = source[source.index('function setDashboardLanguage('):source.index('function node(')]
        organize = source[source.index('// Organize the existing form'):]
        self.run_js("""
const assert=require('node:assert/strict');
function node(tag,text='',cls=''){return {tagName:tag.toUpperCase(),textContent:text,children:[],dataset:{},hidden:false,
 attrs:{},classList:{add(){},toggle(){}},setAttribute(k,v){this.attrs[k]=v;},
 append(...items){this.children.push(...items);},prepend(...items){this.children.unshift(...items);},
 replaceChildren(...items){this.children=items;},addEventListener(){},querySelector(){return node('button');}};}
const base=Array.from({length:3},()=>node('section')),extra=Array.from({length:5},()=>node('section'));
const actions=node('div'),pane=node('div'),advanced=node('details'),sources=node('section');
advanced.children=extra;pane.querySelector=()=>sources;
const form=node('form');form.children=base;form.querySelector=()=>actions;form.querySelectorAll=()=>[];
form.elements=new Proxy({namedItem(){return null;}},{get(target,key){return target[key]||{};}});
const document={querySelector(id){return {'#settings-pane':pane,'#advanced-settings':advanced,'#history-pane':{hidden:true}}[id];}};
const window={},message={};let config,dashboardLanguage='zh-CN',dashboardMixer={};
let resolveConfig;window.tideFetchConfig=()=>new Promise(resolve=>{resolveConfig=resolve;});
const syncPreferenceFields=()=>{},renderDashboardMixer=()=>{},loadAdvancedSettings=()=>{},refreshJobs=async()=>{},ensureSourcesLoaded=async()=>{};
function report(error){throw error;}
""" + language + load + organize + """
(async()=>{
 const nav=pane.children[0];
 const labels=()=>nav.children.map(b=>b.textContent);
 assert.equal(labels()[0],'推荐与偏好');
 nav.children[2].onclick();
 const pending=load();
 resolveConfig({settings:{defaults:{},excludedProjects:[]},language:{language:'en'}});
 await pending;
 assert.deepEqual(labels(),['Recommendations','Sessions & sources','Model & budgets','Cache & diagnostics']);
 assert.equal(nav.attrs['aria-label'],'Settings categories');
 assert.equal(nav.children[2].attrs['aria-pressed'],'true');
 assert.equal(extra[1].hidden,false);
 assert.equal(base[0].hidden,true);
 setDashboardLanguage('zh-CN');
 assert.deepEqual(labels(),['推荐与偏好','会话与公开来源','模型与预算','缓存与诊断']);
 assert.equal(nav.attrs['aria-label'],'设置分类');
 setDashboardLanguage('en');
 assert.equal(labels()[3],'Cache & diagnostics');
 assert.equal(nav.children[2].attrs['aria-pressed'],'true');
})().catch(error=>{console.error(error);process.exitCode=1;});
""")
