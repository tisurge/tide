import copy
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from tide.sessions.session_selection import eligible_sessions, select_sessions
from tide.sessions.remote_reader import SNAPSHOT_FORMAT, collect_sessions, compact_item
from tide.sessions.remote_sessions import (RemoteSessionStore, discover_hosts, ssh_aliases, qualify,
                             ssh_arguments, fetch_remote, reader_program, MAX_CACHE_AGE, REFRESH_SECONDS)
from tide.web.server import SessionStore, parse_session
from tide.core.settings import DEFAULTS, validate_settings, write_json
from tide.sessions.snapshots import user_chars
from test_sessions import CODEX, stream, message

HOST = {'hostId':'ssh:devbox', 'alias':'devbox', 'name':'Development', 'discoveredBy':'ssh'}
# Codex-only fakes; Cursor remote syncing has its own tests in test_cursor_sessions.
CFG = {**DEFAULTS, 'remoteSessions': True, 'remoteHosts': ['devbox'], 'sources': ['Codex', 'Claude Code']}


def response(item=None):
    item = item or compact_item(parse_session(stream(CODEX), updated='2026-09-26T12:00:00+00:00'))
    return {'version':1, 'manifest':[{'name':'one.jsonl','signature':[1,2]}],
            'changed':[{'name':'one.jsonl','signature':[1,2],'item':item}], 'found':1,'errors':0,'titles':{}}


def finish(store):
    deadline=time.monotonic()+3
    while time.monotonic()<deadline:
        with store.lock:
            if not store.running:return
        time.sleep(.005)
    raise AssertionError('background sync did not finish')


