import io
import json
import tempfile
import unittest
from pathlib import Path
from tide.web.server import parse_session, SessionStore, MAX_TEXT, MAX_MESSAGES, clean_text
from tide.sessions.session_evidence import source_snapshot
from tide.sessions.session_signals import session_signals, opening_origin


def stream(rows):
    return io.BytesIO(b"\n".join(json.dumps(r).encode() for r in rows))


def message(role, text, **extra):
    return {"type": "response_item", "timestamp": "2026-09-25T08:00:00Z",
            "payload": {"type": "message", "role": role, "content": [{"type": "text", "text": text}], **extra}}


CODEX = [{"type": "session_meta", "payload": {"id": "fixture-codex", "cwd": "/tmp/prototype"}},
         message("developer", "SECRET_SYSTEM"), message("user", "<environment_context>SECRET_ENV</environment_context>"),
         message("user", "怎样做一张 session 卡片？"),
         {"type": "event_msg", "payload": {"type": "user_message", "message": "怎样做一张 session 卡片？"}},
         message("assistant", "SECRET_THINKING", channel="analysis"),
         {"type": "response_item", "payload": {"type": "function_call_output", "output": "SECRET_TOOL"}},
         message("assistant", "先展示来源、标题与更新时间。"),
         {"type": "event_msg", "payload": {"type": "agent_message", "message": "先展示来源、标题与更新时间。"}}]
CLAUDE = [{"type": "user", "sessionId": "fixture-claude", "cwd": "/tmp/learning", "uuid": "u1",
           "message": {"role": "user", "content": [{"type": "text", "text": "卡片如何连接过去的讨论？"},
                                                       {"type": "tool_result", "content": "SECRET_TOOL"}]}},
          {"type": "assistant", "sessionId": "fixture-claude", "uuid": "a1",
           "message": {"role": "assistant", "model": "test-model", "content": [
               {"type": "thinking", "thinking": "SECRET_THINKING"},
               {"type": "text", "text": "保留原文，再慢慢建立关联。 <img src=x onerror=alert(1)>"}]}},
          {"type": "custom-title", "customTitle": "测试会话：跨 Agent 的思考卡片"}]


