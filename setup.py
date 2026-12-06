"""Build the explicit portable runtime plus HTTP adapters and Web assets."""
from pathlib import Path
import runpy
import shutil
from setuptools import setup
from setuptools.command.build_py import build_py
ROOT = Path(__file__).resolve().parent
RUNTIME_MODULES = runpy.run_path(str(ROOT/'scripts/install_skill.py'))['RUNTIME_MODULES']
WEB_MODULES = ('web.actions', 'web.__init__', 'web.server', 'web.web_runtime')

class BuildRuntime(build_py):
    def run(self):
        source = Path(self.get_package_dir('tide')).resolve()
        target = Path(self.build_lib)/'tide'
        if target.resolve() == source: raise ValueError('Build output must be separate from the source package.')
        super().run()
        # A package rename must not ship a retired generated package from build/lib.
        for sibling in target.parent.iterdir():
            if sibling != target and sibling.is_dir() and (sibling/'__init__.py').is_file():
                shutil.rmtree(sibling)
        allowed = {Path(*module.split('.')).with_suffix('.py') for module in (*RUNTIME_MODULES, *WEB_MODULES)}
        assets = {path.relative_to(source) for path in source.rglob('*') if path.is_file() and path.suffix in ('.json','.html','.css','.js')}
        for path in target.rglob('*'):
            if path.is_file() and path.suffix in ('.py','.json','.html','.css','.js') and path.relative_to(target) not in allowed | assets:
                path.unlink()
        # Instructions are packaged with the runtime so updates need no checkout.
        for name in ('SKILL.md', 'agents/openai.yaml', 'references/commands.md', 'references/workflows.md'):
            asset = target/'app/skill_assets'/name
            asset.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT/'skills/tide'/name, asset)

    def find_package_modules(self, package, package_dir):
        rows = super().find_package_modules(package, package_dir)
        allowed = {*RUNTIME_MODULES, *WEB_MODULES}
        prefix = package.removeprefix('tide').lstrip('.')
        return [row for row in rows if '.'.join(filter(None, (prefix, row[1]))) in allowed]

if __name__ == '__main__': setup(cmdclass={'build_py': BuildRuntime})
