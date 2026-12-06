"""Registry launchers bootstrap once and never downgrade a newer shared core."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

MODULE = runpy.run_path(str(Path(__file__).resolve().parents[1]/'scripts/registry_skill.py'))


@unittest.skipIf(os.name == 'nt', 'POSIX launcher; Windows requires a real host check')
class RegistryLauncherTests(unittest.TestCase):
    def test_first_use_and_version_reuse(self):
        for version, managed, should_install in (('', True, True), ('0.16.3', True, True), ('0.17.0', True, False), ('0.18.0', True, False), ('1.0.0', True, False), ('0.17.0', False, True)):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)/'path with spaces'; root.mkdir()
                skill = root/'tide'; scripts = skill/'scripts'; package = scripts/'package'; package.mkdir(parents=True)
                launcher = scripts/'tide.sh'; launcher.write_text(MODULE['POSIX'].replace('@VERSION@','0.17.0'))
                command = root/'command'
                command.write_text('#!/bin/sh\nif [ "$1" = --version ]; then printf "tide %s\\n" "$TEST_VERSION"; exit 0; fi\n'
                                   'if [ "$1" = _register-skill ]; then printf "%s" "$2" > "$TEST_ROOT/registered"; test "$TEST_MANAGED" = yes; exit $?; fi\n'
                                   'printf "shared runtime\\n"\n')
                command.chmod(0o755)
                (package/'install.sh').write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$TEST_ROOT/bootstrapped"\nprintf "%s" "$2" > "$TEST_ROOT/registered"\n')
                env = {**os.environ,'TIDE_COMMAND':str(command),'TEST_VERSION':version,'TEST_ROOT':str(root),'TEST_MANAGED':'yes' if managed else 'no'}
                result = subprocess.run(['sh',str(launcher),'doctor','--runtime-only'],capture_output=True,text=True,env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, 'shared runtime\n')
                self.assertEqual((root/'bootstrapped').exists(), should_install)
                self.assertEqual(Path((root/'registered').read_text()).resolve(), skill.resolve())
                if should_install:
                    self.assertEqual((root/'bootstrapped').read_text().splitlines()[0], '--external-skill')

    def test_manifest_fast_path_execs_python_directly_without_extra_subprocesses(self):
        for version, registered, should_fast in (('0.17.0', True, True), ('0.18.30', True, True), ('1.0.0', True, True), ('0.16.9', True, False), ('0.17.0', False, False)):
            with self.subTest(version=version, registered=registered), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)/'home with spaces'
                install_root = home/'.local/share/tide-install'
                bin_dir = home/'.local/bin'
                py_dir = install_root/'current/bin'
                real_skill = home/'real skills/tide'
                (real_skill/'scripts/package').mkdir(parents=True)
                bin_dir.mkdir(parents=True)
                py_dir.mkdir(parents=True)
                link_skill = home/'linked-tide'
                link_skill.symlink_to(real_skill)
                launcher = link_skill/'scripts/tide.sh'
                launcher.write_text(MODULE['POSIX'].replace('@VERSION@', '0.17.0'))
                fast_py = py_dir/'python'
                fast_py.write_text('#!/bin/sh\nprintf "fast:%s\\n" "$*"\n')
                fast_py.chmod(0o755)
                tide_cmd = bin_dir/'tide'
                tide_cmd.write_text('#!/bin/sh\nprintf "slow-wrapper-called" > "$HOME/slow_called"\n'
                                    'if [ "$1" = --version ]; then printf "tide %s\\n" "$TEST_VERSION"; exit 0; fi\n'
                                    'if [ "$1" = _register-skill ]; then test "$TEST_REGISTERED" = yes; exit $?; fi\n'
                                    'printf "slow:%s\\n" "$*"\n')
                tide_cmd.chmod(0o755)
                (real_skill/'scripts/package/install.sh').write_text('#!/bin/sh\nprintf "installed" > "$HOME/bootstrapped"\n')
                manifest = {
                    'name': 'tide',
                    'formatVersion': 1,
                    'version': version,
                    'python': str(fast_py),
                    'command': str(tide_cmd),
                    'skills': [],
                    'externalSkills': [str(real_skill.resolve())] if registered else [],
                }
                (install_root/'install.json').write_text(json.dumps(manifest, indent=2)+'\n')
                env = {k: v for k, v in os.environ.items() if k not in ('TIDE_COMMAND', 'TIDE_INSTALL_ROOT')}
                env.update(HOME=str(home), TEST_VERSION=version, TEST_REGISTERED='yes' if registered else 'no')
                result = subprocess.run(['sh', str(launcher), 'show', '--agent', 'trae'], capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                if should_fast:
                    self.assertEqual(result.stdout, 'fast:-B -m tide.skill_cli show --agent trae\n')
                    self.assertFalse((home/'slow_called').exists())
                    self.assertFalse((home/'bootstrapped').exists())
                else:
                    self.assertTrue((home/'slow_called').exists())
                    self.assertTrue((home/'bootstrapped').exists())

    def test_register_external_skill_fast_returns_and_tolerates_busy_lock_when_managed(self):
        import fcntl
        from tide.app import installation
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/'tide-install'
            skill_a = Path(tmp)/'skills-a/tide'; skill_a.mkdir(parents=True)
            skill_b = Path(tmp)/'skills-b/tide'; skill_b.mkdir(parents=True)
            (root/'current').mkdir(parents=True)
            manifest = {
                'name': 'tide', 'formatVersion': 1, 'version': '0.18.54',
                'python': str(root/'current/bin/python'), 'command': str(Path(tmp)/'bin/tide'),
                'skills': [], 'externalSkills': [str(skill_a.resolve())],
            }
            (root/'install.json').write_text(json.dumps(manifest, indent=2)+'\n')
            old_env = os.environ.get('TIDE_INSTALL_ROOT')
            os.environ['TIDE_INSTALL_ROOT'] = str(root)
            try:
                with (root/'install.lock').open('a+b') as held:
                    held.write(b'0'); held.flush(); held.seek(0)
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    # Already-registered skill returns 0 without acquiring lock.
                    self.assertEqual(installation.register_external_skill(skill_a), 0)
                    # Unregistered skill while managed install is busy returns 0 rather than triggering reinstall.
                    self.assertEqual(installation.register_external_skill(skill_b), 0)
            finally:
                if old_env is None: os.environ.pop('TIDE_INSTALL_ROOT', None)
                else: os.environ['TIDE_INSTALL_ROOT'] = old_env


if __name__ == '__main__': unittest.main()
