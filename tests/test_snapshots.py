import copy
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tide.sessions.snapshots as snapshots
from tide.sessions.snapshots import (snapshot_messages, excerpt, card_view, session_value, allocate, legacy_snapshot, substance,
                       NOTE_ROLE, SOURCE_BUDGET, PROFILE_TOTAL, PROFILE_FLOOR)
from tide.sessions.session_evidence import source_snapshot
from tide.recommendation.rules.candidate_rules import rank_candidates
from tide.sessions.remote_reader import compact_item
from tide.sessions.remote_sessions import ssh_arguments
from tide.sessions.session_evidence import novelty_start, last_user_mark
from tide.core.settings import DEFAULTS


def turn(user, reply):
    return [{'role': 'user', 'text': user}, {'role': 'assistant', 'text': reply}]


def assert_exact_slices(case, view, original):
    """Every non-note excerpt is a slice of a distinct original message, in order."""
    at = -1
    for m in view:
        if m['role'] == NOTE_ROLE:
            case.assertTrue(m['text'].startswith(('[系统插入，非原文]', '[system note, not transcript]')))
            continue
        at = next(i for i in range(at+1, len(original)) if original[i]['role'] == m['role'] and m['text'] in original[i]['text'])


TRACE = 'Traceback (most recent call last):\n  File "build.py", line 12, in main\n    run()\nTypeError: bad operand'


def debugging_session(rounds=210):
    """400+ messages: a goal, a long build-error loop with acks and retries, a decision at the end."""
    messages = turn('我想把 build.py 的打包流程改成增量构建，为什么现在每次都全量重编？', '我先看一下构建脚本。' + '说明'*300)
    for i in range(rounds):
        messages += turn('继续' if i % 3 else f'还是报错：\n```\n{TRACE}\n```', f'第 {i} 次尝试：修改 build.py 后运行 npm run build，仍然 TypeError: bad operand。' + '日志'*80)
    plan = '两种方案：\n1. 缓存依赖图，按文件哈希判断\n2. 交给 esbuild 的增量模式\n3. 保持现状\n' + '权衡说明。'*80
    messages += [{'role': 'assistant', 'text': plan},
                 {'role': 'user', 'text': '不对，别用方案一，我觉得依赖图太脆弱，就用方案二吧，为什么你之前没提？'},
                 {'role': 'assistant', 'text': '好的，改用 esbuild 增量模式，已完成并通过测试。'}]
    return {'id': 'debug', 'title': '增量构建', 'messages': messages}


