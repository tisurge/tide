import io
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from tide.sessions.session_selection import eligible_sessions, select_sessions
from tide.recommendation.rules.candidate_rules import rank_candidates
from tide.sessions.session_evidence import source_snapshot
from tide.sessions.remote_reader import collect_sessions, cursor_files, cursor_session
from tide.sessions.remote_sessions import RemoteSessionStore, qualify, reader_program
from tide.web.server import SessionStore, parse_session
from tide.sessions.session_parser import cursor_workspace, MAX_LINE
from tide.core.settings import DEFAULTS, validate_settings
from test_sessions import CODEX, stream

UUID = '0c1d2e3f-4a5b-4c6d-8e7f-001122334455'
HOST = {'hostId': 'ssh:devbox', 'alias': 'devbox', 'name': 'Development', 'discoveredBy': 'ssh'}
CFG = {**DEFAULTS, 'sources': ['Codex', 'Cursor'], 'remoteSessions': True, 'remoteHosts': ['devbox']}


def user(text, when='Monday, Sep 28, 2026, 5:51 PM (UTC+8)'):
    return {'role': 'user', 'message': {'content': [
        {'type': 'text', 'text': f'<timestamp>{when}</timestamp>\n<user_query>\n{text}\n</user_query>'}]}}


def assistant(*texts, tool=False):
    parts = [{'type': 'text', 'text': t} for t in texts]
    if tool:
        parts.append({'type': 'tool_use', 'name': 'Shell', 'input': {'command': 'echo SECRET_TOOL'}})
    return {'role': 'assistant', 'message': {'content': parts}}


# The documented agent-transcripts shape: one JSON object per line, no ids, cwd or times.
CURSOR = [user('怎样把 Cursor 会话也接进推荐？'),
          assistant('I will look at the parser first. SECRET_PROGRESS', tool=True),
          assistant('先按 agent-transcripts 的格式读取用户与助手文字。'),
          {'type': 'turn_ended', 'status': 'success'},
          {'role': 'user', 'message': {'content': [{'type': 'text', 'text':
              '<available_subagent_types>\nSECRET_CATALOG\n</available_subagent_types>'}]}},
          {'role': 'user', 'message': {'content': [{'type': 'text', 'text':
              'Your previous response was interrupted. Continue from where you left off.'}]}},
          user('子 Agent 的记录要算吗？', 'Monday, Sep 28, 2026, 6:05 PM (UTC+8)'),
          assistant('不算，它们是父 Agent 写的提示。')]


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(stream(rows).read())
    return path


def slug(path):
    return re.sub(r'[^0-9A-Za-z]+', '-', str(path)).strip('-')


def projects(tmp, workspace):
    """A fake ~/.cursor/projects with a main transcript, a sub-agent, a flat file and a folderless window."""
    root = Path(tmp)/'projects'
    base = root/slug(workspace)/'agent-transcripts'
    write(base/UUID/(UUID+'.jsonl'), CURSOR)
    write(base/UUID/'subagents'/'aaaaaaaa-0000-4000-8000-000000000000.jsonl',
          [user('SECRET_SUBAGENT_PROMPT'), assistant('SECRET_SUBAGENT_REPLY')])
    write(base/'bbbbbbbb-0000-4000-8000-000000000000.jsonl', [user('扁平布局的旧会话'), assistant('也能读取。')])
    write(root/'1779690721245'/'agent-transcripts'/'cccccccc-0000-4000-8000-000000000000'/'cccccccc-0000-4000-8000-000000000000.jsonl',
          [user('不在任何文件夹里的对话'), assistant('项目标记为无工作区。')])
    (root/slug(workspace)/'terminals').mkdir()
    (root/slug(workspace)/'terminals'/'1.txt').write_text('SECRET_TERMINAL')
    return root


