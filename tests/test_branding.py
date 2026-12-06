import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tide.core.settings import data_directory, DEFAULTS


class BrandingTests(unittest.TestCase):
    def test_tide_data_override_and_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with patch.dict(os.environ, {}, clear=True), patch('pathlib.Path.home', return_value=root):
                self.assertEqual(data_directory(), root/'.local/share/tide')
                with patch.dict(os.environ, {'TIDE_DATA_DIR':str(root/'configured')}):
                    self.assertEqual(data_directory(), root/'configured')
        self.assertEqual(DEFAULTS['keyEnv'], 'TIDE_API_KEY')

    def test_tide_launcher_package_and_manifest(self):
        import importlib.util
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location('installer', root/'scripts/install_skill.py')
        installer = importlib.util.module_from_spec(spec); spec.loader.exec_module(installer)
        self.assertEqual([name for name in installer.RESOURCES if name.startswith('scripts/')], ['scripts/tide.py'])
        self.assertEqual(installer.MARKER, '.tide-install.json')
        with patch.dict(os.environ, {'CODEX_HOME':'/tmp/brand-test'}):
            self.assertEqual(installer.default_destination(), Path('/tmp/brand-test/skills/tide'))
        self.assertEqual([p.name for p in (root/'src').iterdir() if p.is_dir() and (p/'__init__.py').exists()], ['tide'])

    def test_web_and_skill_use_english_tide_brand_only(self):
        root = Path(__file__).resolve().parents[1]
        legacy_cn_name = '\u77e5\u4e88'
        for folder in (root/'src/tide', root/'skills/tide'):
            for path in folder.rglob('*'):
                if path.is_file() and path.suffix in ('.py', '.js', '.css', '.html', '.json', '.md', '.yaml'):
                    self.assertNotIn(legacy_cn_name, path.read_text(encoding='utf-8'), str(path))

    def test_no_warehouse_jargon_and_no_sidebar_profile_button(self):
        import json
        root = Path(__file__).resolve().parents[1]
        index_html = (root/'src/tide/web/static/index.html').read_text(encoding='utf-8')
        self.assertNotIn('id="profile-button"', index_html)
        self.assertNotIn('我的探索空间', index_html)
        banned = ('补货', '库存', '入库', '已消费', '未消费', '取卡')
        catalog_keys = list(json.loads((root/'src/tide/app/messages-en.json').read_text(encoding='utf-8')).keys())
        for term in banned:
            for key in catalog_keys:
                self.assertNotIn(term, key, f'{term} still in messages-en.json key: {key}')
        for rel in (
            'src/tide/web/static/dashboard.html',
            'src/tide/web/static/dashboard.js',
            'src/tide/web/static/inspirations.js',
            'src/tide/app/skill_cli.py',
            'src/tide/app/skill_display.py',
        ):
            text = (root/rel).read_text(encoding='utf-8')
            for term in banned:
                self.assertNotIn(term, text, f'{term} still in {rel}')
