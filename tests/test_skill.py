import copy
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import time
from pathlib import Path
from unittest.mock import patch

from tide.feed.skill_cache import FeedStore as SkillStore
from tide.sessions.supplied_inputs import context_sources
from tide.core.settings import SettingsStore, write_json
from tide.sessions.session_parser import parse_session
from test_sessions import CODEX, message

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT/'skills'/'tide'/'scripts'/'tide.py'
QUOTE = 'Players communicate by checking boxes, and each player can see the shared board.'
USER = '我想看看两个角色在只能通过棋盘传话时会不会形成共同的规则。'
CONTEXT = {'sessions': [{'title': '棋盘协作', 'messages': [{'role': 'user', 'text': USER}]}]}
MATERIALS = {'materials': [{'title': 'Checkbox experiment', 'source': 'Creator',
                          'url': 'https://example.org/checkbox-experiment', 'text': QUOTE}]}
TASK = {'purpose': 'fun', 'format': 'replay', 'materials': 'sample',
        'deliverable': '一个可逐格回放的本地棋盘通信模拟，明确标注确定性角色。',
        'curiosity': '翻转一格会从哪一步造成误解？', 'firstStep': '先用三条合成消息运行固定编码规则。',
        'steps': ['生成并解码三条合成消息。', '做一个能暂停、重置和逐步回放的页面。'],
        'doneWhen': '可以回放每一步，并看到每轮解码是否匹配。'}


def candidate(batch, title='棋盘上的暗号如何经受一次误传', task=False):
    return {'title': title, 'hook': '两个确定性角色只通过格子传话。翻转一个格子，回放误解开始出现的那一步。',
            'why': '延伸用户对共同规则的探索。', 'direction': '连接新发现', 'category': '趣味实验', 'value': .8,
            'references': [{'session_id': batch['sessions'][0]['id'], 'quote': USER}],
            'externalReferences': [{'web_id': batch['materials'][0]['id'], 'quote': QUOTE}],
            **({'task': copy.deepcopy(TASK)} if task else {})}


class HeadlessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = SkillStore(self.root/'state', self.root/'settings')
        def artifact_model(prompt, schema, stage):
            self.assertIn(stage, ('artifact-value','evidence-support'))
            values = json.loads(prompt.split('\n')[-1])['candidates']
            return {'items': [{'index': c['index'], 'worthMaking' if stage=='artifact-value' else 'supported': True,
                              'reason': 'A concrete artifact for the supplied user request.'} for c in values]}, 'fixture'
        artifact_patch = patch('tide.core.providers.ModelClient.__call__', side_effect=artifact_model)
        self.artifact_model = artifact_patch.start()
        self.addCleanup(artifact_patch.stop)

    def prepare(self, **kwargs):
        return self.store.prepare(self.root, history='off', external='off', context=CONTEXT, materials=MATERIALS, **kwargs)

    def test_publication_keeps_unseen_records_above_former_300_card_limit(self):
        import time
        batch=self.prepare()
        cards=[{'id':'idea-'+f'{i:024x}','title':f'Older independent topic {i}',
                'hook':f'An independent previously accepted subject {i}.','category':str(i),
                'references':[],'externalReferences':[],'createdAt':'2026-10-01T00:00:00Z',
                'validUntil':time.time()+3600,'presentation':f'Older topic {i}'} for i in range(310)]
        self.store.save({'cards':cards})
        value=candidate(batch);value['externalReferences']=[];value['direction']='继续深挖'
        result=self.store.publish(batch['id'],{'candidates':[value]})
        self.assertEqual(len(result['cards']),1,result)
        saved=self.store.cards()
        self.assertEqual(len(saved),311)
        self.assertTrue({c['id'] for c in cards}<={c['id'] for c in saved})

    def test_prepare_and_publish_without_model_network_or_web(self):
        with (patch('tide.core.providers.ModelClient.__call__', side_effect=AssertionError('nested model')),
              patch('tide.sources.discovery.DiscoveryStore.load', side_effect=AssertionError('unexpected network'))):
            batch = self.prepare()
            value=candidate(batch);value['externalReferences']=[];value['direction']='继续深挖'
            out = self.store.publish(batch['id'], {'candidates': [value]})
        [card] = out['cards']
        self.assertNotIn('task', card)
        self.assertEqual(card['externalReferences'], [])
        self.assertEqual(card['references'][0]['quote'], USER)
        self.assertNotIn('推荐理由：', card['presentation'])
        self.assertEqual(card['why'], '')
        self.assertNotIn(card['id'], card['presentation'])
        self.assertEqual(len(self.store.cards()), 1)
        self.assertFalse((self.root/'settings'/'settings.json').exists())

    def test_task_policy_tracks_preparation_not_publish_time(self):
        from tide.recommendation.reading.small_tasks import TASK_POLICY_VERSION
        batch = self.prepare(mode='tasks')
        self.assertEqual(batch['taskPolicyVersion'], TASK_POLICY_VERSION)
        path = self.store.directory/'batches'/(batch['id']+'.json')
        saved = json.loads(path.read_text()); saved.pop('taskPolicyVersion')
        write_json(path, saved)
        [card] = self.store.publish(batch['id'], {'candidates': [candidate(batch, task=True)]})['cards']
        self.assertEqual(card['taskPolicyVersion'], 0)
        # An old prepared batch cannot be relabeled as newly generated after upgrade.
        from tide.feed.skill_cache import FeedStore
        feed = FeedStore(self.store.directory, self.store.settings_directory)
        ready = feed._inventory(feed.state(), card['cacheScope'], __import__('time').time())
        self.assertEqual(ready, [])

    def test_duplicate_title_preserves_the_selected_candidates_metadata(self):
        batch = self.prepare()
        first = candidate(batch)
        second = {**candidate(batch, task=True), 'expiresInHours': 1}
        result = self.store.publish(batch['id'], {'candidates': [first, second]})
        [card] = result['cards']
        self.assertNotIn('task', card)
        self.assertGreater(card['validUntil'], time.time()+86400)

    def test_malformed_optional_model_fields_do_not_abort_sibling_cards(self):
        batch = self.prepare()
        bad = {**candidate(batch), 'references':[{'session_id':{}, 'quote': USER}],
               'externalReferences':[{'web_id':[], 'quote': QUOTE}], 'interestIds':None}
        good = {**candidate(batch, title='A supported sibling recommendation'), 'value':10**400}
        [card] = self.store.publish(batch['id'], {'candidates':[bad, good]})['cards']
        self.assertEqual(card['title'], good['title'])

    def test_nullable_schema_task_is_knowledge_in_learn_and_auto_modes(self):
        for mode in ('learn','auto'):
            self.store=SkillStore(self.root/mode,self.root/'settings')
            batch=self.prepare(mode=mode)
            raw=candidate(batch,title='How a shared board communicates in '+mode)
            raw['task']=None
            result=self.store.publish(batch['id'],{'candidates':[raw]})
            self.assertEqual(len(result['cards']),1,result['rejections'])
            self.assertNotIn('task',result['cards'][0])

    def test_context_artifacts_keep_evidence_and_start_without_execution(self):
        for fmt in ('skill', 'script', 'other'):
            with self.subTest(format=fmt):
                batch = self.prepare(mode='tasks')
                value = candidate(batch, title='会话产物 '+fmt, task=True)
                value['direction'] = '继续深挖'
                value['externalReferences'] = []
                value['task'].update(format=fmt, materials='context')
                [card] = self.store.publish(batch['id'], {'candidates': [value]})['cards']
                self.assertEqual(card['task']['format'], fmt)
                self.assertEqual(card['references'][0]['quote'], USER)
                self.assertIn('使用所引会话内容', card['presentation'])
                self.assertNotIn('使用所引公开材料', card['presentation'])
                start = self.store.start(card['id'])
                self.assertEqual(start['status'], 'ready')
                self.assertEqual(list(Path(start['workspace']).iterdir()), [])
                # Keep the next format case independent of semantic deduplication.
                self.store.save({'cards': []})

    def test_context_materials_require_real_user_evidence(self):
        from tide.recommendation.reading.small_tasks import TASK_POLICY_VERSION, TASK_RULES, validate_task
        from tide.recommendation.quality import editorial
        task = {**TASK, 'format': 'skill', 'materials': 'context'}
        self.assertIsNone(validate_task(task, [], [], []))
        refs = [{'session_id': 's', 'quote': USER}]
        self.assertIsNone(validate_task(task, refs, [],
                         [{'id': 's', 'messages': [{'role': 'assistant', 'text': USER}]}]))
        self.assertIsNotNone(validate_task(task, refs, [],
                            [{'id': 's', 'messages': [{'role': 'user', 'text': USER}]}]))
        # Substantive multi-module builds accept app/tool formats and up to 6 steps under TASK_POLICY_VERSION >= 5.
        self.assertGreaterEqual(TASK_POLICY_VERSION, 5)
        modular = {
            **TASK, 'purpose': 'fun', 'format': 'app', 'materials': 'sample',
            'steps': ['搭建像素画布与角色状态循环', '实现订单节奏与意外事件系统', '加入 WebAudio 音效与手绘反馈', '补齐通关解锁与本地存档', '运行页面交互自检与启动脚本'],
        }
        self.assertIsNotNone(validate_task(modular, [], [], []))
        self.assertIsNotNone(validate_task({**modular, 'format': 'tool'}, [], [], []))
        self.assertIsNone(validate_task({**modular, 'steps': ['s'] * 7}, [], [], []))
        self.assertIn('ANTI-TRIVIALITY', TASK_RULES)
        self.assertIn('ANTI-BOREDOM', TASK_RULES)
        self.assertIn('ANTI-MONOTONY', TASK_RULES)
        self.assertIn('open internet', TASK_RULES)
        self.assertIn('double pendulum', editorial.PROMPT)
        self.assertIn('overtime engineering homework', editorial.PROMPT)
        from tide.recommendation.generation.skill_generation import _TASK_CREATIVE_LENSES, _task_creative_lenses
        seen = set()
        for count in range(len(_TASK_CREATIVE_LENSES)):
            pair = _task_creative_lenses([{'kind': 'task'}] * count)
            self.assertNotEqual(pair[0], pair[1])
            seen.update(pair)
        self.assertEqual(seen, set(_TASK_CREATIVE_LENSES))

    def test_user_role_and_automatic_opening_are_not_invented(self):
        raw = {'sessions': [{'messages': [{'role': 'system', 'text': 'SECRET_SYSTEM'},
                    {'role': 'assistant', 'text': 'SECRET_REASONING', 'channel': 'analysis'},
                    {'role': 'tool', 'text': 'SECRET_TOOL'},
                    {'role': 'user', 'text': '<environment_context>SECRET_ENV</environment_context>'},
                    {'role': 'user', 'text': USER}]}]}
        sources = context_sources(raw)
        text = json.dumps(sources)
        self.assertNotIn('SECRET_SYSTEM', text); self.assertNotIn('SECRET_TOOL', text)
        self.assertNotIn('SECRET_ENV', text)
        # Current-context inputs must distinguish assistant final text from reasoning.
        self.assertNotIn('SECRET_REASONING', text)
        auto = {'sessions': [{'messages': [{'role': 'user', 'text': '自动开场\n[tide-topic:idea-'+'a'*24+']'},
                                          {'role': 'assistant', 'text': USER}]}]}
        batch = self.store.prepare(self.root, history='off', external='off', context=auto, materials=MATERIALS)
        value = candidate(batch, task=True)
        self.assertEqual(self.store.publish(batch['id'], {'candidates': [value]})['cards'], [])

    def test_unknown_quotes_and_links_do_not_get_published(self):
        batch = self.prepare()
        wrong = candidate(batch); wrong['externalReferences'][0]['quote'] = 'These words do not appear in the supplied material.'
        self.assertEqual(self.store.publish(batch['id'], {'candidates': [wrong]})['cards'], [])
        wrong = candidate(batch); wrong['externalReferences'][0]['web_id'] = 'invented-web-id'
        self.assertEqual(self.store.publish(batch['id'], {'candidates': [wrong]})['cards'], [])

    def test_invalid_task_does_not_turn_into_a_knowledge_card(self):
        batch = self.prepare(mode='tasks')
        wrong = candidate(batch, task=True); wrong['task']['steps'] = ['只有一步']
        self.assertEqual(self.store.publish(batch['id'], {'candidates': [wrong]})['cards'], [])
        self.assertEqual(self.store.publish(batch['id'], {'candidates': [candidate(batch)]})['cards'], [])
        batch = self.prepare(mode='learn')
        self.assertEqual(self.store.publish(batch['id'], {'candidates': [candidate(batch, task=True)]})['cards'], [])

    def test_retry_is_idempotent_and_next_batch_does_not_repeat(self):
        batch = self.prepare()
        payload = {'candidates': [candidate(batch, task=True)]}
        first = self.store.publish(batch['id'], payload)
        again = self.store.publish(batch['id'], payload)
        self.assertTrue(again['reused'])
        self.assertEqual(first['cards'], again['cards'])
        self.assertEqual(len(self.store.cards()), 1)
        next_batch = self.prepare()
        self.assertEqual(next_batch['materials'], [])

    def test_postponement_preserves_outcome_and_restart(self):
        batch = self.prepare()
        card = self.store.publish(batch['id'], {'candidates': [candidate(batch, task=True)]})['cards'][0]
        self.store.feedback(card['id'], 'enjoyed')
        self.store.feedback(card['id'], 'later')
        restored = SkillStore(self.root/'state', self.root/'settings')
        self.assertEqual(restored.get(card['id'])['outcome'], 'enjoyed')
        self.assertTrue(restored.get(card['id'])['deferred'])
        self.assertEqual(restored.get(card['id']).get('feedback', ''), '')
        restored.feedback(card['id'], 'resume')
        self.assertFalse(restored.get(card['id'])['deferred'])
        with self.assertRaises(ValueError): restored.feedback(card['id'], 'adopted')

    def test_start_only_prepares_an_isolated_workspace(self):
        batch = self.prepare()
        card = self.store.publish(batch['id'], {'candidates': [candidate(batch, task=True)]})['cards'][0]
        result = self.store.start(card['id'])
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(list(Path(result['workspace']).iterdir()), [])
        self.assertEqual(Path(result['workspace']), self.store.directory/'tasks'/card['id'])
        with self.assertRaises(ValueError): self.store.start('../../another-project')

    def test_project_scope_and_exclusions_reuse_session_collection(self):
        from datetime import datetime, timezone
        own, other = self.root/'project', self.root/'other'
        own.mkdir(); other.mkdir()
        sessions = self.root/'sessions'; sessions.mkdir()
        ids = {}
        for i, cwd in enumerate((own, other)):
            rows = copy.deepcopy(CODEX)
            for row in rows:
                if 'timestamp' in row: row['timestamp'] = datetime.now(timezone.utc).isoformat()
            rows[0]['payload'].update(id='fixture-'+str(i), cwd=str(cwd))
            ids[cwd] = parse_session(io.BytesIO('\n'.join(json.dumps(r) for r in rows).encode()), 'Codex')['id']
            (sessions/(str(i)+'.jsonl')).write_text('\n'.join(json.dumps(r) for r in rows))
        settings = SettingsStore(self.root/'settings')
        settings.update({'sources': ['Codex']})
        batch = self.store.prepare(own, external='off', roots={'Codex': sessions})
        self.assertEqual(len(batch['sessions']), 1)
        self.assertEqual([s['id'] for s in batch['sessions']], [ids[own]])
        expanded = self.store.prepare(own, history='all', external='off', roots={'Codex': sessions},
                                      exclude_session_ids=[ids[own]], session_limit=12)
        self.assertEqual([s['id'] for s in expanded['sessions']], [ids[other]])
        restarted = self.store.prepare(own, history='all', external='off', roots={'Codex': sessions},
                                      exclude_session_ids=list(ids.values()), session_limit=12)
        self.assertEqual({s['id'] for s in restarted['sessions']}, set(ids.values()))
        self.assertTrue(restarted['sessionSelectionRestarted'])
        settings.update({'excludedProjects': [str(own)]})
        restarted = self.store.prepare(own, history='all', external='off', roots={'Codex': sessions},
                                      exclude_session_ids=list(ids.values()), session_limit=12)
        self.assertEqual([s['id'] for s in restarted['sessions']], [ids[other]])
        batch = self.store.prepare(own, external='off', roots={'Codex': sessions})
        self.assertEqual(batch['sessions'], [])
        settings.update({'sources': [], 'excludedProjects': []})
        batch = self.store.prepare(own, history='all', external='off', roots={'Codex': sessions})
        self.assertEqual(batch['sessions'], [])

    def test_cli_errors_and_main_cli_preserve_nonzero_exit(self):
        for entry in ([sys.executable, str(SCRIPT)], [sys.executable, str(ROOT/'cli.py'), 'skill']):
            args = [*entry, '--data-dir', str(self.root/'state'), 'get', '../../invalid']
            result = subprocess.run(args, cwd=self.root, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn('error', json.loads(result.stderr))


class InstallationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(); cls.root = Path(cls.temp.name)
        cls.repo = cls.root/'shared repository with spaces'
        cls.repo.mkdir()
        # A clean source distribution, with deliberately private files to exclude.
        shutil.copytree(ROOT/'src', cls.repo/'src', ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('cli.py', 'skill_cli.py', 'LICENSE'): shutil.copy2(ROOT/name, cls.repo/name)
        shutil.copy2(ROOT/'pyproject.toml', cls.repo/'pyproject.toml')
        shutil.copytree(ROOT/'skills', cls.repo/'skills', ignore=shutil.ignore_patterns('__pycache__'))
        (cls.repo/'scripts').mkdir()
        shutil.copy2(ROOT/'scripts'/'install_skill.py', cls.repo/'scripts'/'install_skill.py')
        (cls.repo/'.local').mkdir(); (cls.repo/'.local'/'secret.txt').write_text('PRIVATE_VALUE')
        (cls.repo/'private_helper.py').write_text('PRIVATE_VALUE = "not an application dependency"')

    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()

    def install(self, dest, *extra):
        return subprocess.run([sys.executable, '-B', str(self.repo/'scripts'/'install_skill.py'), '--dest', str(dest), *extra],
                              cwd=self.root, capture_output=True, text=True)

    def test_portable_install_runs_outside_checkout_after_source_moves(self):
        dest = self.root/'consumer 空格'/'tide'
        result = self.install(dest)
        self.assertEqual(result.returncode, 0, result.stderr)
        names = [p.relative_to(dest).as_posix() for p in dest.rglob('*')]
        self.assertIn('LICENSE', names)
        self.assertFalse(any('.local' in p or 'private_helper' in p or p.endswith('server.py') for p in names))
        moved = self.root/'moved-source'
        self.repo.rename(moved)
        try:
            command = [sys.executable, '-B', str(dest/'scripts'/'tide.py'),
                       '--data-dir', str(self.root/'portable-state'), '--settings-dir', str(self.root/'portable-settings')]
            doctor = subprocess.run([*command, 'doctor'], cwd=self.root, capture_output=True, text=True)
            self.assertEqual(doctor.returncode, 0, doctor.stderr)
            self.assertTrue(json.loads(doctor.stdout)['ok'])
            prepare = subprocess.run([*command, 'prepare', '--history', 'off', '--external', 'off'],
                                     cwd=self.root, capture_output=True, text=True)
            self.assertEqual(prepare.returncode, 0, prepare.stderr)
            self.assertTrue(json.loads(prepare.stdout)['id'].startswith('batch-'))
        finally: moved.rename(self.repo)
        self.assertEqual(self.install(dest, '--check').returncode, 0)

    def test_managed_updates_preserve_local_changes_and_unmanaged_content(self):
        dest = self.root/'updates'/'tide'
        self.assertEqual(self.install(dest).returncode, 0)
        (dest/'SKILL.md').write_text('my local edits')
        (dest/'notes.txt').write_text('keep this')
        self.assertEqual(self.install(dest, '--check').returncode, 1)
        result = self.install(dest, '--update')
        self.assertEqual(result.returncode, 0, result.stderr)
        backup = Path(json.loads(result.stdout)['backup'])
        self.assertEqual((backup/'SKILL.md').read_text(), 'my local edits')
        self.assertEqual((backup/'notes.txt').read_text(), 'keep this')
        self.assertEqual(self.install(dest, '--check').returncode, 0)
        unmanaged = self.root/'another-skill'; unmanaged.mkdir()
        (unmanaged/'SKILL.md').write_text('valuable unrelated skill')
        self.assertEqual(self.install(unmanaged, '--update').returncode, 1)
        self.assertEqual((unmanaged/'SKILL.md').read_text(), 'valuable unrelated skill')


if __name__ == '__main__': unittest.main()