class CursorParserTests(unittest.TestCase):
    def test_user_queries_and_final_replies_only(self):
        item = parse_session(stream(CURSOR), 'Cursor', f'slug/agent-transcripts/{UUID}/{UUID}.jsonl', cwd='/work/tide')
        self.assertEqual(item['source'], 'Cursor')
        self.assertEqual(item['sessionId'], UUID)
        self.assertEqual([(m['role'], m['text']) for m in item['messages']], [
            ('user', '怎样把 Cursor 会话也接进推荐？'), ('assistant', '先按 agent-transcripts 的格式读取用户与助手文字。'),
            ('user', '子 Agent 的记录要算吗？'), ('assistant', '不算，它们是父 Agent 写的提示。')])
        self.assertEqual(item['messages'][0]['timestamp'], '2026-09-28T17:51:00+08:00')
        self.assertEqual(item['messages'][3]['timestamp'], '2026-09-28T18:05:00+08:00')
        self.assertEqual((item['messageCount'], item['userTurnCount']), (4, 2))
        self.assertEqual((item['project'], item['cwd'], item['title']), ('tide', '/work/tide', '怎样把 Cursor 会话也接进推荐？'))
        self.assertNotIn('SECRET_', json.dumps(item, ensure_ascii=False))

    def test_subagent_notices_are_not_user_turns_locally_or_remotely(self):
        notice = ('<subagent_notification>SECRET_RESULT</subagent_notification>\n'
                  'Perform any necessary follow-up actions in response to the subagent completion above.')
        rows = CURSOR[:3]+[user(notice), assistant('子任务完成，我接着改解析器。'), user('Briefly inform the user about the task result and perform any follow-up actions.')]+CURSOR[3:]
        path = f'slug/agent-transcripts/{UUID}/{UUID}.jsonl'
        local = parse_session(stream(rows), 'Cursor', path)
        remote = cursor_session(stream(rows), path, '2026-09-26T12:00:00+00:00', {})
        for item in (local, remote):
            self.assertEqual(item['userTurnCount'], 2)
            self.assertEqual([m['text'] for m in item['messages'] if m['role'] == 'user'],
                             ['怎样把 Cursor 会话也接进推荐？', '子 Agent 的记录要算吗？'])
            self.assertNotIn('SECRET_', json.dumps(item, ensure_ascii=False))
        self.assertEqual(local['noticeCount'], 2)
        # The reply written after the notice is still the agent's reply to the first question.
        self.assertEqual(local['messages'][1]['text'], '子任务完成，我接着改解析器。')

    def test_format_is_detected_on_import_and_ids_are_stable(self):
        detected = parse_session(stream(CURSOR), fallback_id='imported-hash')
        self.assertEqual(detected['source'], 'Cursor')
        self.assertEqual(detected['id'], parse_session(stream(CURSOR), fallback_id='imported-hash')['id'])
        # A Codex file is never mistaken for Cursor, and vice versa.
        self.assertEqual(parse_session(stream(CODEX))['source'], 'Codex')
        self.assertIsNone(parse_session(stream(CURSOR), 'Codex'))

    def test_huge_lines_and_malformed_rows_are_skipped(self):
        big = json.dumps(assistant('x'*(MAX_LINE+10))).encode()
        raw = stream(CURSOR[:3]).read()+b'\n'+big+b'\n{"role":\n'+json.dumps({'role': 'user', 'message': 'text'}).encode()
        item = parse_session(io.BytesIO(raw), 'Cursor', UUID)
        self.assertEqual(item['messageCount'], 2)
        self.assertEqual(item['skippedLines'], 2)

    def test_handoff_pasted_into_cursor_is_recognized(self):
        opening = '我想先了解这个话题：推理优化\n首轮请先给我一段有实质信息的科普\n[tide-topic:idea-'+'a'*24+']'
        item = parse_session(stream([user(opening), assistant('科普内容')]), 'Cursor', UUID)
        self.assertEqual((item['origin'], item['originTopicId']), ('recommendation', 'idea-'+'a'*24))
        self.assertLess(item['interestWeight'], 1)

    def test_workspace_from_slug_matches_real_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp).resolve()/'ai4se'/'agent_eval'/'my.proj'
            real.mkdir(parents=True)
            (Path(tmp).resolve()/'ai4se'/'agent').mkdir()
            self.assertEqual(cursor_workspace(slug(real)), (str(real), True))
            gone = Path(tmp).resolve()/'ai4se'/'deleted-project'
            self.assertEqual(cursor_workspace(slug(gone)), (str(gone), False))
        self.assertEqual(cursor_workspace('1779690721245'), ('', False))
        self.assertEqual(cursor_workspace('empty-window'), ('', False))