class ParserTests(unittest.TestCase):
    def test_recommended_origin_counts_only_real_user_followups_before_trimming(self):
        opening = '我想先了解这个话题：测试\n[tide-topic:idea-'+'a'*24+']'
        rows = [CODEX[0], message('user', opening), message('assistant', '科普内容')]
        # Codex mirrors must not double engagement. Tools/context are not user turns.
        rows += [{'type':'event_msg', 'payload':{'type':'user_message', 'message':opening}}]
        for i in range(3):
            rows += [message('user', f'第 {i} 个追问', id=f'q{i}'),
                     message('user', f'第 {i} 个追问', id=f'q{i}'),
                     message('user', '<environment_context>noise</environment_context>'),
                     message('assistant', '解释')]
        parsed = parse_session(stream(rows))
        self.assertEqual((parsed['origin'], parsed['userTurnCount'], parsed['followupCount'], parsed['interestWeight']),
                         ('recommendation', 4, 3, .5))
        snapshot = source_snapshot(parsed)
        self.assertEqual(snapshot['interestWeight'], .5)
        self.assertEqual(session_signals(snapshot)['followupCount'], 3)
        rows += [message('assistant', '更多助手输出') for _ in range(MAX_MESSAGES+5)]
        trimmed = parse_session(stream(rows))
        self.assertTrue(trimmed['limited'])
        self.assertEqual(source_snapshot(trimmed)['interestWeight'], .5)

    def test_goal_continuations_do_not_inflate_interest(self):
        opening = '我想先了解这个话题：测试\n[tide-topic:idea-'+'a'*24+']'
        internal = '<codex_internal_context source="goal">自动继续执行</codex_internal_context>'
        for legacy in (False, True):
            def row(role, text):
                if legacy:
                    return {'type': 'event_msg', 'payload': {
                        'type': 'user_message' if role == 'user' else 'agent_message',
                        'message': text}}
                return message(role, text)
            rows = [CODEX[0], row('user', opening), row('assistant', '解释')]
            for _ in range(12):
                rows += [row('user', internal), row('assistant', '继续工作')]
            parsed = parse_session(stream(rows))
            self.assertEqual((parsed['userTurnCount'], parsed['followupCount'], parsed['interestWeight']),
                             (1, 0, .2))
            self.assertNotIn('自动继续执行', json.dumps(parsed, ensure_ascii=False))
            rows += [row('user', internal+'\n请进一步解释原理')]
            parsed = parse_session(stream(rows))
            self.assertEqual(parsed['followupCount'], 1)
            self.assertEqual(parsed['messages'][-1]['text'], '请进一步解释原理')
        quoted = '请解释 <codex_internal_context source="goal"> 的作用'
        self.assertEqual(clean_text(quoted), quoted)

    def test_codex_notifications_are_not_user_turns_and_keep_a_typed_suffix(self):
        rows = CODEX+[message('user', '<subagent_notification>{"status":"done","result":"SECRET_RESULT"}</subagent_notification>'),
                      message('assistant', '子任务结束。'),
                      message('user', '<task-notification>SECRET_TASK</task-notification>\n那缓存键要不要变？'),
                      message('assistant', '不用。')]
        parsed = parse_session(stream(rows))
        self.assertEqual((parsed['userTurnCount'], parsed['noticeCount']), (2, 2))
        self.assertEqual([m['text'] for m in parsed['messages'] if m['role'] == 'user'],
                         ['怎样做一张 session 卡片？', '那缓存键要不要变？'])
        self.assertNotIn('SECRET_', json.dumps(parsed, ensure_ascii=False))

    def test_notices_in_an_old_cached_snapshot_do_not_count_as_engagement(self):
        from tide.sessions.snapshots import is_notice, snapshot_messages, strip_notice, user_chars
        parsed = parse_session(stream(CODEX+[message('assistant', '解释')]))
        clean = source_snapshot(parsed)
        stale = {**clean, 'messages': clean['messages']+[
            {'role': 'user', 'text': 'Your previous response was interrupted. Continue from where you left off.'},
            {'role': 'user', 'text': '<subagent_notification>{}</subagent_notification>'}]}
        self.assertEqual(session_signals(stale)['userTurnCount'], session_signals(clean)['userTurnCount'])
        self.assertEqual(user_chars(stale['messages']), user_chars(clean['messages']))
        self.assertEqual(snapshot_messages(stale['messages']), snapshot_messages(clean['messages']))
        self.assertTrue(is_notice('[Request interrupted by user for tool use]'))
        # Quoting the phrase mid-sentence is the user's own words.
        quoted = '为什么会出现 Perform any necessary follow-up actions in response to the subagent completion above？'
        self.assertEqual(strip_notice(quoted), quoted)
        self.assertFalse(is_notice(''))

    def test_legacy_handoff_and_later_quoted_handoff(self):
        old = '我想聊：一个问题\n先说一个具体例子或你的看法，再问我一个容易接着聊的问题'
        legacy = [CODEX[0], {'type':'event_msg', 'payload':{'type':'user_message', 'message':old}},
                  {'type':'event_msg', 'payload':{'type':'agent_message', 'message':'解释'}}]
        self.assertEqual(parse_session(stream(legacy))['interestWeight'], .2)
        organic = parse_session(stream(CODEX+[message('user', old)]))
        self.assertEqual(organic['origin'], 'organic')
        self.assertEqual(organic['interestWeight'], 1)
        self.assertEqual(opening_origin('我想聊：这个工作任务')[0], 'organic')

    def test_claude_recommendation_and_weight_cap(self):
        opening = '我想先了解这个话题：测试\n首轮请先给我一段有实质信息的科普'
        rows = [{**CLAUDE[0], 'message':{'role':'user','content':opening}}, CLAUDE[1]]
        for i in range(12):
            rows += [{**CLAUDE[0], 'uuid':f'follow-{i}', 'message':{'role':'user','content':'请解释原理'}},
                     {**CLAUDE[1], 'uuid':f'reply-{i}'}]
        parsed = parse_session(stream(rows))
        self.assertEqual(parsed['followupCount'], 12)
        self.assertEqual(parsed['interestWeight'], .8)
        # Adaptive handoffs whose marker the user deleted in the draft.
        edited = '我想先了解这个话题：测试\n\n我最想先弄清：原文讲了什么\n\n首轮请按顺序讲清这些问题：\n1. 场景？'
        self.assertEqual(opening_origin(edited), ('recommendation', ''))
        self.assertEqual(opening_origin('我想先了解这个话题：测试，首轮你随便讲讲')[0], 'organic')

    def test_injected_browser_context_preserves_user_suffix(self):
        self.assertEqual(clean_text('<in-app-browser-context>page</in-app-browser-context>\n真正的问题'), '真正的问题')
        self.assertEqual(clean_text('<in-app-browser-context>page</in-app-browser-context>'), '')
        self.assertEqual(clean_text('<in-app-browser-context source="ambient-ui-state">page</in-app-browser-context>'), '')

    def test_codex_excludes_context_tools_reasoning_and_duplicate_stream(self):
        parsed = parse_session(stream(CODEX))
        self.assertEqual(parsed["source"], "Codex")
        self.assertEqual(parsed["project"], "prototype")
        self.assertEqual(parsed["messageCount"], 2)
        self.assertEqual(len(parsed["messages"]), 2)
        self.assertNotIn("SECRET_", json.dumps(parsed))

    def test_legacy_codex_and_partial_last_line(self):
        rows = [r for r in CODEX if r["type"] in ("session_meta", "event_msg")]
        raw = stream(rows).read() + b'\n{"type":'
        parsed = parse_session(io.BytesIO(raw))
        self.assertEqual(len(parsed["messages"]), 2)
        self.assertEqual(parsed["skippedLines"], 1)

    def test_claude_plaintext_identity_and_title(self):
        parsed = parse_session(stream(CLAUDE))
        self.assertEqual(parsed["source"], "Claude Code")
        self.assertEqual(parsed["project"], "learning")
        self.assertEqual(parsed["model"], "test-model")
        self.assertEqual(parsed["title"], CLAUDE[-1]["customTitle"])
        self.assertEqual(parsed["messageCount"], 2)
        self.assertNotIn("SECRET_", json.dumps(parsed))
        self.assertIn("<img", parsed["excerpt"])  # Escaping is the renderer's responsibility.
        self.assertEqual(parsed["id"], parse_session(stream(CLAUDE))["id"])

    def test_claude_tool_only_and_sidechain_excluded(self):
        rows = CLAUDE + [{"type": "user", "sessionId": "fixture-claude", "isSidechain": True,
                          "message": {"role": "user", "content": "SECRET_SUBAGENT"}}]
        self.assertNotIn("SECRET_SUBAGENT", json.dumps(parse_session(stream(rows))))

    def test_truncation_and_bad_inputs(self):
        parsed = parse_session(stream(CODEX + [message("user", "x" * (MAX_TEXT + 1))]))
        self.assertTrue(parsed["limited"])
        self.assertTrue(parsed["messages"][-1]["truncated"])
        self.assertIsNone(parse_session(io.BytesIO(b"not json")))
        self.assertIsNone(parse_session(stream([{"type": "random", "message": "arbitrary"}])))
        parsed = parse_session(stream([{"type": "session_meta", "payload": {"id": "x", "cwd": []}},
                                       message("user", "okay", id=[])]))
        self.assertEqual(parsed["project"], "未标记项目")

    def test_cache_refresh_and_no_outside_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "sessions"
            root.mkdir()
            path = root / "a.jsonl"
            path.write_bytes(stream(CODEX).read())
            outside = Path(tmp) / "outside.jsonl"
            outside.write_bytes(stream(CLAUDE).read())
            (root / "outside.jsonl").symlink_to(outside)
            store = SessionStore({"Codex": root})
            first = store.scan(24)
            self.assertEqual(len(first["sessions"]), 1)
            self.assertEqual(first["providers"][0]["found"], 1)
            with path.open("ab") as f:
                f.write(b"\n" + stream([message("user", "刷新后出现的新问题")]).read())
            self.assertIn("刷新后", store.scan(24)["sessions"][0]["question"])
            path.unlink()
            self.assertEqual(store.scan(24)["sessions"], [])
            self.assertEqual(store.details, {})


if __name__ == "__main__":
    unittest.main()
