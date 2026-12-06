import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tide.core.settings import SettingsStore, ConfigConflict


class SharedSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)

    def test_live_read_nested_patch_and_conflict(self):
        web, cli = SettingsStore(self.path), SettingsStore(self.path)
        old = web.get()
        cli.update({'defaults': {'count': 3}})
        self.assertEqual(web.get()['defaults']['count'], 3)
        web.update({'defaults': {'language': 'en'}})
        self.assertEqual(cli.get()['defaults']['count'], 3)
        with self.assertRaises(ConfigConflict):
            web.update({'defaults': {'count': 9}}, old['revision'])
        self.assertEqual(web.get()['defaults']['count'], 3)

    def test_distinct_process_patches_preserve_each_other(self):
        commands = [('defaults.count', '7'), ('defaults.language', 'en'), ('focus', 'astronomy'),
                    ('defaults.topics', '["design"]')]
        def run(pair):
            args = [sys.executable, 'skill_cli.py', '--settings-dir', str(self.path), 'config', 'set', *pair]
            result = subprocess.run(args, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(run, commands))
        saved = SettingsStore(self.path).get()
        self.assertEqual(saved['revision'], 4)
        self.assertEqual(saved['defaults']['count'], 7)
        self.assertEqual(saved['defaults']['language'], 'en')
        self.assertEqual(saved['defaults']['topics'], ['design'])
        self.assertEqual(saved['focus'], 'astronomy')
        self.assertEqual((self.path/'settings.json').stat().st_mode & 0o777, 0o600)

    def test_legacy_settings_and_corruption_do_not_get_overwritten(self):
        path = self.path/'settings.json'
        path.write_text('{"sources":["Codex"],"focus":"history"}')
        store = SettingsStore(self.path)
        self.assertEqual(store.get()['defaults']['count'], 5)
        store.set('defaults.count', 2)
        self.assertEqual(store.get()['focus'], 'history')
        path.write_text('corrupt')
        with self.assertRaises(ValueError): store.set('defaults.count', 4)
        self.assertEqual(path.read_text(), 'corrupt')

    def test_refill_target_is_positive_without_a_count_ceiling(self):
        store=SettingsStore(self.path)
        self.assertEqual(store.get()['generation']['stockTarget'],100)
        for target in (48,120,10000):
            store.set('generation.stockTarget',target)
            self.assertEqual(SettingsStore(self.path).get()['generation']['stockTarget'],target)
        for invalid in (0,-1,True,96.5,'unlimited',None):
            with self.subTest(value=invalid),self.assertRaises(ValueError):
                store.set('generation.stockTarget',invalid)
        result=subprocess.run([sys.executable,'skill_cli.py','--settings-dir',str(self.path),'profile','standard'],
                              capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['generation']['stockTarget'],100)

    def test_invalid_and_readonly_settings_are_rejected(self):
        store = SettingsStore(self.path)
        for key, value in [('defaults.count',True),('defaults.types',['invalid']),('defaults.language','xx'),
                           ('defaults.topics','not a list'),('defaults.fake',1),('revision',999)]:
            with self.subTest(key=key), self.assertRaises(ValueError): store.set(key,value)
        self.assertFalse((self.path/'settings.json').exists())

if __name__ == '__main__': unittest.main()