class CursorScanTests(unittest.TestCase):
    def test_local_scan_excludes_subagents_and_labels_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp).resolve()/'repo'
            workspace.mkdir()
            root = projects(tmp, workspace)
            result = SessionStore({'Cursor': root}).scan(120)
            sessions = {s['sessionId']: s for s in result['sessions']}
            self.assertEqual(set(sessions), {UUID, 'bbbbbbbb-0000-4000-8000-000000000000', 'cccccccc-0000-4000-8000-000000000000'})
            self.assertEqual(sessions[UUID]['cwd'], str(workspace))
            self.assertEqual(sessions[UUID]['project'], 'repo')
            folderless = sessions['cccccccc-0000-4000-8000-000000000000']
            self.assertEqual((folderless['project'], folderless['projectKey']), ('无工作区', 'cursor:1779690721245'))
            self.assertEqual(result['providers'][0]['found'], 3)
            self.assertNotIn('SECRET_', json.dumps(result, ensure_ascii=False))

    def test_rescans_dedupe_by_conversation_uuid(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp).resolve()/'repo'
            workspace.mkdir()
            store = SessionStore({'Cursor': projects(tmp, workspace)})
            first = {s['id'] for s in store.scan(120)['sessions']}
            self.assertEqual(first, {s['id'] for s in store.scan(120)['sessions']})
            local = next(s for s in store.details.values() if s['sessionId'] == UUID)
            remote = qualify(local, HOST)
            self.assertNotEqual(local['id'], remote['id'])
            self.assertEqual(remote['id'], qualify(local, HOST)['id'])

    def test_remote_reader_reads_cursor_projects_without_subagents(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            (home/'repo').mkdir()
            root = projects(tmp, home/'repo')
            (home/'.cursor').mkdir()
            root.rename(home/'.cursor'/'projects')
            with patch.dict(os.environ, {'HOME': str(home)}):
                result = collect_sessions({'source': 'Cursor', 'known': {}, 'limit': 120})
                self.assertEqual(result['found'], 3)
                items = [row['item'] for row in result['changed']]
                self.assertTrue(all(i['source'] == 'Cursor' for i in items))
                self.assertIn(str(home/'repo'), {i['cwd'] for i in items})
                self.assertNotIn('SECRET_', json.dumps(result, ensure_ascii=False))
                known = {row['name']: row['signature'] for row in result['manifest']}
                self.assertEqual(collect_sessions({'source': 'Cursor', 'known': known})['changed'], [])
            # The transmitted standalone program handles Cursor the same way.
            run = subprocess.run([sys.executable, '-c', reader_program()], input='{"limit":5,"source":"Cursor"}', text=True,
                                 capture_output=True, env={**os.environ, 'HOME': str(home)}, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            data = json.loads(run.stdout.split('TIDE_REMOTE_V1 ')[1])
            self.assertEqual(data['found'], 3)
            self.assertNotIn('SECRET_', run.stdout)

    def test_remote_machine_without_cursor_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'HOME': tmp}):
            result = collect_sessions({'source': 'Cursor'})
            self.assertEqual((result['version'], result['found'], result['missing']), (1, 0, True))


def finish(store):
    deadline = time.monotonic()+3
    while time.monotonic() < deadline:
        with store.lock:
            if not store.running:
                return
        time.sleep(.005)
    raise AssertionError('background sync did not finish')


