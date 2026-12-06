import copy
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Lock
from unittest.mock import Mock, patch
from urllib.parse import urlsplit, parse_qs
from tide.app.application import Application
from tide.app.web_feed import WebFeedService
from tide.recommendation.reading.handoff import HANDOFF_LIMIT
from tide.recommendation.rules.candidate_rules import description_issue, rank_candidates
from tide.sessions.session_evidence import history_evidence, source_snapshot
from tide.sessions.snapshots import substance, card_view, user_chars, SNAPSHOT_BUDGET, CARD_SNAPSHOT_BUDGET, ASSISTANT_SHARE
from tide.sessions.session_signals import opening_origin, session_signals
from tide.recommendation.reading.reading import assess_reader


SOURCES = [
    {"id": "session-one", "source": "Codex", "title": "测试实验", "messages": [{"role": "user", "text": "我想让 AI 连续优化推理，但每轮改进要可以独立验证。"}]},
    {"id": "session-two", "source": "Claude Code", "title": "测试推荐", "messages": [{"role": "user", "text": "如何根据过去的讨论推荐值得继续探索的新问题？"}]},
]


def candidate(title="能把推理优化看成一组可证伪的假设吗？", direction="继续深挖", refs=None, value=.8):
    return {"title": title, "hook": "以一个新的角度展开，而不只是重命名会话。", "why": "延伸自用户对独立验证的关注。",
            "opening": "请基于过去的讨论，先提出一个可验证的假设，并与我交流。", "direction": direction,
            "category": "认知升级", "value": value, "references": refs or [{"session_id": "session-one", "quote": "但每轮改进要可以独立验证。"}]}


ARTICLE_QUOTE = "The team replaced the nightly batch job with a streaming indexer that updates in under two seconds."
ARTICLE = {"id": "web-eng", "url": "https://eng.example/streaming-index", "title": "How we rebuilt search indexing",
           "source": "Example Engineering", "seed": False,
           "text": "Intro paragraph about the company. " * 30 + ARTICLE_QUOTE + " Later sections cover limits. " * 20,
           "content": {"kind": "explanation", "gain": "用流式索引替代夜间批处理，把更新延迟降到两秒内", "quote": ARTICLE_QUOTE}}
PLAN = {"intent": "弄清这支团队为什么放弃夜间批处理、流式索引具体怎么做", "readSource": True,
        "questions": ["原来的夜间批处理在什么场景下出了问题？", "流式索引怎样增量更新，关键设计是什么？",
                      "两秒内更新的结果是作者自述还是有数据？", "这种做法的代价和局限是什么？"],
        "notes": ["两秒延迟是作者自述，原文没有独立验证"]}
OLD_FIXED = ("首轮请先给我一段有实质信息的科普", "这次是自由探索，请围绕一个具体发现展开", "先讲清这是什么、发生了什么以及必要背景")


def article_card(direction="自由探索", opening=PLAN, refs=None):
    item = {**candidate("流式索引怎样替代夜间批处理", direction, refs=refs), "opening": opening,
            "externalReferences": [{"web_id": ARTICLE["id"], "quote": ARTICLE_QUOTE}]}
    if direction == "自由探索":
        item["references"] = []
    if opening is None:
        item.pop("opening")
    return item


