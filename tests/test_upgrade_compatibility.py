"""Upgrades preserve configured data and recognize installed pre-rename skills."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tide.core.settings import data_directory, SettingsStore, write_json

class UpgradeCompatibilityTests(unittest.TestCase):
    def test_default_retains_configured_old_directory(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'HOME':tmp}, clear=True):
            old=Path(tmp)/'.local/share/zhigeng';new=Path(tmp)/'.local/share/tide'
            write_json(old/'settings.json', {'sources':[], 'offeredSources':['Codex','Claude Code','Cursor'], 'external':False})
            (new/'releases').mkdir(parents=True)
            self.assertEqual(data_directory(),old.resolve())
            self.assertEqual(SettingsStore(data_directory()).get()['sources'],[])
            write_json(new/'skill/skill-history.json', {'cards':[], 'unifiedVersion':1})
            self.assertEqual(data_directory(),old.resolve())
            with patch.dict(os.environ, {'TIDE_DATA_DIR':str(new)}):
                self.assertEqual(data_directory(),new.resolve())
            write_json(new/'settings.json', {'sources':['Cursor']})
            self.assertEqual(data_directory(),new.resolve())

    def test_old_installer_manifest_is_recognized(self):
        script=Path(__file__).resolve().parents[1]/'scripts/install_skill.py'
        spec=importlib.util.spec_from_file_location('installer',script)
        installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)
        with tempfile.TemporaryDirectory() as tmp:
            destination=Path(tmp)
            write_json(destination/'.zhigeng-install.json', {'name':'tide','formatVersion':1,'files':{}})
            manifest,changed=installer.check(destination)
            self.assertEqual(manifest['name'],'tide');self.assertEqual(changed,[])