class CursorRemoteStoreTests(unittest.TestCase):
    def fake(self):
        codex = parse_session(stream(CODEX), updated='2026-09-26T12:00:00+00:00')
        cursor = cursor_session(stream(CURSOR), f'1779690721245/agent-transcripts/{UUID}/{UUID}.jsonl',
                                '2026-09-26T12:00:00+00:00', {})
        def fetch(host, known, limit, source):
            item = cursor if source == 'Cursor' else codex
            return {'version': 1, 'manifest': [{'name': 'one.jsonl', 'signature': [1, 2]}],
                    'changed': [{'name': 'one.jsonl', 'signature': [1, 2], 'item': item}], 'found': 1, 'errors': 0}
        return Mock(side_effect=fetch)

    def test_both_sources_sync_separately_and_are_labelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            fetch = self.fake()
            store = RemoteSessionStore(tmp, fetch, lambda: [HOST])
            store.snapshot(CFG); finish(store)
            self.assertEqual(sorted(c.args[3] for c in fetch.call_args_list), ['Codex', 'Cursor'])
            self.assertNotEqual(store.cache_path(HOST['hostId']), store.cache_path(HOST['hostId'], 'Cursor'))
            result = store.snapshot(CFG)
            by_source = {i['source']: i for i in result['items']}
            self.assertEqual(set(by_source), {'Codex', 'Cursor'})
            cursor = by_source['Cursor']
            self.assertEqual((cursor['hostName'], cursor['remote'], cursor['project']), ('Development', True, 'Development · 无工作区'))
            self.assertEqual(cursor['projectKey'], 'ssh:devbox::cursor:1779690721245')
            self.assertEqual({(p['source'], p['status']) for p in result['providers']}, {('Codex', 'ready'), ('Cursor', 'ready'), ('TraeX', 'disabled'), ('Trae', 'disabled')})
            snapshot = source_snapshot(cursor)
            self.assertEqual((snapshot['source'], snapshot['hostName']), ('Cursor', 'Development'))

    def test_cursor_toggle_controls_remote_cursor_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            fetch = self.fake()
            store = RemoteSessionStore(tmp, fetch, lambda: [HOST])
            cfg = {**CFG, 'sources': ['Codex']}
            store.snapshot(cfg); finish(store)
            self.assertEqual([c.args[3] for c in fetch.call_args_list], ['Codex'])
            result = store.snapshot(cfg)
            self.assertEqual({i['source'] for i in result['items']}, {'Codex'})
            self.assertEqual({p['source']: p['status'] for p in result['providers']}['Cursor'], 'disabled')

    def test_mislabelled_remote_items_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            codex = parse_session(stream(CODEX), updated='2026-09-26T12:00:00+00:00')
            fetch = Mock(return_value={'version': 1, 'manifest': [{'name': 'x', 'signature': [1, 1]}],
                                       'changed': [{'name': 'x', 'signature': [1, 1], 'item': codex}], 'found': 1})
            store = RemoteSessionStore(tmp, fetch, lambda: [HOST])
            store.snapshot({**CFG, 'sources': ['Cursor']}); finish(store)
            result = store.snapshot({**CFG, 'sources': ['Cursor']})
            self.assertEqual(result['items'], [])
            self.assertEqual(result['providers'][1]['status'], 'error')