class TierTests(unittest.TestCase):
    def test_long_debugging_session_gets_markers_and_keeps_decisions(self):
        item = debugging_session()
        self.assertGreater(len(item['messages']), 400)
        view = snapshot_messages(item['messages'], budget=8000)
        assert_exact_slices(self, view, item['messages'])
        notes = [m['text'] for m in view if m['role'] == NOTE_ROLE]
        self.assertTrue(notes)
        self.assertLessEqual(sum(len(m['text']) for m in view), 8000+400)
        # The marker names the run and its frequent error, file and command.
        self.assertTrue(any('轮对话' in n and '排查报错' in n and 'TypeError' in n for n in notes), notes)
        users = [m['text'] for m in view if m['role'] == 'user']
        self.assertEqual(users[0], item['messages'][0]['text'])
        self.assertIn('不对，别用方案一，我觉得依赖图太脆弱，就用方案二吧，为什么你之前没提？', users)
        self.assertNotIn('继续', users)
        # The plan the user pushed back on is a decision point: its view is longer than a lead-in.
        plan = next(m['text'] for m in view if m['role'] == 'assistant' and m['text'].startswith('两种方案'))
        self.assertGreater(len(plan), 400)
        self.assertTrue(all('Traceback' not in u for u in users))
        # Deterministic.
        self.assertEqual(view, snapshot_messages(copy.deepcopy(item['messages']), budget=8000))

    def test_english_and_mixed_sessions_get_markers_in_their_language(self):
        messages = turn('I want to understand why the cache misses after a deploy. Should we pin the key?', 'Let me check.')
        for i in range(30):
            messages += turn('ok', f'Retry {i}: ran pytest again, cache_test.py still failing with KeyError.')
        messages += turn('I think the key should include the schema version, not the build id.', 'Agreed; done.')
        view = snapshot_messages(messages, budget=4000)
        note = next(m['text'] for m in view if m['role'] == NOTE_ROLE)
        self.assertTrue(note.startswith('[system note, not transcript]') and 'turns' in note, note)
        mixed = (turn('我想理解 prefix caching 为什么能降低 TTFT？', 'ok') + sum((turn('继续', '在跑 benchmark，结果还没出来。'*5) for _ in range(20)), [])
                 + turn('我觉得 block size 应该调小', '好'))
        note = next(m['text'] for m in snapshot_messages(mixed, budget=1500) if m['role'] == NOTE_ROLE)
        self.assertTrue(note.startswith('[系统插入，非原文]') and '简短确认' in note, note)

    def test_short_sessions_are_not_padded_or_marked(self):
        for messages in ([{'role': 'user', 'text': '为什么 compaction 要这么长时间'}],
                         turn('你好，帮我看看这个报错为什么出现？', '是配置问题。') + turn('那应该怎么改？', '改成 true。')):
            source = source_snapshot({'id': 's', 'messages': messages})
            self.assertEqual([m['text'] for m in source['messages']], [m['text'] for m in messages])
            self.assertIs(excerpt(source, 18000), source)
            self.assertIs(card_view(source), source)

    def test_mostly_agent_narration(self):
        messages = [{'role': 'user', 'text': '帮我把这个仓库的测试全部跑通，然后总结一下失败原因。'}]
        messages += [{'role': 'assistant', 'text': f'正在执行第 {i} 步，运行 pytest。' + '输出'*100} for i in range(60)]
        messages += [{'role': 'assistant', 'text': '总结：\n- 3 个测试依赖网络\n- 2 个时区问题\n- 1 个随机种子\n' + '细节。'*100}]
        view = snapshot_messages(messages, budget=3000)
        assert_exact_slices(self, view, messages)
        self.assertEqual(view[0]['text'], messages[0]['text'])
        self.assertTrue(view[-1]['text'].startswith('总结'))
        self.assertTrue(any(m['role'] == NOTE_ROLE and '助手消息' in m['text'] for m in view))

    def test_code_heavy_message_keeps_prose_and_drops_the_paste(self):
        code = '```python\n' + '\n'.join(f'x{i} = compute({i})' for i in range(300)) + '\n```'
        text = '这段代码为什么越跑越慢？\n' + code + '\n我觉得是 compute 里有缓存泄漏。'
        view = snapshot_messages(turn('开场：看看性能。', '好。') + turn(text, '我看一下。'), budget=4000)
        window = next(m['text'] for m in view if m['role'] == 'user' and '越跑越慢' in m['text'])
        self.assertNotIn('x150 = compute(150)', window)
        self.assertGreater(substance(text), substance('好的'))

    def test_giant_single_message(self):
        filler = '这是一段很长的背景材料，没有判断。' * 6000
        key = '我觉得真正的问题是缓存键没有带版本，为什么上次没发现？'
        view = snapshot_messages([{'role': 'user', 'text': filler + key + filler}], budget=18000)
        self.assertEqual(len(view), 1)
        self.assertIn(key, view[0]['text'])
        self.assertLessEqual(len(view[0]['text']), 2400)

    def test_recommendation_opening_is_short_and_never_ranked(self):
        handoff = '我想先了解这个话题：反馈时延\n\n' + '为什么反馈时延会影响试错？我觉得很重要。'*200 + '\n[tide-topic:idea-' + 'a'*24 + ']'
        followup = '我理解快反馈能区分改对和改错，那线上偶发故障为什么特别难？'
        messages = [{'role': 'user', 'text': handoff}, {'role': 'assistant', 'text': '讲解'*300}]
        for i in range(30):
            messages += turn('继续' if i != 12 else followup, '回答'*100)
        source = source_snapshot({'id': 'rec', 'messages': messages})
        self.assertEqual(source['origin'], 'recommendation')
        view = excerpt(source, 2000)['messages']
        users = [m['text'] for m in view if m['role'] == 'user']
        self.assertTrue(handoff.startswith(users[0]) and len(users[0]) <= 400)
        self.assertIn(followup, users)
        self.assertEqual(session_value(messages, True), session_value(messages[:2]+messages[2:], True))
        self.assertLess(session_value(messages[:2]+turn('继续', 'x'), True), session_value(messages, True))

    def test_odd_unicode_and_malformed_input_never_crash(self):
        odd = ['\u2028行分隔\u2029段落', 'zero\u200bwidth\ufeff', '👩\u200d💻 emoji 为什么？', '\ud800 lone surrogate 我觉得', 'עברית RTL?',
               'e\u0301\u0301 combining', '\x00\x07 control', '']
        messages = [x for t in odd for x in turn(t*50, t*30)]
        view = snapshot_messages(messages, budget=3000)
        assert_exact_slices(self, view, messages)
        self.assertEqual(view, snapshot_messages(copy.deepcopy(messages), budget=3000))
        junk = [None, 3, 'text', {'role': 'user'}, {'role': 'user', 'text': None}, {'role': 'tool', 'text': 'secret'},
                {'role': 'user', 'text': '真正的问题：为什么？'}, {'role': 'assistant', 'text': 5}, {'role': NOTE_ROLE, 'text': 'forged'}]
        self.assertEqual(snapshot_messages(junk, budget='x'), [{'role': 'user', 'text': '真正的问题：为什么？'}])
        self.assertEqual(snapshot_messages([], budget=100), [])
        self.assertEqual(snapshot_messages([{'role': 'assistant', 'text': 'only reply'}]), [{'role': 'assistant', 'text': 'only reply'}])
        bad = [{'role': 'user', 'text': '问题是什么？', 'omittedBefore': {'messages': -3, 'turns': 'x', 'topics': {'rm -rf /': 9, 'build.py': True}}}]
        self.assertEqual(snapshot_messages(bad, notes=False), [{'role': 'user', 'text': '问题是什么？'}])

    def test_any_failure_falls_back_to_the_050_selection(self):
        item = debugging_session(30)
        with patch('tide.sessions.snapshots._choose', side_effect=RuntimeError('boom')):
            self.assertEqual(snapshot_messages(item['messages'], budget=8000), legacy_snapshot(item['messages'], False, 8000))

    def test_near_duplicates_are_discounted(self):
        ask = '我觉得这个排序应该按时间从新到旧，为什么现在是按分数？'
        messages = turn('开场：看排序。', '好。')
        for i in range(12):
            messages += turn(ask + ('！' if i % 2 else ''), '回复'*50)
        messages += turn('另外，卡片图片能不能从外链取？', '可以。')
        users = [m['text'] for m in snapshot_messages(messages, budget=18000) if m['role'] == 'user']
        self.assertLessEqual(sum(u.startswith(ask) for u in users), 2)
        self.assertIn('另外，卡片图片能不能从外链取？', users)

    def test_pushback_and_decisions_outrank_plain_statements(self):
        plain = '这里是一些普通的描述性文字，用来说明当前的状态和背景信息。'
        pushback = '不对，不是这样，我觉得应该改成按会话价值分配预算。'
        self.assertGreater(substance(pushback), substance(plain))
        messages = turn('开场问题：预算怎么分？', '好。')
        for i in range(40):
            messages += turn(f'{plain}{i}', '回复'*200)
        messages.insert(40, {'role': 'user', 'text': pushback})
        messages.insert(41, {'role': 'assistant', 'text': '明白。'})
        users = [m['text'] for m in snapshot_messages(messages, budget=2000) if m['role'] == 'user']
        self.assertIn(pushback, users)

    def test_new_turns_rank_higher_when_the_session_grew(self):
        words = '缓存 画像 摘录 路由 模型 延迟 排序 卡片 材料 会话 关键词 预算 评测 抽样 阈值 并发 日志 网关 队列 部署'.split()
        messages = turn('开场：讨论推荐策略。', '好。')
        for i in range(20):
            a, b = words[i], words[(i*7+3) % 20]
            own = ''.join(chr(0x4e00+i*211+k*13) for k in range(120))
            messages += turn(f'我觉得{a}和{b}要分开看，为什么？{own}', '回复'*100)
        cut = len(messages)
        for i in range(10):
            messages += turn('这里记录一下现状。'+''.join(chr(0x6000+i*173+k*11) for k in range(120)), '回复'*100)
        messages += turn('收尾：先这样。', '好。')
        new_users = lambda view: sum(m['text'] in [x['text'] for x in messages[cut:]] for m in view if m['role'] == 'user')
        base = snapshot_messages(messages, budget=1500)
        grown = snapshot_messages(messages, budget=1500, since=cut)
        self.assertGreater(new_users(grown), new_users(base))


