import os
import subprocess
import sys
import tempfile
import unittest
from tide.app.application import Application

class EnglishTerminalTests(unittest.TestCase):
    def test_canonical_errors_have_chinese_presentation_without_rewriting_content(self):
        from tide.core.settings import SettingsStore
        from tide.app.localization import diagnostics, text
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError) as failure:
                SettingsStore(root).set('defaults.count', 0)
            canonical=str(failure.exception)
            self.assertNotRegex(canonical,'[\u3400-\u9fff]')
            self.assertRegex(diagnostics({'error':canonical},'zh-CN')['error'],'[\u3400-\u9fff]')
        self.assertEqual(text('First card ready','zh-CN'),'First card ready')
        content={'cards':[{'title':'First card ready','presentation':'原文保持不变'}]}
        self.assertEqual(diagnostics(content,'zh-CN'),content)
        from tide.app.skill_display import display_result
        result=display_result({'requestId':'fixture','language':'zh-CN','cards':[],
            'refill':{'status':'failed','error':canonical}})
        self.assertNotIn(canonical,result['display'])
        self.assertIn(diagnostics({'error':canonical},'zh-CN')['error'],result['display'])

    def test_dynamic_messages_translate_as_a_whole_and_preserve_parameters(self):
        from tide.app.localization import text
        english='Screening 12 new public articles; results will be cached.'
        chinese='正在筛选公开材料中的具体知识（12 篇新材料，结果会缓存）…'
        self.assertEqual(text(english,'zh-CN'),chinese)
        self.assertEqual(text(chinese,'en'),english)
        error='Missing environment variable: TIDE_SAMPLE_KEY. Set this environment variable in the terminal that starts Tide, then restart.'
        self.assertEqual(text(error,'zh-CN'),'未检测到 TIDE_SAMPLE_KEY。请在启动 Tide 的终端设置此环境变量后重启。')
        self.assertEqual(text('Model API returned HTTP 400: First card ready.','zh-CN'),
                         '模型 API 返回 HTTP 400：First card ready。')

    def run_cli(self, root, *args):
        return subprocess.run([sys.executable,'cli.py','--data-dir',root,*args],capture_output=True,text=True,
                              env={**os.environ,'LANG':'zh_CN.UTF-8','LC_ALL':'zh_CN.UTF-8'},timeout=10)

    def test_chinese_preferences_do_not_change_help_errors_or_empty_status(self):
        with tempfile.TemporaryDirectory() as root:
            app=Application(root);app.settings.set('defaults.language','zh-CN')
            for args in [('--help',),('show','--help'),('feedback','--help'),('--port','70000'),('get','invalid'),('show','--no-refill','--format','display')]:
                result=self.run_cli(root,*args)
                self.assertNotRegex(result.stdout+result.stderr,'[\u3400-\u9fff]',args)
            self.assertEqual(app.settings.get()['defaults']['language'],'zh-CN')

    def test_language_argument_controls_cards_not_help(self):
        from tide.app.cli_locale import preferred
        self.assertEqual(preferred(['show','--language','zh-CN']),'en')

    def test_chat_host_empty_status_uses_selected_language(self):
        import json
        with tempfile.TemporaryDirectory() as root:
            result=self.run_cli(root,'show','--no-refill','--format','display','--language','zh-CN','--localized-status')
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('当前没有',json.loads(result.stdout)['display'])

    def test_running_progress_is_not_reported_as_failure(self):
        from tide.app.localization import diagnostics
        result = diagnostics({'status':'running','message':'正在筛选公开材料中的具体知识（40 篇新材料，结果会缓存）…'},'en')
        self.assertEqual(result['message'],'Screening 40 new public articles; results will be cached.')
        self.assertEqual(diagnostics({'message':'未知的新进度提示'},'en')['message'],
                         'Background preparation is in progress.')
        self.assertIn('could not be completed', diagnostics({'error':'未知错误'},'en')['error'])

        self.assertNotIn('request could not', diagnostics({'warnings':['部分本机会话未能读取，已跳过']},'en')['warnings'][0])

    def test_budget_exhaustion_keeps_actionable_english_reason(self):
        from tide.app.localization import diagnostics
        result=diagnostics({'error':'已达到今天的生成批次上限，缓存仍可浏览；可在设置中调整。'},'en')['error']
        self.assertIn('batch limit',result);self.assertIn('Cached cards',result);self.assertIn('Settings',result)
        self.assertNotIn('could not be completed',result)
