"""Distribution source selection excludes personal Python helpers and tests."""
import tempfile
import unittest
import runpy
from pathlib import Path
from setuptools import Distribution


class PackagingTests(unittest.TestCase):
    def test_build_uses_shared_allowlist_and_excludes_unmanaged_modules(self):
        module=runpy.run_path(str(Path(__file__).resolve().parents[1]/'setup.py'))
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';source.mkdir();out=root/'build'
            names=(*module['RUNTIME_MODULES'],*module['WEB_MODULES'],'test_private','personal_helper')
            for name in names:
                path = source/Path(*name.split('.')).with_suffix('.py')
                path.parent.mkdir(parents=True, exist_ok=True); path.write_text('# distributed source\n')
            (source/'.local').mkdir();(source/'.local/private.py').write_text('PRIVATE_DATA')
            packages = sorted({'tide', *('tide.'+name.removesuffix('.__init__') for name in names if name.endswith('.__init__'))})
            dist=Distribution({'packages':packages,'package_dir':{'tide':str(source)}})
            dist.script_name=str(Path(__file__).resolve().parents[1]/'setup.py')
            (out/'tide').mkdir(parents=True)
            (out/'tide/test_stale.py').write_text('# stale generated output\n')
            (out/'tide/personal_helper.py').write_text('# stale unmanaged module\n')
            retired = out/'retired_package'
            retired.mkdir(); (retired/'__init__.py').write_text('# obsolete build output\n')
            build=module['BuildRuntime'](dist);build.ensure_finalized();build.build_lib=str(out);build.run()
            actual={'.'.join(p.relative_to(out/'tide').with_suffix('').parts) for p in (out/'tide').rglob('*.py')}
            self.assertEqual(actual,{*module['RUNTIME_MODULES'],*module['WEB_MODULES']})
            self.assertFalse((out/'tide/.local').exists())
            self.assertFalse(retired.exists())
