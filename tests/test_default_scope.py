import tempfile
import unittest
from pathlib import Path
from tide.app.application import Application
from tide.core.settings import validate_settings

class DefaultScopeTests(unittest.TestCase):
    def test_default_stock_is_shared_across_working_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Application(Path(tmp))
            self.assertEqual(app.request({})['history'],'all')
            a=app.request({'project':'/tmp/one','history':'all'})
            b=app.request({'project':'/tmp/two','history':'all'})
            self.assertEqual(app.feed.scope(a),app.feed.scope(b))
            self.assertEqual(app.request({'project':'/tmp/one'})['history'],'project')
            self.assertNotEqual(app.feed.scope(app.request({'project':'/tmp/one'})), app.feed.scope(app.request({'project':'/tmp/two'})))

    def test_legacy_empty_project_migrates_but_explicit_scopes_remain(self):
        self.assertEqual(validate_settings({'defaults':{'history':'project','project':''}})['defaults']['history'],'all')
        for history,project in [('project','/tmp/specific'),('off','')]:
            self.assertEqual(validate_settings({'defaults':{'history':history,'project':project}})['defaults']['history'],history)