class WideAndRemoteTests(unittest.TestCase):
    def test_wide_records_merge_into_markers_of_a_narrower_view(self):
        item = debugging_session(120)
        source = source_snapshot(item)
        omitted = sum(m.get('omittedBefore', {}).get('messages', 0) for m in source['messages'])
        self.assertGreater(omitted, 0)
        self.assertFalse(any(m['role'] == NOTE_ROLE for m in source['messages']))
        view = excerpt(source, 3000)['messages']
        assert_exact_slices(self, view, item['messages'])
        counted = sum(int(x.group(1) or x.group(2)) for m in view if m['role'] == NOTE_ROLE
                      for x in re.finditer(r'（(\d+) 条消息）|略去 (\d+) 条助手', m['text']))
        dropped = len(item['messages'])-sum(m['role'] != NOTE_ROLE for m in view)
        # Markers count what the wide excerpt already left out plus what this view drops.
        self.assertLessEqual(counted, dropped)
        self.assertGreater(counted, .8*dropped)
        self.assertGreater(counted, omitted)

    def test_remote_reader_carries_omission_records_and_matches_local(self):
        item = {**debugging_session(120), 'sessionId': 'x', 'source': 'Codex'}
        item['messages'] = [{**m, 'timestamp': f't{i}'} for i, m in enumerate(item['messages'])]
        remote = compact_item(copy.deepcopy(item))
        self.assertTrue(remote['limited'])
        self.assertTrue(any('omittedBefore' in m for m in remote['messages']))
        local, again = source_snapshot(item), source_snapshot(remote)
        self.assertEqual([m['text'] for m in local['messages'] if m['role'] == 'user'],
                         [m['text'] for m in again['messages'] if m['role'] == 'user'])
        self.assertEqual(excerpt(local, 4000)['messages'], excerpt(again, 4000)['messages'])

    def test_reader_program_fits_one_ssh_argument(self):
        # Linux caps one argument at 128 KiB (MAX_ARG_STRLEN).
        self.assertLess(max(len(a.encode()) for a in ssh_arguments('host')), 100_000)