class CursorIntegrationTests(unittest.TestCase):
    def test_saved_settings_gain_cursor_once_then_respect_opt_out(self):
        self.assertIn('Cursor', DEFAULTS['sources'])
        migrated = validate_settings({'sources': ['Codex', 'Claude Code']})
        self.assertEqual(migrated['sources'], ['Codex', 'Claude Code', 'Cursor', 'Trae', 'TraeX'])
        self.assertEqual(validate_settings({**migrated, 'sources': ['Codex']})['sources'], ['Codex'])
        with self.assertRaises(ValueError):
            validate_settings({'sources': ['Cursor', 'Other']})

    def test_references_carry_source_and_machine(self):
        text = '怎样把 Cursor 会话也接进推荐，并且在卡片里标明它来自哪台机器？'
        local = {'id': 'session-'+'a'*24, 'source': 'Cursor', 'title': '本机会话', 'messages': [{'role': 'user', 'text': text}]}
        remote = {**local, 'id': 'session-'+'b'*24, 'title': '远程会话', 'hostName': 'Development'}
        raw = {'candidates': [{'title': '跨机器的会话来源怎样标注', 'hook': '同一个问题可能在不同机器上被讨论。', 'why': '来自两段会话',
                               'direction': '继续深挖', 'category': '工具', 'value': .9,
                               'references': [{'session_id': s['id'], 'quote': text[:30]} for s in (local, remote)],
                               'externalReferences': []}]}
        [topic] = rank_candidates(raw, [local, remote], [], limit=1)
        self.assertEqual([(r['source'], r['machine']) for r in topic['references']], [('Cursor', '本机'), ('Cursor', 'Development')])

    def test_sampling_share_grows_with_square_root_of_source_volume(self):
        now = datetime(2026, 9, 28, tzinfo=timezone.utc).timestamp()
        def session(source, i):
            return {'id': f'{source}-{i}', 'source': source, 'updated': '2026-09-27T00:00:00+00:00', 'messageCount': 4,
                    'title': f'{source} {i}', 'cwd': f'/p/{source}/{i}', 'messages': [{'role': 'user', 'text': '路由延迟为什么在高峰期变长？'}]}
        items = [session('Cursor', i) for i in range(36)]+[session('Codex', i) for i in range(4)]
        rng, first = random.Random(7), []
        for _ in range(3000):
            first.append(select_sessions(items, DEFAULTS, now=now, rng=rng)[0]['source'])
        share = first.count('Codex')/len(first)
        # sqrt weighting: 4/2 : 36/6 -> 25%; plain volume would give 10%.
        self.assertAlmostEqual(share, .25, delta=.04)
        self.assertEqual(len(eligible_sessions(items, DEFAULTS, now)), 40)

    def test_sessions_where_the_user_barely_wrote_are_not_history(self):
        now = datetime(2026, 9, 28, tzinfo=timezone.utc).timestamp()
        base = {'source': 'Cursor', 'updated': '2026-09-27T00:00:00+00:00', 'messageCount': 2, 'userTurnCount': 1}
        said = lambda *texts: [m for t in texts for m in ({'role': 'user', 'text': t}, {'role': 'assistant', 'text': '好的，这就处理。'*20})]
        handoff = '我想先了解这个话题：反馈时延\n首轮请先给我一段有实质信息的科普\n[tide-topic:idea-' + 'a'*24 + ']'
        items = [{**base, 'id': 'hi', 'title': 'hi', 'messages': said('hi')},
                 {**base, 'id': 'greeting-title', 'title': '你好！', 'messages': said('你好！前沿模型 lab 一直说的对齐是什么意思')},
                 {**base, 'id': 'followup', 'title': '你好', 'userTurnCount': 3, 'messages': said('你好', '这个仓库是干什么的', '继续')},
                 {**base, 'id': 'link', 'title': '看看', 'messages': said('[https://arxiv.org/pdf/2604.04979](https://arxiv.org/pdf/2604.04979) 介绍一下')},
                 {**base, 'id': 'shot', 'title': '截图', 'messages': said('# Files mentioned by the user:\n\n## a.png: /tmp/a.png\n\n## My request:\n<image name=[Image #1] path="/tmp/a.png">\n</image>')},
                 {**base, 'id': 'paste', 'title': '日志', 'messages': said('Traceback (most recent call last):\n  File "a.py", line 1\nKeyError: x\n继续')},
                 {**base, 'id': 'handoff-only', 'title': '反馈时延', 'messages': said(handoff)},
                 {**base, 'id': 'handoff-followup', 'title': '反馈时延', 'userTurnCount': 2, 'messages': said(handoff, '线上偶发故障为什么特别难复现？')},
                 {**base, 'id': 'short-question', 'title': '路由', 'messages': said('你好，帮我看看路由延迟')},
                 {**base, 'id': 'counted', 'title': '远程', 'userChars': 42, 'messages': said('继续')},
                 {**base, 'id': 'unknown', 'title': '只有元数据'}]
        self.assertEqual([s['id'] for s in eligible_sessions(items, DEFAULTS, now)],
                         ['greeting-title', 'followup', 'handoff-followup', 'short-question', 'counted', 'unknown'])

if __name__ == '__main__':
    unittest.main()
