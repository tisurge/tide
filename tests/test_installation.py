"""Installation boundaries: preserve user state, activate together, and recover."""
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tide.app import installation as installer


class UnifiedInstallationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='tide-install-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_new_bundle_overrides_previous_pinned_source(self):
        bundle = self.root/'new release'; bundle.mkdir()
        wheel = bundle/'tide_local-9.0.0-py3-none-any.whl'; wheel.touch()
        previous = {'source':'/old/version.whl'}
        self.assertEqual(installer.source_value(None, bundle, previous), str(wheel.resolve()))
        self.assertEqual(installer.source_value(None, None, previous), previous['source'])
        self.assertEqual(installer.source_value('https://example.org/latest.whl', bundle, previous), 'https://example.org/latest.whl')

    def test_registry_overlay_selects_newest_wheel_numerically(self):
        bundle = self.root/'overlay'; bundle.mkdir()
        for version in ('0.18.3','0.18.9','0.18.10'):
            (bundle/('tide_local-'+version+'-py3-none-any.whl')).touch()
        previous = {'source':str(bundle/'tide_local-0.18.3-py3-none-any.whl')}
        expected = str((bundle/'tide_local-0.18.10-py3-none-any.whl').resolve())
        self.assertEqual(installer.source_value(None,bundle,previous),expected)
        self.assertEqual(installer.source_value(None,None,{**previous,'bundle':str(bundle)}),expected)
        (bundle/'tide_local-0.18.10-py2-none-any.whl').touch()
        with self.assertRaisesRegex(ValueError,'Multiple wheels'):
            installer.source_value(None,bundle,previous)

    def test_update_uses_private_uv_storage_without_mutating_parent_environment(self):
        with patch.dict(os.environ, {'UV_CACHE_DIR':'/denied/cache', 'UV_PYTHON_INSTALL_DIR':'/denied/python'}):
            env = installer.uv_environment(self.root)
            self.assertEqual(env['UV_CACHE_DIR'], str(self.root/'cache/uv'))
            self.assertEqual(env['UV_PYTHON_INSTALL_DIR'], str(self.root/'python'))
            self.assertEqual(os.environ['UV_CACHE_DIR'], '/denied/cache')
            self.assertEqual(os.environ['UV_PYTHON_INSTALL_DIR'], '/denied/python')

    def test_trae_desktop_and_cli_installation_roots_are_independent(self):
        for client in ('.trae', '.trae-cn'):
            (self.root/client).mkdir()
        with patch.object(Path, 'home', return_value=self.root), \
                patch.dict(os.environ, {'TRAE_HOME':str(self.root/'cli-resources'),
                                        'TRAECLI_HOME':str(self.root/'cli-sessions')}, clear=True), \
                patch.object(installer.shutil, 'which', return_value=None):
            paths = installer.default_skills()
        self.assertEqual(set(paths), {self.root/'.agents/skills/tide',
                                     self.root/'cli-resources/skills/tide',
                                     self.root/'.trae/skills/tide',
                                     self.root/'.trae-cn/skills/tide'})
        self.assertNotIn(self.root/'cli-sessions/skills/tide', paths)
        self.assertFalse((self.root/'.trae-cn/skills').exists())  # Discovery is read-only.

    def test_trae_cn_only_install_does_not_invent_cli_resource_home(self):
        (self.root/'.trae-cn').mkdir()
        with patch.object(Path, 'home', return_value=self.root), \
                patch.dict(os.environ, {}, clear=True), \
                patch.object(installer.shutil, 'which', return_value=None):
            paths = installer.default_skills()
        self.assertEqual(paths, [self.root/'.agents/skills/tide', self.root/'.trae-cn/skills/tide'])

    def test_shared_trae_desktop_and_cli_root_is_registered_once(self):
        (self.root/'.trae').mkdir()
        with patch.object(Path, 'home', return_value=self.root), \
                patch.dict(os.environ, {'TRAE_HOME':str(self.root/'.trae')}, clear=True), \
                patch.object(installer.shutil, 'which', return_value='/bin/traex'):
            paths = installer.default_skills()
        self.assertEqual(paths.count(self.root/'.trae/skills/tide'), 1)
        self.assertNotIn(self.root/'.trae-cn/skills/tide', paths)

    @unittest.skipIf(os.name == 'nt', 'POSIX bootstrap; Windows needs host validation')
    def test_bootstrap_selects_private_storage_before_first_uv_call(self):
        binary = self.root/'bin'; binary.mkdir()
        uv = binary/'uv'
        uv.write_text('#!/bin/sh\nprintf "%s\\n%s\\n" "$UV_CACHE_DIR" "$UV_PYTHON_INSTALL_DIR"\n')
        uv.chmod(0o755)
        script = Path(__file__).resolve().parents[1]/'install.sh'
        for arguments, expected in (([], self.root/'home/.local/share/tide-install'),
                                    (['--root', str(self.root/'custom root')], self.root/'custom root'),
                                    (['--root='+str(self.root/'equals root')], self.root/'equals root')):
            with self.subTest(arguments=arguments):
                env = {**os.environ, 'HOME':str(self.root/'home'), 'PATH':str(binary)+os.pathsep+os.environ['PATH'],
                       'UV_CACHE_DIR':'/denied/cache', 'UV_PYTHON_INSTALL_DIR':'/denied/python'}
                env.pop('TIDE_INSTALL_ROOT', None)
                result = subprocess.run(['sh', str(script), *arguments], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), [str(expected/'cache/uv'), str(expected/'python')])

    @unittest.skipIf(os.name == 'nt', 'POSIX current symlink for registry tide.sh fast path')
    def test_ensure_current_points_registry_fast_path_at_active_env(self):
        program = self.root/'program'; env = program/'versions'/'abcd'; (env/'bin').mkdir(parents=True)
        (env/'bin'/'python').write_text('#!/bin/sh\n'); (env/'bin'/'python').chmod(0o755)
        self.assertTrue(installer.ensure_current(program, env))
        current = program/'current'
        self.assertTrue(current.is_symlink())
        self.assertEqual((current/'bin'/'python').resolve(), (env/'bin'/'python').resolve())
        # Repair from install.json when the link was deleted.
        current.unlink()
        installer.atomic_write(program/'install.json', json.dumps({
            'name': 'tide', 'formatVersion': 1, 'version': '0.18.38',
            'python': str(env/'bin'/'python')})+'\n')
        self.assertTrue(installer.ensure_current(program))
        self.assertTrue(current.is_symlink())
        self.assertEqual((current/'bin'/'python').resolve(), (env/'bin'/'python').resolve())
        # Atomic replacement of a managed symlink switches cleanly to a newer env.
        env2 = program/'versions'/'efgh'; (env2/'bin').mkdir(parents=True)
        (env2/'bin'/'python').write_text('#!/bin/sh\n'); (env2/'bin'/'python').chmod(0o755)
        self.assertTrue(installer.ensure_current(program, env2))
        self.assertTrue(current.is_symlink())
        self.assertEqual((current/'bin'/'python').resolve(), (env2/'bin'/'python').resolve())

    @unittest.skipIf(os.name == 'nt', 'POSIX current symlink for registry tide.sh fast path')
    def test_ensure_current_refuses_to_delete_existing_ordinary_directory(self):
        program = self.root/'program'; env = program/'versions'/'abcd'; (env/'bin').mkdir(parents=True)
        (env/'bin'/'python').write_text('#!/bin/sh\n'); (env/'bin'/'python').chmod(0o755)
        current = program/'current'
        current.mkdir(parents=True)
        keep = current/'user-notes.txt'
        keep.write_text('do not delete', encoding='utf-8')
        with self.assertRaises(ValueError) as ctx:
            installer.ensure_current(program, env)
        self.assertIn(str(current), str(ctx.exception))
        self.assertTrue(current.is_dir() and not current.is_symlink())
        self.assertEqual(keep.read_text(encoding='utf-8'), 'do not delete')

    def test_unmanaged_skill_and_other_installation_are_preserved(self):
        skill = self.root/'skill'; skill.mkdir()
        (skill/'SKILL.md').write_text('User instructions')
        with self.assertRaisesRegex(ValueError, 'unmanaged'):
            installer.check_skill(skill, self.root/'program')
        self.assertEqual((skill/'SKILL.md').read_text(), 'User instructions')
        marker = {'name':'tide','formatVersion':1,'files':{},'installationRoot':str(self.root/'elsewhere')}
        (skill/installer.MARKER).write_text(json.dumps(marker))
        with self.assertRaisesRegex(ValueError, 'different'):
            installer.check_skill(skill, self.root/'program')
        marker.pop('installationRoot')
        (skill/installer.MARKER).write_text(json.dumps(marker))
        installer.check_skill(skill, self.root/'program')  # Legacy migration.

    def test_activation_failure_restores_all_entrypoints_and_manifest(self):
        program = self.root/'program'; program.mkdir()
        manifest = program/'install.json'; manifest.write_text('{"version":"old"}')
        skill = self.root/'skill'; skill.mkdir(); (skill/'SKILL.md').write_text('local edits')
        command = self.root/'tide'; command.write_text('old command')
        new_skill = self.root/'stage-skill'; new_skill.mkdir(); (new_skill/'SKILL.md').write_text('new')
        new_command = self.root/'stage-command'; new_command.write_text('new command')
        original = installer.atomic_write
        def fail_switch(path, text):
            if 'new-version' in text: raise OSError('Simulated disk failure')
            original(path, text)
        with patch.object(installer, 'atomic_write', side_effect=fail_switch):
            with self.assertRaises(OSError):
                installer.commit_install(program, {'version':'new-version'}, [(skill,new_skill),(command,new_command)])
        self.assertEqual((skill/'SKILL.md').read_text(), 'local edits')
        self.assertEqual(command.read_text(), 'old command')
        self.assertEqual(json.loads(manifest.read_text())['version'], 'old')

    @unittest.skipIf(os.name == 'nt', 'Symlink permissions depend on the Windows host')
    def test_update_accepts_two_paths_to_the_same_installation_root(self):
        program = self.root/'program'; program.mkdir()
        alias = self.root/'program-alias'; alias.symlink_to(program, target_is_directory=True)
        skill = self.root/'skill'; skill.mkdir()
        marker = {'name':'tide', 'formatVersion':1, 'files':{}, 'installationRoot':str(alias)}
        (skill/installer.MARKER).write_text(json.dumps(marker))
        installer.check_skill(skill, program)
        with self.assertRaisesRegex(ValueError, 'different'):
            installer.check_skill(skill, self.root/'other-installation')

    def test_custom_installation_update_does_not_claim_default_client_skills(self):
        program = self.root/'program'; program.mkdir()
        managed = self.root/'custom-client/skills/tide'
        state = {'name':'tide', 'formatVersion':1, 'source':str(self.root),
                 'command':str(self.root/'bin/tide'), 'skills':[str(managed)]}
        (program/'install.json').write_text(json.dumps(state))
        args = installer.argparse.Namespace(root=program, source=None, bundle=None,
                                            bin_dir=None, skill_dir=None, external_skill=None)
        with patch.object(installer, 'default_skills', side_effect=AssertionError('Unexpected default Skill discovery')), \
                patch.object(installer, 'check_skill') as check, \
                patch.object(installer, 'check_command'), \
                patch.dict(os.environ, {'TIDE_UV':sys.executable}), \
                patch.object(installer, 'run', side_effect=RuntimeError('stop before package install')):
            with self.assertRaisesRegex(RuntimeError, 'stop before package install'):
                installer.install(args)
        check.assert_called_once_with(managed, program)

    def test_first_registry_bootstrap_does_not_enroll_other_clients(self):
        external = self.root/'workspace/.agents/skills/tide'
        external.mkdir(parents=True)
        for extra in (None, [self.root/'explicit/skills/tide']):
            with self.subTest(extra=extra):
                program = self.root/'program'
                args = installer.argparse.Namespace(root=program, source=str(self.root), bundle=None,
                                                     bin_dir=None, skill_dir=extra, external_skill=[external])
                with patch.object(installer, 'default_skills', side_effect=AssertionError('Unrequested client discovery')), \
                     patch.object(installer, 'check_skill') as check, \
                     patch.object(installer, 'check_command'), \
                     patch.dict(os.environ, {'TIDE_UV':sys.executable}), \
                     patch.object(installer, 'run', side_effect=RuntimeError('stop before package install')):
                    with self.assertRaisesRegex(RuntimeError, 'stop before package install'):
                        installer.install(args)
                if extra: check.assert_called_once_with(extra[0], program)
                else: check.assert_not_called()

    def test_registry_bootstrap_does_not_modify_shell_profiles(self):
        with patch.object(installer, 'install', return_value={'version':'1.0.0'}), \
             patch.object(installer, 'ensure_command_path', side_effect=AssertionError('Unrequested shell change')):
            self.assertEqual(installer.main(['--external-skill', str(self.root/'tide')]), 0)

    def test_success_keeps_legacy_symlink_and_local_skill_edits_in_backups(self):
        program = self.root/'program'; program.mkdir()
        old = self.root/'old-console'; old.write_text('legacy console')
        command = self.root/'tide'
        if os.name == 'nt': command.write_text('legacy console')
        else: command.symlink_to(old)
        stage = self.root/'stage'; stage.write_text('new console')
        backups = installer.commit_install(program, {'version':'new'}, [(command,stage)])
        self.assertEqual(command.read_text(), 'new console')
        self.assertEqual(Path(backups[0]).read_text(), 'legacy console')
        if os.name != 'nt': self.assertTrue(Path(backups[0]).is_symlink())
        self.assertEqual(old.read_text(), 'legacy console')

    def test_only_one_installer_can_activate_at_a_time(self):
        with installer.install_lock(self.root):
            with self.assertRaisesRegex(ValueError, 'Another Tide'):
                with installer.install_lock(self.root): self.fail('Lock not enforced')
        with installer.install_lock(self.root): pass

    def test_shared_skill_has_no_runtime_and_quotes_command_paths(self):
        assets = Path(__file__).resolve().parents[1]/'skills/tide'
        command = self.root/'bin with spaces/tide'
        destination = self.root/'client/skills/tide'
        stage = installer.stage_skill(destination, assets, command, self.root/'program', 'test-version')
        try:
            text = (stage/'SKILL.md').read_text()
            self.assertIn(installer.shell_command(command)+' skill show', text)
            self.assertNotIn('python3 <skill-dir>', text)
            self.assertFalse((stage/'scripts/runtime').exists())
            self.assertEqual(json.loads((stage/installer.MARKER).read_text())['version'], 'test-version')
        finally:
            import shutil
            shutil.rmtree(stage)

    def test_missing_source_and_unrelated_command_fail_without_mutation(self):
        with self.assertRaisesRegex(ValueError, 'No release source'):
            installer.source_value(None, None, {})
        command = self.root/'tide'; command.write_text('#!/bin/sh\necho important-tool\n')
        with self.assertRaisesRegex(ValueError, 'unrelated'):
            installer.check_command(command, {})
        self.assertIn('important-tool', command.read_text())

    def test_update_preserves_a_command_replaced_by_another_tool(self):
        command = self.root/'tide'
        command.write_text('#!/bin/sh\necho other-tool\n')
        previous = {'command': str(command), 'python': str(self.root/'env/python')}
        with self.assertRaisesRegex(ValueError, 'unrelated'):
            installer.check_command(command, previous)
        self.assertIn('other-tool', command.read_text())

    def test_registry_takeover_does_not_overwrite_skill_and_is_idempotent(self):
        program = self.root/'program'; program.mkdir()
        skill = self.root/'client/tide'; skill.mkdir(parents=True)
        (skill/'SKILL.md').write_text('Registry-owned instructions')
        other = self.root/'other-client/tide'
        state = {'name':'tide','formatVersion':1,'skills':[str(skill),str(other)],'version':'new'}
        manifest = program/'install.json'; manifest.write_text(json.dumps(state))
        with patch.object(installer, 'default_root', return_value=program):
            installer.register_external_skill(skill)
            before = manifest.read_bytes()
            installer.register_external_skill(skill)
        self.assertEqual(before, manifest.read_bytes())
        self.assertEqual(json.loads(before)['skills'], [str(other)])
        self.assertEqual(json.loads(before)['externalSkills'], [str(skill.resolve())])
        self.assertEqual((skill/'SKILL.md').read_text(), 'Registry-owned instructions')

    def test_path_registration_preserves_existing_shell_configuration_and_is_idempotent(self):
        profile = self.root/'.zshrc'; profile.write_text('export MY_SETTING=keep\n')
        with patch.object(Path, 'home', return_value=self.root), patch.dict(os.environ, {'PATH':'/usr/bin:/bin','SHELL':'/bin/zsh'}):
            installer.ensure_command_path(self.root/'bin with spaces/tide')
            installer.ensure_command_path(self.root/'bin with spaces/tide')
        self.assertTrue(profile.read_text().startswith('export MY_SETTING=keep\n'))
        self.assertEqual(profile.read_text().count('# Tide command'), 1)

    def test_install_runs_warmup_after_path_registration_and_honors_no_warmup(self):
        order = []
        installed = {'version': '1.2.3', 'command': str(self.root/'bin/tide'),
                     'skills': [str(self.root/'skills/tide')], 'python': sys.executable,
                     'root': str(self.root/'program')}
        warm_payload = {'status': 'ready', 'available': 10, 'readyTarget': 10,
                        'stockTarget': 100, 'backgroundRunning': True,
                        'summary': 'Initial recommendations ready (10 prepared now). Background refresh is continuing toward 100 recommendations.'}
        import io
        from contextlib import redirect_stdout
        output = io.StringIO()
        with patch.object(installer, 'install', return_value=installed), \
             patch.object(installer, 'ensure_command_path', side_effect=lambda _: order.append('path')), \
             patch.object(installer, 'run_warmup', side_effect=lambda _: (order.append('warmup'), warm_payload)[1]), \
             redirect_stdout(output):
            self.assertEqual(installer.main([]), 0)
        self.assertEqual(order, ['path', 'warmup'])
        self.assertIn('10 prepared now', output.getvalue())
        self.assertIn('status', output.getvalue())
        with patch.object(installer, 'install', return_value=installed), \
             patch.object(installer, 'ensure_command_path'), \
             patch.object(installer, 'run_warmup', side_effect=AssertionError('Warmup should be skipped')):
            self.assertEqual(installer.main(['--no-warmup']), 0)
            with patch.dict(os.environ, {'TIDE_NO_WARMUP': '1'}):
                self.assertEqual(installer.main([]), 0)

    def test_install_warmup_interrupt_never_fails_completed_installation(self):
        installed = {'version': '1.2.3', 'command': str(self.root/'bin/tide'),
                     'skills': [], 'python': sys.executable, 'root': str(self.root/'program')}
        with patch.object(installer, 'install', return_value=installed), \
             patch.object(installer, 'ensure_command_path'), \
             patch.object(installer.subprocess, 'run', side_effect=KeyboardInterrupt):
            self.assertEqual(installer.main([]), 0)

    def test_update_rejects_deleted_local_source_and_prunes_removed_external_skills(self):
        program = self.root/'program'; program.mkdir()
        missing_wheel = self.root/'deleted-release/tide_local-0.18.0-py3-none-any.whl'
        stale_ext = self.root/'gone/.agents/skills/tide'
        live_ext = self.root/'live/.agents/skills/tide'; live_ext.mkdir(parents=True)
        (program/'install.json').write_text(json.dumps({
            'name': 'tide', 'formatVersion': 1, 'source': str(missing_wheel),
            'command': str(self.root/'bin/tide'), 'skills': [],
            'externalSkills': [str(stale_ext), str(live_ext)],
        }))
        args = installer.argparse.Namespace(root=program, source=None, bundle=None,
                                            bin_dir=None, skill_dir=None, external_skill=None)
        with self.assertRaisesRegex(ValueError, 'previous package source no longer exists'):
            installer.install(args)


if __name__ == '__main__': unittest.main()