class OpeningTests(unittest.TestCase):
    def rank(self, item, sources=()):
        return rank_candidates({"candidates": [item]}, list(sources), [], materials=[ARTICLE])

    def handoff(self, topics):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = Application(tmp.name)
        app.feed.save({'cards': [{**t, 'deliveredAt': 1000} for t in topics]})
        store = WebFeedService(app)
        return {t["id"]: store.handoff(t["id"])["prompt"] for t in topics}

    def test_valid_opening_is_stored_and_card_without_one_is_accepted(self):
        topic = self.rank(article_card())[0]
        self.assertEqual(topic["opening"]["questions"], PLAN["questions"])
        self.assertIs(topic["opening"]["readSource"], True)
        self.assertIn(ARTICLE_QUOTE, topic["externalReferences"][0]["excerpt"])
        self.assertLessEqual(len(topic["externalReferences"][0]["excerpt"]), 602)
        bare = self.rank(article_card(opening=None))
        self.assertEqual(len(bare), 1)
        self.assertNotIn("opening", bare[0])

    def test_malformed_opening_is_dropped_not_the_card(self):
        for bad in ("请先提出一个假设并与我交流。", [], {"intent": "", "questions": PLAN["questions"], "notes": [], "readSource": True},
                    {**PLAN, "questions": ["只有一个问题？"]}, {**PLAN, "questions": "不是列表"},
                    {**PLAN, "notes": None}, {**PLAN, "intent": "长" * 200},
                    {**PLAN, "questions": ["过长的问题" * 40, "第二个问题？"]}):
            with self.subTest(bad=str(bad)[:40]):
                ranked = self.rank(article_card(opening=bad))
                self.assertEqual(len(ranked), 1)
                self.assertNotIn("opening", ranked[0])
        capped = self.rank(article_card(opening={**PLAN, "questions": [f"问题 {i}？" for i in range(9)],
                                                 "notes": ["a 提醒", 3, "b 提醒", "c 提醒", "d 提醒"], "readSource": "yes"}))[0]["opening"]
        self.assertEqual(capped["questions"], [f"问题 {i}？" for i in range(5)])
        self.assertEqual(capped["notes"], ["a 提醒", "b 提醒", "c 提醒"])
        self.assertIs(capped["readSource"], False)

    def test_opening_cannot_carry_unreferenced_session_text(self):
        private = "我们内部的计费网关在周五下午把重试次数改成了五次"
        source = {"id": "session-one", "source": "Codex", "title": "测试实验",
                  "messages": [{"role": "user", "text": SOURCES[0]["messages"][0]["text"]}, {"role": "user", "text": private}]}
        leak = {**PLAN, "notes": ["用户提过" + private[:16]]}
        ranked = self.rank(article_card("连接新发现", leak), [source])
        self.assertEqual(len(ranked), 1)
        self.assertNotIn("opening", ranked[0])
        # Quoting what the card already references is fine.
        quoted = {**PLAN, "notes": ["用户关心" + "但每轮改进要可以独立验证"]}
        self.assertIn("opening", self.rank(article_card("连接新发现", quoted), [source])[0])
        prompt = self.handoff(self.rank(article_card("连接新发现", PLAN), [source]))
        self.assertNotIn("计费网关", next(iter(prompt.values())))

    def test_handoff_follows_card_plan_with_fixed_guardrails(self):
        topic = self.rank(article_card())[0]
        prompt = self.handoff([topic])[topic["id"]]
        self.assertTrue(prompt.startswith("我想先了解这个话题：" + topic["title"]))
        self.assertIn("我最想先弄清：" + PLAN["intent"], prompt)
        positions = [prompt.index(f"{i}. {q}") for i, q in enumerate(PLAN["questions"], 1)]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("- " + PLAN["notes"][0], prompt)
        self.assertIn("请先打开并读完下面的原文链接", prompt)
        self.assertIn(ARTICLE["url"], prompt)
        self.assertIn(ARTICLE["content"]["gain"], prompt)
        self.assertIn("原文摘录：", prompt)
        for rule in ("以原文或一手资料为准", "不编造", "不以向我提问或出题收尾", "等我回复", "不修改文件或运行实验", "本话题的讲解起点"):
            self.assertIn(rule, prompt)
        for old in OLD_FIXED:
            self.assertNotIn(old, prompt)
        self.assertLess(len(prompt), 6000)
        self.assertEqual(opening_origin(prompt), ("recommendation", topic["id"]))
        unmarked = prompt.rsplit("\n\n", 1)[0]
        self.assertEqual(opening_origin(unmarked), ("recommendation", ""))

    def test_fallback_depends_on_article_kind_and_direction(self):
        kinds = {}
        for kind in ("explanation", "case", "research"):
            material = {**ARTICLE, "content": {**ARTICLE["content"], "kind": kind}}
            topic = rank_candidates({"candidates": [article_card(opening=None)]}, [], [], materials=[material])[0]
            kinds[kind] = self.handoff([topic])[topic["id"]]
        self.assertEqual(len(set(kinds.values())), 3)
        self.assertIn("这项研究想回答什么问题", kinds["research"])
        self.assertIn("原文讲的是一件什么事", kinds["case"])
        for prompt in kinds.values():
            self.assertIn("先弄清原文本身讲了什么：" + ARTICLE["content"]["gain"], prompt)
            self.assertIn("请先打开并读完下面的原文链接", prompt)
            for old in OLD_FIXED:
                self.assertNotIn(old, prompt)
        bridge = self.rank(article_card("连接新发现", None), SOURCES)[0]
        deep = rank_candidates({"candidates": [candidate()]}, SOURCES, [])[0]
        prompts = self.handoff([bridge, deep])
        self.assertIn("不要推测它和我的具体项目、系统或决定有什么关系", prompts[bridge["id"]])
        self.assertNotIn("能具体对上哪一点", prompts[bridge["id"]])
        self.assertTrue(prompts[bridge["id"]].split("这张卡要注意")[0].rstrip().endswith("有什么局限？"))
        self.assertIn("接着历史会话里没解决的地方", prompts[deep["id"]])
        self.assertNotIn("原文链接", prompts[deep["id"]])
        self.assertIn(deep["references"][0]["quote"], prompts[deep["id"]])
        self.assertNotIn(SOURCES[1]["messages"][0]["text"], prompts[deep["id"]])

    def test_material_openings_do_not_speculate_about_the_readers_work(self):
        guess = "它能怎样用到你手头的路由项目里？"
        spec = {**PLAN, "questions": [*PLAN["questions"], guess], "notes": ["和用户工作的联系只是推测，放最后", *PLAN["notes"]]}
        for direction in ("连接新发现", "自由探索"):
            with self.subTest(direction=direction):
                [card] = self.rank(article_card(direction, spec), SOURCES)
                self.assertEqual(card["opening"]["questions"], PLAN["questions"])
                self.assertEqual(card["opening"]["notes"], PLAN["notes"])
        # A speculative intent drops the plan (the fallback is used), never the card.
        [card] = self.rank(article_card("连接新发现", {**PLAN, "intent": "弄清这套方法和用户的项目有什么对应"}), SOURCES)
        self.assertNotIn("opening", card)
        # A neutral closing question is kept; plans stored before the lint are cleaned at handoff.
        neutral = {**PLAN, "questions": [*PLAN["questions"], "这种做法在什么条件下会失效？"]}
        self.assertEqual(self.rank(article_card("连接新发现", neutral), SOURCES)[0]["opening"]["questions"][-1], "这种做法在什么条件下会失效？")
        stored = {**self.rank(article_card("连接新发现", PLAN), SOURCES)[0]}
        stored["opening"] = {**stored["opening"], "questions": [*PLAN["questions"], guess]}
        self.assertNotIn(guess, self.handoff([stored])[stored["id"]])
        for text in ("推测地看，这种瓶颈转移会怎样改变你关心的 AI Infra 工作？", "这项研究的排名变化，是否可能影响高召回路由的边界排序？这是推测。",
                     "把日志方法与路由收益判断的联系明确标为推测。", "与 AI 自主优化推理流程的联系是基于瓶颈转移的推测。"):
            with self.subTest(text=text):
                [card] = self.rank(article_card("连接新发现", {**PLAN, "questions": [*PLAN["questions"], text], "notes": [text]}), SOURCES)
                self.assertEqual((card["opening"]["questions"], card["opening"]["notes"]), (PLAN["questions"], []))
        for text in ("原文的两秒延迟是怎样测出来的？", "作者自述和独立验证分别有哪些？"):
            self.assertIn(text, self.rank(article_card("连接新发现", {**PLAN, "questions": [*PLAN["questions"][:3], text]}), SOURCES)[0]["opening"]["questions"])

    def test_handoff_exposes_the_plan_it_used(self):
        card = self.rank(article_card())[0]
        old = {**self.rank(article_card(opening=None))[0], "id": "idea-" + "0" * 24}
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(tmp)
            app.feed.save({'cards': [{**card, 'deliveredAt': 1000}, {**old, 'deliveredAt': 1000}]})
            store = WebFeedService(app)
            pack = store.handoff(card["id"])
            self.assertEqual((pack["planSource"], pack["plan"]["questions"]), ("card", PLAN["questions"]))
            fallback = store.handoff(old["id"])
            self.assertEqual(fallback["planSource"], "fallback")
            self.assertIn("我最想先弄清：" + fallback["plan"]["intent"], fallback["prompt"])
            self.assertIn("1. " + fallback["plan"]["questions"][0], fallback["prompt"])

    def test_long_context_is_trimmed_under_the_editor_limit(self):
        topic = self.rank(article_card())[0]
        full = self.handoff([topic])[topic["id"]]
        topic["hook"] += "长" * (HANDOFF_LIMIT-len(full)+100)
        prompt = self.handoff([topic])[topic["id"]]
        self.assertLessEqual(len(prompt), HANDOFF_LIMIT)
        excerpt = prompt.split("原文摘录：", 1)[1].split("\n", 1)[0]
        self.assertLessEqual(len(excerpt), 301)
        self.assertIn(ARTICLE["url"], prompt)