class RemoteTests(unittest.TestCase):
    def test_portable_ssh_discovery_without_desktop_and_includes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'parts').mkdir()
            (p/'config').write_text('Include parts/*\nHost devbox other *.internal !skip\nHost=third\n')
            (p/'parts/a').write_text('Host = nested\nInclude parts/a\n')
            hosts=discover_hosts(p/'missing-codex-state',p/'config')
            self.assertEqual({h['alias'] for h in hosts},{'devbox','other','third','nested'})
            self.assertTrue(all(h['discoveredBy']=='ssh' for h in hosts))
            self.assertTrue(all(h['hostId']=='ssh:'+h['alias'] for h in hosts))

    def test_optional_desktop_metadata_does_not_control_host_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'config').write_text('Host devbox\n')
            state=p/'state.json'
            write_json(state,{'codex-managed-remote-connections':[
                {'hostId':'remote-ssh-discovered:any-format','alias':'devbox','displayName':'My machine'},
                {'hostId':'remote-ssh-discovered:bad','alias':'-oProxyCommand=bad'}]})
            self.assertEqual(discover_hosts(state,p/'config'),[
                {'hostId':'ssh:devbox','alias':'devbox','name':'My machine','discoveredBy':'codex'}])
            state.write_text('broken JSON')
            self.assertEqual(discover_hosts(state,p/'config')[0]['alias'],'devbox')

    def test_only_selected_hosts_connect_and_default_is_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            fetch=Mock(return_value=response())
            store=RemoteSessionStore(tmp,fetch,lambda:[HOST])
            self.assertEqual(store.snapshot(DEFAULTS)['items'],[])
            self.assertEqual(store.snapshot({**CFG,'remoteHosts':[]})['items'],[])
            self.assertEqual(store.snapshot({**CFG,'sources':['Claude Code']})['items'],[])
            fetch.assert_not_called()
            store.snapshot(CFG);finish(store)
            fetch.assert_called_once()
            self.assertEqual(len(store.snapshot(CFG)['items']),1)
            self.assertEqual(store.snapshot({**CFG,'remoteSessions':False})['items'],[])
            self.assertEqual(store.snapshot({**CFG,'remoteHosts':[]})['items'],[])

    def test_first_sync_and_failure_never_wait_on_ssh(self):
        started,release=Event(),Event()
        def slow(*args):
            started.set();release.wait(3)
            raise TimeoutError('private error containing user data')
        with tempfile.TemporaryDirectory() as tmp:
            store=RemoteSessionStore(tmp,slow,lambda:[HOST])
            try:
                t=time.monotonic();first=store.snapshot(CFG)
                self.assertLess(time.monotonic()-t,.25)
                self.assertEqual(first['items'],[])
                self.assertTrue(started.wait(1))
                self.assertEqual(first['providers'][0]['status'],'syncing')
            finally:release.set();finish(store)
            failed=store.snapshot(CFG)
            self.assertEqual(failed['providers'][0]['status'],'error')
            self.assertNotIn('private error',str(failed))

    def test_failure_retains_cache_then_expires_and_backoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            clock=Mock(return_value=time.time());fetch=Mock(return_value=response())
            store=RemoteSessionStore(tmp,fetch,lambda:[HOST],clock)
            store.snapshot(CFG);finish(store)
            first=store.snapshot(CFG)['items'][0]
            clock.return_value+=301;fetch.side_effect=TimeoutError()
            store.snapshot(CFG);finish(store)
            result=store.snapshot(CFG)
            self.assertEqual(result['items'][0],first)
            self.assertTrue(result['providers'][0]['stale'])
            store.snapshot(CFG);self.assertEqual(fetch.call_count,2)
            clock.return_value+=MAX_CACHE_AGE+1
            self.assertEqual(store.snapshot(CFG)['items'],[]);finish(store)

    def test_incremental_known_signatures_deletion_and_private_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            clock=Mock(return_value=time.time());fetch=Mock(return_value=response())
            store=RemoteSessionStore(tmp,fetch,lambda:[HOST],clock)
            store.snapshot(CFG);finish(store)
            path=store.cache_path(HOST['hostId'])
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            clock.return_value+=301
            fetch.return_value={'version':1,'manifest':[],'changed':[],'found':0,'errors':0}
            store.snapshot(CFG);finish(store)
            self.assertEqual(fetch.call_args.args[1],{'one.jsonl':[1,2]})
            self.assertEqual(store.snapshot(CFG)['items'],[])

    def test_old_parsed_cache_is_reparsed_even_when_files_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            fetch = Mock(return_value=response())
            store = RemoteSessionStore(tmp, fetch, lambda: [HOST])
            store.snapshot(CFG); finish(store)
            path = store.cache_path(HOST['hostId'])
            old = json.loads(path.read_text())
            old['version'] = 1
            path.write_text(json.dumps(old))
            fresh_fetch = Mock(return_value=response())
            fresh = RemoteSessionStore(tmp, fresh_fetch, lambda: [HOST])
            fresh.snapshot(CFG); finish(fresh)
            self.assertEqual(fresh_fetch.call_args.args[1], {})
            self.assertTrue(fresh.snapshot(CFG)['items'])

    def test_truncated_transfer_format_keeps_serving_until_reread(self):
        with tempfile.TemporaryDirectory() as tmp:
            clock = Mock(return_value=time.time())
            stale = {**parse_session(stream(CODEX), updated='2026-09-26T12:00:00+00:00'), 'title': 'first plus last 23'}
            store = RemoteSessionStore(tmp, Mock(), lambda: [HOST], clock)
            write_json(store.cache_path(HOST['hostId']), {'version': 2, 'syncedAt': clock(), 'found': 1, 'scanned': 1,
                       'entries': {'one.jsonl': {'signature': [1, 2], 'item': stale}, 'empty.jsonl': {'signature': [3, 4], 'item': None}}})
            store.fetcher = fetch = Mock(return_value={**response(), 'manifest': [{'name': 'one.jsonl', 'signature': [1, 2]},
                                                                                  {'name': 'empty.jsonl', 'signature': [3, 4]}],
                                                       'changed':[*response()['changed'], {'name':'empty.jsonl','signature':[3,4],'item':None}]})
            self.assertEqual([i['title'] for i in store.snapshot(CFG)['items']], ['first plus last 23'])
            finish(store)
            self.assertEqual(fetch.call_args.args[1], {})
            [item] = store.snapshot(CFG)['items']
            self.assertEqual((item['format'], item['userChars']), (SNAPSHOT_FORMAT, 14))
            self.assertEqual(json.loads(store.cache_path(HOST['hostId']).read_text())['version'], 3)
            self.assertEqual(store.next_try[HOST['hostId']], clock()+REFRESH_SECONDS)

    def test_long_remote_session_sends_whole_session_selection(self):
        topics = ['路由延迟', '缓存命中', '评测口径', '采样策略', '训练数据', '奖励模型', '上下文压缩', '工具调用', '成本核算', '灰度发布']
        rows = [{"type": "session_meta", "payload": {"id": "long-remote", "cwd": "/work/router"}}]
        for i in range(75):
            text = f'第{i}轮：{topics[i % 10]}在第{i}个实验里为什么和预期不同？请结合指标 {i} 解释原因。' if i % 3 else '好的'
            if i == 25:
                text = '第25轮：我真正想弄清楚的是，离线评测涨了而线上满意度没有动，是评测集和真实分布错位，还是奖励模型学到了表面特征？为什么？'
            rows.append({**message('user', text),
                         'timestamp': f'2026-09-25T08:{i % 60:02d}:00Z'})
            rows.append(message('assistant', f'第{i}轮分析：' + '这里给出一段较长的解释。' * 40))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp); (p/'sessions').mkdir(); (p/'sessions/long.jsonl').write_bytes(stream(rows).read())
            run = subprocess.run([sys.executable, '-c', reader_program()], input='{"limit":1}', text=True, capture_output=True,
                                 env={**os.environ, 'CODEX_HOME': tmp}, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)
        item = json.loads(run.stdout.split('TIDE_REMOTE_V1 ')[1])['changed'][0]['item']
        full = parse_session(stream(rows), updated='2026-09-26T12:00:00+00:00')
        self.assertEqual((item['messageCount'], item['userTurnCount']), (full['messageCount'], full['userTurnCount']))
        self.assertEqual(item['userChars'], user_chars(full['messages']))
        self.assertTrue(item['limited'])
        users = [m['text'] for m in item['messages'] if m['role'] == 'user']
        # Substantive questions from the whole session, not the opening plus the last 23 messages.
        self.assertEqual(users[0], '好的')
        self.assertTrue(any(u.startswith('第25轮') for u in users))
        self.assertNotIn('好的', users[1:])
        self.assertGreater(len(users), 8)
        self.assertLess(sum(len(m['text']) for m in item['messages']), 9000)
        self.assertTrue(all(m['timestamp'] for m in item['messages']))
        self.assertLess(len(ssh_arguments('devbox')[-1].encode()), 96*1024)

    def test_machine_namespace_and_scoped_project_exclusions(self):
        item=parse_session(stream(CODEX),updated='2026-09-26T12:00:00+00:00')
        a=qualify(item,HOST);b=qualify(item,{**HOST,'hostId':'ssh:other','name':'Other'})
        self.assertEqual(len({item['id'],a['id'],b['id']}),3)
        self.assertNotEqual(a['projectKey'],b['projectKey'])
        now=__import__('datetime').datetime.fromisoformat(item['updated']).timestamp()
        selected=eligible_sessions([item,a,b],{**CFG,'excludedProjects':[a['projectKey']]},now=now)
        self.assertEqual({x['id'] for x in selected},{item['id'],b['id']})

    def test_remote_adapter_failure_preserves_local_scan_and_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'local.jsonl').write_bytes(stream(CODEX).read())
            remote=Mock();remote.snapshot.side_effect=RuntimeError('unavailable')
            store=SessionStore({'Codex':p},remote=remote,settings=Mock(get=lambda:CFG))
            result=store.scan(24)
            self.assertEqual(len(result['sessions']),1)
            self.assertEqual(len(select_sessions(list(store.details.values()),CFG,
                now=datetime.fromisoformat('2026-09-26T12:00:00+00:00').timestamp())),1)
            self.assertEqual(result['providers'][-1]['status'],'error')

    def test_remote_reader_respects_home_filters_and_no_mutation(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'CODEX_HOME':tmp}):
            p=Path(tmp);root=p/'sessions';root.mkdir()
            f=root/'one.jsonl';raw=stream(CODEX).read()+b'\n{"type":'
            f.write_bytes(raw);before=f.stat()
            (root/'outside.jsonl').symlink_to(p/'outside.jsonl');(p/'outside.jsonl').write_bytes(stream(CODEX).read())
            (root/'subagents').mkdir();(root/'subagents/one.jsonl').write_bytes(raw)
            r=collect_sessions({'known':{},'limit':120})
            self.assertEqual(r['found'],1)
            self.assertEqual(len(r['changed']),1)
            self.assertNotIn('SECRET_',json.dumps(r))
            self.assertEqual(f.read_bytes(),raw);self.assertEqual(f.stat().st_mtime_ns,before.st_mtime_ns)
            known={x['name']:x['signature'] for x in r['manifest']}
            self.assertEqual(collect_sessions({'known':known})['changed'],[])
            f.write_bytes(stream(CODEX+[message('user','new message')]).read())
            self.assertEqual(len(collect_sessions({'known':known})['changed']),1)

    def test_transmitted_program_reuses_parser_without_installation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'sessions').mkdir();(p/'sessions/one.jsonl').write_bytes(stream(CODEX).read())
            r=subprocess.run([sys.executable,'-c',reader_program()],input='{"limit":1}',text=True,capture_output=True,
                             env={**os.environ,'CODEX_HOME':tmp},timeout=5)
            self.assertEqual(r.returncode,0,r.stderr)
            data=json.loads(r.stdout.split('TIDE_REMOTE_V1 ')[1])
            self.assertEqual(data['changed'][0]['item']['messageCount'],2)
            self.assertNotIn('SECRET_',r.stdout)

    def test_ssh_arguments_no_personal_host_paths_and_no_auth_override(self):
        args=ssh_arguments('generic-host')
        self.assertIn('BatchMode=yes',args);self.assertIn('ConnectTimeout=10',args)
        self.assertNotIn('StrictHostKeyChecking=no',args)
        self.assertNotIn('UserKnownHostsFile=/dev/null',args)
        for text in (str(Path.home()), 'personal-server-placeholder'):
            self.assertNotIn(text,' '.join(args))
        for alias in ('-oProxyCommand=bad','host;echo bad','*','user@host','a\nb'):
            with self.assertRaises(ValueError):ssh_arguments(alias)

    def test_unicode_line_separators_inside_messages_survive_transfer(self):
        result = {**response(), 'changed': []}
        result['titles'] = {'x': '第一行\u2028第二行\x85第三行'}
        output = ('login banner\nTIDE_REMOTE_V1 '+json.dumps(result, ensure_ascii=False)+'\n').encode()
        def run(args, stdin, stdout, stderr, start_new_session):
            stdout.write(output)
            return Mock(returncode=0, communicate=Mock(return_value=(None, None)), poll=Mock(return_value=0))
        with patch('tide.sessions.remote_sessions.subprocess.Popen', side_effect=run):
            self.assertEqual(fetch_remote(HOST, {}, 12)['titles'], result['titles'])

    def test_timeout_terminates_ssh_process_group(self):
        process=Mock(pid=123,communicate=Mock(side_effect=subprocess.TimeoutExpired('ssh',25)),poll=Mock(return_value=None))
        with patch('tide.sessions.remote_sessions.subprocess.Popen',return_value=process),patch('tide.sessions.remote_sessions.os.killpg', create=True) as kill:
            with self.assertRaises(subprocess.TimeoutExpired):fetch_remote(HOST,{},12)
            if os.name!='nt':kill.assert_called_once()
            process.wait.assert_called_once()

    def test_settings_validate_selected_aliases(self):
        self.assertEqual(validate_settings(CFG)['remoteHosts'],['devbox'])
        for aliases in ('devbox',['bad;command'],list('abcdefghi')):
            with self.assertRaises(ValueError):validate_settings({**CFG,'remoteHosts':aliases})


if __name__=='__main__':unittest.main()