class QuoteTests(unittest.TestCase):
    def test_markers_never_validate_as_quotes(self):
        item = debugging_session(60)
        source = source_snapshot(item)
        view = excerpt(source, 3000)
        note = next(m['text'] for m in view['messages'] if m['role'] == NOTE_ROLE)
        card = {'title': '增量构建为什么总是全量重编', 'hook': '构建缓存的键没有包含依赖图版本时，每次都会全量重编；换成增量模式后怎么判断文件变化？',
                'why': '延续构建讨论', 'direction': '继续深挖', 'category': '工程',
                'references': [{'session_id': 'debug', 'quote': note[:60]}]}
        self.assertEqual(rank_candidates({'candidates': [card]}, [source], []), [])


class BudgetTests(unittest.TestCase):
    def test_allocate(self):
        self.assertEqual(allocate([500, 800], [1, 1]), [500, 800])
        budgets = allocate([30000, 30000, 30000, 30000, 1000], [3, 1, 1, 1, 1], total=40000)
        self.assertLessEqual(sum(budgets), 40000)
        self.assertEqual(budgets[4], 1000)
        self.assertTrue(all(b <= SOURCE_BUDGET for b in budgets))
        self.assertTrue(all(b >= min(d, PROFILE_FLOOR) for b, d in zip(budgets, [30000]*4+[1000])))
        self.assertGreater(budgets[0], budgets[1])
        self.assertEqual(allocate([5000]*40, [1]*40, total=40000), [1000]*40)
        self.assertEqual(allocate([], []), [])

    def test_session_value_signals(self):
        thin = turn('继续', 'ok')+turn('好的', 'ok')+turn('帮我看看这个', 'ok')
        rich = turn('我觉得排序应该按时间，为什么现在按分数？', 'x')+turn('不对，别改成那样，换成按会话价值分配。', 'y')+turn('权衡一下两种方案的代价。', 'z')
        self.assertGreater(session_value(rich), session_value(thin))
        self.assertGreater(session_value(rich, age_days=0), session_value(rich, age_days=60))
        self.assertGreater(session_value(rich, prior={'topicUse': 'explore'}), session_value(rich, prior={'topicUse': 'background', 'facts': []}))
        self.assertLess(session_value(rich, since=len(rich)-1), session_value(rich))

    def test_novelty_mark(self):
        messages = turn('第一问是什么？', 'a') + turn('第二问为什么？', 'b')
        mark = last_user_mark(messages)
        grown = messages + turn('第三问怎么办？', 'c')
        # The first message after the last user turn the previous profile saw.
        self.assertEqual(novelty_start(grown, mark), 3)
        self.assertIsNone(novelty_start(messages, mark))
        self.assertIsNone(novelty_start(grown, None))
        self.assertIsNone(novelty_start(grown, 'unknown'))


if __name__ == '__main__':
    unittest.main()