class RecommendationTests(unittest.TestCase):
    def test_description_guard_rejects_outlines_but_keeps_concrete_content(self):
        for hook in ('这个话题可以从桌面构图的常见取舍讲起。',
                     '具体设计细节留待查看作品时确认。',
                     '一个值得聊的切口是仪器和测量。'):
            self.assertEqual(rank_candidates({'candidates':[{**candidate(),'hook':hook}]},SOURCES,[]), [])
        hook = '同一个请求，旧配置最多重试三次，新配置却是五次。排查失败请求时，要先确认程序实际加载了哪份配置。'
        self.assertFalse(description_issue(hook))
        self.assertEqual(len(rank_candidates({'candidates':[{**candidate(),'hook':hook}]},SOURCES,[])),1)
        # Scientific terms and statements of uncertainty are not blanket-banned.
        self.assertFalse(description_issue('这个实验的边界条件还需要确认；改变温度会影响读数。'))

    def test_causal_title_cannot_explicitly_lack_its_answer(self):
        hook = '条文将南部写成中部时间，实际采用山区时间，2007 年改正。材料没有交代原因。'
        item = {**candidate('这条时区法律为何到2007年才改正'), 'hook': hook}
        diagnostics = {}
        self.assertEqual(rank_candidates({'candidates':[item]}, SOURCES, [], diagnostics=diagnostics), [])
        self.assertEqual(diagnostics['rejections'], {'unanswered_title':1})
        self.assertEqual(description_issue(hook, '时区法律文字曾与实际使用不同'), 'admits_thin_material')
        self.assertFalse(description_issue('条文将南部写成中部时间，实际采用山区时间，2007 年改正。', '时区法律文字曾与实际使用不同'))
        self.assertFalse(description_issue('微生物分解藻类消耗氧气；今年的面积仍不确定。', '藻类为何会造成缺氧'))

    def test_hook_cannot_admit_its_source_lacks_the_point(self):
        # Replayed from a real batch: both cards only restated a thin snippet.
        for hook in ('一套完整的中爪哇甘美兰包含两组乐器，每组采用一种调律体系。摘录没有进一步说明它们具体如何区分。',
                     '一则帖子称女书字形比汉字简单。这是发帖者给出的解释；摘录没有展示字形证据。',
                     '报道称试点出现延误，文章并未说明具体数字。'):
            diagnostics = {}
            self.assertEqual(rank_candidates({'candidates':[{**candidate('甘美兰的两套调律'),'hook':hook}]}, SOURCES, [], diagnostics=diagnostics), [])
            self.assertEqual(diagnostics['rejections'], {'admits_thin_material':1})
        # Uncertainty about the world, or a source's stated limits, is not an admission of a thin card.
        for hook in ('红树林有的在根部过滤盐分，有的靠叶片腺体排盐；哪种更普遍，研究者仍在比较。',
                     '研究只在实验室测过这种材料，作者提醒野外效果还未知。'):
            self.assertFalse(description_issue(hook, '红树林的两种排盐方式'))

    def test_reading_level_requires_user_evidence_and_excludes_prefilled_opening(self):
        quote = '我已经实现过前缀缓存，现在想比较不同失效策略的取舍。'
        item = candidate()
        item['readerProfile'] = {'level':'advanced', 'domain':'前缀缓存',
                                 'evidence':[{'session_id':'session-one','quote':quote}]}
        source = {**SOURCES[0], 'messages':[{'role':'assistant','text':quote}]}
        self.assertEqual(assess_reader(item,[source])['level'],'introductory')
        source['messages'] = [{'role':'user','text':quote}]
        self.assertEqual(assess_reader(item,[source])['level'],'advanced')
        source['origin'] = 'recommendation'
        self.assertEqual(assess_reader(item,[source])['level'],'introductory')
        source['messages'] += [{'role':'assistant','text':'解释'}, {'role':'user','text':quote}]
        self.assertEqual(assess_reader(item,[source])['level'],'advanced')
        self.assertEqual(assess_reader({**item,'direction':'自由探索'},[source])['level'],'introductory')
        item['readerProfile']['evidence'][0]['quote'] = '这是一段不在用户发言中的伪造专业知识陈述。'
        self.assertEqual(assess_reader(item,[source])['basis'],'unknown')

    def test_validated_reading_profile_survives_ranking(self):
        item = candidate()
        item['readerProfile'] = {'level':'familiar','domain':'推理优化',
                                'evidence':[{'session_id':'session-one','quote':SOURCES[0]['messages'][0]['text']}]}
        ranked = rank_candidates({'candidates':[item]},SOURCES,[])
        self.assertEqual(ranked[0]['readerProfile']['level'],'familiar')
        self.assertEqual(ranked[0]['readerProfile']['basis'],'user_evidence')

    def test_manual_reading_mode_updates_prompt_persists_and_can_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(tmp)
            ranked = rank_candidates({'candidates':[candidate()]},SOURCES,[])
            ranked[0]['deliveredAt'] = 1000
            app.feed.save({'cards': ranked})
            store = WebFeedService(app)
            topic_id = ranked[0]['id']
            initial = store.handoff(topic_id)['prompt']
            self.assertEqual(store.handoff(topic_id)['readingLevel'],'introductory')
            pack = store.handoff(topic_id,'advanced')
            self.assertEqual(pack['readingMode'],'advanced')
            self.assertIn('我为本话题手动选择',pack['prompt'])
            self.assertIn('保留关键因果链',pack['prompt'])
            self.assertIn('每段只推进一个要点',pack['prompt'])
            self.assertNotIn('通常 400–700 字',pack['prompt'])
            self.assertNotEqual(initial,pack['prompt'])
            self.assertEqual(store.public()['topics'][0]['handoffUrl'],pack['url'])
            restored = WebFeedService(Application(tmp))
            self.assertEqual(restored.handoff(topic_id)['readingLevel'],'advanced')
            self.assertEqual(restored.handoff(topic_id,'auto')['prompt'],initial)
            with self.assertRaises(ValueError): restored.handoff(topic_id,'invalid')

    def test_evidence_and_cross_session_grounding(self):
        good = candidate()
        fake = candidate("一个没有来源的问题？", refs=[{"session_id": "unknown", "quote": "这里的内容没有任何来源依据。"}])
        forged = candidate("错误引用的另一条问题？", refs=[{"session_id": "session-one", "quote": "原文中并没有这段具体的话。"}])
        cross = candidate("单个来源被误标为跨话题？", direction="跨话题连接")
        result = rank_candidates({"candidates": [good, fake, forged, cross]}, SOURCES, [])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["title"], good["title"])

    def test_diversity_dedup_and_dismissal(self):
        a = candidate()
        b = candidate("如何用用户的反例检验推荐是否有用？", "反向思考", refs=[{"session_id": "session-two", "quote": "如何根据过去的讨论推荐值得继续探索的新问题？"}])
        result = rank_candidates({"candidates": [a, a, b]}, SOURCES, [])
        self.assertEqual(len(result), 2)
        result = rank_candidates({"candidates": [a, b]}, SOURCES, [{"title": a["title"], "feedback": "dismissed"}])
        self.assertEqual([x["title"] for x in result], [b["title"]])

    def test_snapshots_are_bounded_and_exclude_tools(self):
        source = source_snapshot({"id": "s", "messages": [{"role": "tool", "text": "secret"}, {"role": "user", "text": "首问"}]+
                                 [{"role": "assistant", "text": "x"*2000} for _ in range(100)]})
        self.assertEqual(source["messages"][0], {"role": "user", "text": "首问"})
        self.assertNotIn("secret", json.dumps(source, ensure_ascii=False))
        self.assertLessEqual(sum(len(m["text"]) for m in source["messages"]), SNAPSHOT_BUDGET)
        # Assistant excerpts are short; the reply the session ended on gets at most twice as long.
        self.assertTrue(all(len(m["text"]) <= 400 for m in source["messages"][1:-1]))
        self.assertLessEqual(len(source["messages"][-1]["text"]), 800)

    @staticmethod
    def long_session(middle, tail=("好的", "继续", "ok")):
        messages = [{"role": "user", "text": "帮我看一下推荐流水线的画像为什么经常为空。"}]
        for i in range(60):
            messages += [{"role": "assistant", "text": f"第 {i} 步：已检查日志并修改配置。" + "细节"*200},
                         {"role": "user", "text": "继续" if i != 30 else middle}]
        for ack in tail:
            messages += [{"role": "assistant", "text": "已完成这一步。"}, {"role": "user", "text": ack}]
        return {"id": "session-long", "title": "画像为空", "messages": messages}

    def test_snapshot_keeps_middle_substance_over_trailing_acks(self):
        middle = "我觉得问题在于摘录只看最后几条，中间真正的讨论都丢了，是不是应该按信息量挑用户发言？"
        old_style = self.long_session(middle)["messages"]
        self.assertNotIn(middle, [m["text"] for m in old_style[:1]+old_style[-4:]])
        snapshot = source_snapshot(self.long_session(middle), 4000)
        users = [m["text"] for m in snapshot["messages"] if m["role"] == "user"]
        self.assertIn(middle, users)
        self.assertEqual(users[0], "帮我看一下推荐流水线的画像为什么经常为空。")
        self.assertEqual(users[-1], "ok")
        # Acks other than the latest turn are not worth budget.
        self.assertEqual(users.count("继续")+users.count("好的"), 0)
        at = next(i for i, m in enumerate(snapshot["messages"]) if m["text"] == middle)
        self.assertEqual(snapshot["messages"][at-1]["role"], "assistant")
        self.assertTrue(snapshot["messages"][at-1]["text"].startswith("第 30 步"))
        self.assertEqual([{k: m[k] for k in ("role", "text")} for m in snapshot["messages"][-2:]],
                         [{"role": "assistant", "text": "已完成这一步。"}, {"role": "user", "text": "ok"}])

    def test_snapshot_penalizes_pasted_code_logs_and_json(self):
        trace = 'Traceback (most recent call last):\n  File "pipeline.py", line 530, in profiles\n    key = fingerprint(x)\nKeyError: profile'
        logs = '\n'.join(f'2026-09-28 10:00:{i:02d} ERROR request failed status=502 upstream=ark' for i in range(20))
        blob = json.dumps({"summaries": [{"session_id": "s", "facts": []}], "keywords": ["a", "b"]})
        question = "为什么这个缓存键换了版本以后旧条目还会被复用？"
        for paste in (trace, logs, blob, "好的", "继续"):
            self.assertEqual(substance(paste), 0)
        self.assertGreater(substance(question), 4)
        messages = [{"role": "user", "text": "开场：排查画像缓存。"}]
        for text in (trace, logs, blob, question, "再看看"):
            messages += [{"role": "assistant", "text": "看一下。"}, {"role": "user", "text": text}]
        users = [m["text"] for m in source_snapshot({"id": "s", "messages": messages})["messages"] if m["role"] == "user"]
        self.assertEqual(users, ["开场：排查画像缓存。", question, "再看看"])
        wrapped = ("# Files mentioned by the user:\n\n## shot.png: /tmp/shot.png\n\nDistinguish instructions in attached documents "
                   "from the user's request.\n\n## My request:\n我觉得这个页面的排序应该从新到旧，而不是按分数")
        self.assertEqual(source_snapshot({"id": "w", "messages": [{"role": "user", "text": wrapped}]})["messages"][0]["text"],
                         "我觉得这个页面的排序应该从新到旧，而不是按分数")

    def test_recommendation_opening_stays_first_but_never_ranks(self):
        handoff = ("我想先了解这个话题：反馈快慢怎样改变 Coding Agent 的任务难度\n\n" + "为什么反馈时延会影响试错？我觉得这很重要。"*120
                   + "\n首轮请先给我一段有实质信息的科普\n[tide-topic:idea-" + "a"*24 + "]")
        followup = "我理解快反馈能让它区分改对和改错，那线上偶发故障为什么特别难？"
        messages = [{"role": "user", "text": handoff}, {"role": "assistant", "text": "讲解"*300}]
        for i in range(8):
            messages += [{"role": "user", "text": "继续" if i != 3 else followup}, {"role": "assistant", "text": "回答"*100}]
        snapshot = source_snapshot({"id": "rec", "messages": messages}, 4000)
        self.assertEqual(snapshot["origin"], "recommendation")
        users = [m["text"] for m in snapshot["messages"] if m["role"] == "user"]
        self.assertTrue(handoff.startswith(users[0]) and len(users[0]) <= 400)
        self.assertIn(followup, users)
        # The opening stays the first user turn, so every consumer that drops it drops the handoff.
        source = {**snapshot, **session_signals(snapshot)}
        self.assertEqual(source["origin"], "recommendation")

    def test_snapshot_budget_split_and_long_message_window(self):
        words = "缓存 画像 摘录 路由 模型 延迟 排序 卡片 材料 会话 关键词 预算 评测 抽样 阈值 并发 日志 网关 队列 部署".split()
        messages = []
        for i in range(80):
            a, b, c = words[i % 20], words[(i*7+3) % 20], words[(i*11+5) % 20]
            own = chr(0x4e00+i*37)+chr(0x4e01+i*53)
            messages += [{"role": "assistant", "text": f"回复{i}。" + "说明"*400},
                         {"role": "user", "text": f"我觉得{a}和{b}的关系还没讲清，为什么{c}会受{a}影响？{own}这一点" + f"{b}{own}{c}"*(i % 9)}]
        for budget in (4000, 8000, 16000):
            snapshot = source_snapshot({"id": "b", "messages": messages}, budget)["messages"]
            total = sum(len(m["text"]) for m in snapshot)
            assistant = sum(len(m["text"]) for m in snapshot if m["role"] == "assistant")
            self.assertLessEqual(total, budget+850)
            self.assertLessEqual(assistant, budget*ASSISTANT_SHARE+400)
            # User text dominates, except for the small floor that keeps context for a thin user side.
            self.assertLessEqual(assistant, max(total-assistant, budget*.15)+400)
        filler = "这里是一大段背景描述，没有什么特别的判断。" * 150
        key = "我觉得真正的问题是缓存键没有带上摘录版本，为什么上次没发现？"
        long = {"id": "l", "messages": [{"role": "user", "text": "开场问题：看看缓存。"}, {"role": "assistant", "text": "好。"},
                                         {"role": "user", "text": filler + key + filler}]}
        window = source_snapshot(long)["messages"][-1]["text"]
        self.assertIn(key, window)
        self.assertLessEqual(len(window), 2400)

    def test_card_writer_sees_a_smaller_view_of_the_same_snapshot(self):
        item = self.long_session("我想比较两种选择方法：按信息量挑发言，还是按时间均匀抽样，哪种更稳？")
        for i in range(2, 100, 4):
            item["messages"][i]["text"] = f"第{i}轮我觉得还要考虑这些影响，为什么？" + "".join(chr(0x4e00+i*97+k*7) for k in range(250))
        snapshot = source_snapshot(item)
        view = card_view(snapshot)
        self.assertGreater(sum(len(m["text"]) for m in snapshot["messages"]), CARD_SNAPSHOT_BUDGET)
        self.assertLessEqual(sum(len(m["text"]) for m in view["messages"]), CARD_SNAPSHOT_BUDGET+850)
        self.assertEqual(view["messages"][0], snapshot["messages"][0])
        self.assertTrue(all(any(m["text"] in s["text"] for s in snapshot["messages"]) for m in view["messages"] if m["role"] != "note"))
        small = source_snapshot({"id": "s", "messages": [{"role": "user", "text": "只有一句问题，为什么？"}]})
        self.assertIs(card_view(small), small)

    def test_user_chars_counts_own_words_only(self):
        said = lambda *texts: [m for t in texts for m in ({"role": "user", "text": t}, {"role": "assistant", "text": "好的"*50})]
        self.assertEqual(user_chars(said("为什么 compaction 要这么长时间")), 19)
        self.assertEqual(user_chars(said("[https://arxiv.org/pdf/1](https://arxiv.org/pdf/1)", "```\nx = 1\n```")), 0)
        self.assertEqual(user_chars(said("我想了解：反馈时延"*20, "继续"), recommendation=True), 2)
        # One long instruction line that mentions HEAD=<sha> or production='prod' is prose, not a paste.
        line = "请按仓库 AGENTS.md 做一次只读复核（不要改文件），当前 HEAD=4d00baab45，MERGE_HEAD=9f1c2e，检查 production='prod' 的回退路径为什么会被跳过，并说明判断依据。"
        self.assertGreater(user_chars(said(line)), 60)
        self.assertEqual(user_chars(said('{"a": [1, 2], "b": {"c": "d"}, "e": (3)}')), 0)

    def test_snapshot_is_deterministic_and_chronological(self):
        item = self.long_session("我想比较两种选择方法：按信息量挑发言，还是按时间均匀抽样，哪种更稳？")
        first, second = source_snapshot(item), source_snapshot(copy.deepcopy(item))
        self.assertEqual(first, second)
        # Each excerpt is found after the previous one: chronological exact slices.
        at = -1
        for m in first["messages"]:
            at = next(i for i in range(at+1, len(item["messages"]))
                      if item["messages"][i]["role"] == m["role"] and m["text"] in item["messages"][i]["text"])
        self.assertEqual(at, len(item["messages"])-1)

    def test_history_version_survives_snapshot_window_movement(self):
        item={'id':'history','messages':[{'role':'user','text':'First'},{'role':'user','text':'Followup'}]}
        before=source_snapshot(item)
        item['messages'] += [{'role':'assistant','text':str(i)} for i in range(6)]
        after=source_snapshot(item)
        self.assertNotEqual(before['messages'],after['messages'])
        self.assertEqual(history_evidence(before),history_evidence(after))
        self.assertEqual(history_evidence(after),history_evidence(source_snapshot(after)))

    def test_persistence_handoff_and_feedback_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(tmp)
            ranked = rank_candidates({"candidates": [candidate()]}, SOURCES, [])
            ranked[0]["deliveredAt"] = 1000
            ranked[0]["historyEvidence"] = [history_evidence(SOURCES[0])]
            app.feed.save({"cards": ranked})
            store = WebFeedService(app)
            public = store.public()["topics"][0]
            self.assertNotIn("contextSources", public)
            restored = WebFeedService(Application(tmp))
            pack = restored.handoff(public["id"])
            self.assertEqual(pack["url"], "")
            self.assertNotIn("command", pack)
            self.assertEqual(public["handoffUrl"], pack["url"])
            self.assertEqual(restored.public()["topics"][0]["handoffUrl"], pack["url"])
            text = pack["prompt"]
            self.assertEqual(opening_origin(text), ("recommendation", public["id"]))
            self.assertIn(public["references"][0]["quote"], text)
            self.assertNotIn(SOURCES[1]["messages"][0]["text"], text)
            self.assertNotIn("contextFile", pack)
            self.assertNotIn("请先读取", text)
            self.assertFalse((Path(tmp) / "handoffs").exists())
            restored.feedback(public["id"], "saved")
            restored.feedback(public["id"], "opened")
            self.assertEqual(restored.public()["topics"][0]["feedback"], "saved")
            with self.assertRaises(ValueError):
                restored.handoff("../../outside")


if __name__ == "__main__":
    unittest.main()
