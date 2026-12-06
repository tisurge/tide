"""Unified installation, usable both as a standalone bootstrap and via tide update.

Only the standard library is imported here. uv supplies Python and installs the
package into a fresh environment; publishing the manifest switches all entrypoints.
"""
import argparse
import contextlib
import hashlib
import json
import os
import re
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid

MARKER = '.tide-install.json'
RESOURCES = ('SKILL.md', 'agents/openai.yaml', 'references/commands.md', 'references/workflows.md')
LAUNCHER = '''# Managed by the Tide unified installer.
import json, os, subprocess, sys
from pathlib import Path
root = Path(__file__).resolve().parent
state = json.loads((root / 'install.json').read_text(encoding='utf-8'))
os.environ['TIDE_INSTALL_ROOT'] = str(root)
os.environ.setdefault('PYTHONUTF8', '1')
target = state['python']
same_env = False
try:
    same_env = Path(sys.prefix).resolve() == Path(target).parent.parent.resolve()
except OSError:
    same_env = os.path.abspath(sys.executable) == os.path.abspath(target)
if same_env:
    if sys.argv[1:2] == ['skill']:
        from tide.app.skill_cli import main
        raise SystemExit(main(sys.argv[2:]))
    from tide.cli import main
    raise SystemExit(main())
if not Path(target).exists():
    sys.stderr.write(f'Tide runtime is missing at {target}. Re-run install.sh or install.ps1.\\n')
    raise SystemExit(1)
if os.name == 'nt':
    raise SystemExit(subprocess.call([target, '-m', 'tide.cli', *sys.argv[1:]]))
os.execv(target, [target, '-m', 'tide.cli', *sys.argv[1:]])
'''


def default_root():
    return Path(os.environ.get('TIDE_INSTALL_ROOT', Path.home()/'.local/share/tide-install')).expanduser().absolute()


def default_skills():
    home = Path.home()
    paths = [Path(os.environ['CODEX_HOME']).expanduser()/'skills/tide' if os.environ.get('CODEX_HOME') else home/'.agents/skills/tide']
    # Only register additional client-specific folders that already exist.
    for client in ('.claude', '.cursor'):
        if (home/client/'skills').is_dir():
            paths.append(home/client/'skills/tide')
    trae = Path(os.environ.get('TRAE_HOME') or home/'.trae').expanduser()
    if trae.is_dir() or os.environ.get('TRAE_HOME') or os.environ.get('TRAECLI_HOME') or shutil.which('traex'):
        paths.append(trae/'skills/tide')
    # Desktop product data is separate from TraeX's configurable resource home.
    # Trae CN declares .trae-cn in product.json; TRAE_HOME does not move it.
    for client in ('.trae', '.trae-cn'):
        if (home/client).is_dir():
            paths.append(home/client/'skills/tide')
    return list(dict.fromkeys(p.absolute() for p in paths))


def read_state(root):
    path = root/'install.json'
    if not path.exists():
        return {}
    state = json.loads(path.read_text(encoding='utf-8'))
    if state.get('name') != 'tide' or state.get('formatVersion') != 1:
        raise ValueError('This is not a managed Tide installation: '+str(root))
    return state


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name+'.tmp-'+uuid.uuid4().hex)
    try:
        temporary.write_text(text, encoding='utf-8')
        if path.exists():
            try: temporary.chmod(path.stat().st_mode & 0o777)
            except OSError: pass
        for attempt in range(8 if os.name == 'nt' else 1):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if os.name != 'nt' or attempt == 7:
                    raise
                import time
                time.sleep(0.015 * (attempt + 1))
    finally:
        temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def install_lock(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root/'install.lock').open('a+b') as lock:
        if not lock.tell():
            lock.write(b'0'); lock.flush()
        lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError('Another Tide installation or update is running. Try again when it finishes.') from error
        try:
            yield
        finally:
            if os.name == 'nt':
                lock.seek(0); msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def run(command, *, env=None):
    result = subprocess.run([str(p) for p in command], capture_output=True, text=True,
                            encoding='utf-8', errors='replace', env=env, timeout=600)
    if result.returncode:
        raise RuntimeError(result.stderr[-3000:] or result.stdout[-3000:] or 'Installation command failed.')
    return result.stdout.strip()


def uv_environment(root):
    """Match bootstrap paths on direct updates too; never change global uv state."""
    return {**os.environ, 'UV_CACHE_DIR':str(root/'cache/uv'),
            'UV_PYTHON_INSTALL_DIR':str(root/'python'), 'PYTHONUTF8':'1'}


def source_value(source, bundle, previous):
    if not source and not bundle and previous.get('bundle'):
        bundle = Path(previous['bundle'])
    if not source and bundle:
        wheels = sorted(bundle.glob('tide_local-*.whl'))
        if len(wheels) == 1:
            source = str(wheels[0])
        elif wheels:
            # Registry overlays can leave earlier bundled wheels behind. Choose
            # the newest stable release numerically, never the previous source.
            versions = [(re.fullmatch(r'tide_local-(\d+)\.(\d+)\.(\d+)-[^/]+\.whl', wheel.name), wheel)
                        for wheel in wheels]
            if any(match is None for match, _ in versions):
                raise ValueError('Ambiguous release bundle. Use --source to select its wheel.')
            newest = max(tuple(map(int, match.groups())) for match, _ in versions)
            matches = [wheel for match, wheel in versions if tuple(map(int, match.groups())) == newest]
            if len(matches) != 1:
                raise ValueError('Multiple wheels for the same release. Use --source to select its wheel.')
            source = str(matches[0])
        elif (bundle/'pyproject.toml').is_file():
            source = str(bundle)
    if not source and previous:
        return previous['source']
    if not source:
        raise ValueError('No release source found. Use the complete release bundle, or --source PATH_OR_URL.')
    if source.startswith('-'):
        raise ValueError('Invalid package source.')
    path = Path(source).expanduser()
    return str(path.resolve()) if path.exists() else source


def ensure_command_path(command):
    """Register for subsequent shells; the printed absolute command works now."""
    directory = str(command.parent)
    if directory in os.environ.get('PATH', '').split(os.pathsep):
        return
    if os.name == 'nt':
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, 'Environment') as key:
            try: value = winreg.QueryValueEx(key, 'Path')[0]
            except FileNotFoundError: value = ''
            if directory.casefold() not in [p.casefold() for p in value.split(';')]:
                winreg.SetValueEx(key, 'Path', 0, winreg.REG_EXPAND_SZ, directory+';'+value)
        # Tell desktop applications that future child environments should refresh.
        import ctypes
        ctypes.windll.user32.SendMessageTimeoutW(0xffff, 0x1a, 0, ctypes.c_wchar_p('Environment'), 2, 5000, None)
    else:
        shell = Path(os.environ.get('SHELL', '/bin/sh')).name
        if shell == 'fish':
            profile = Path.home()/'.config/fish/conf.d/tide.fish'
            line = 'fish_add_path '+shlex.quote(directory)
        else:
            profile = Path.home()/('.zshrc' if shell == 'zsh' else '.bashrc' if shell == 'bash' else '.profile')
            line = 'export PATH='+shlex.quote(directory)+':"$PATH"'
        if profile.is_symlink(): profile = profile.resolve()
        text = profile.read_text(encoding='utf-8') if profile.exists() else ''
        if line not in text:
            atomic_write(profile, text+'\n# Tide command\n'+line+'\n')


def check_skill(path, root):
    if not path.exists() and not path.is_symlink():
        return
    if path.is_symlink() or not path.is_dir():
        raise ValueError('Refusing to replace an unmanaged Skill: '+str(path))
    marker = path/MARKER
    if not marker.is_file():
        marker = path/'.zhigeng-install.json'
    if not marker.is_file() or marker.is_symlink():
        raise ValueError('Refusing to replace an unmanaged Skill: '+str(path))
    data = json.loads(marker.read_text(encoding='utf-8'))
    if data.get('name') not in ('tide', 'zhigeng') or data.get('formatVersion') != 1 or not isinstance(data.get('files'), dict):
        raise ValueError('Invalid Skill installation manifest: '+str(path))
    if data.get('installationRoot') and Path(data['installationRoot']).expanduser().resolve() != root.resolve():
        raise ValueError('This Skill belongs to a different Tide installation: '+str(path))


def command_wrapper(python, launcher):
    if os.name == 'nt':
        return '@echo off\n'+subprocess.list2cmdline([str(python), str(launcher)])+' %*\n'
    return ('#!/bin/sh\n# Managed by the Tide unified installer.\nexec '+
            shlex.quote(str(python))+' '+shlex.quote(str(launcher))+' "$@"\n')


def check_command(path, previous):
    if not path.exists() and not path.is_symlink():
        return
    content = ''
    if path.is_file():
        try:
            with path.open(encoding='utf-8') as stream:
                content = stream.read(16384)
        except (OSError, UnicodeError):
            pass
    if previous.get('python') and str(path) == previous.get('command') and not path.is_symlink():
        # The user may have repurposed the path since installation. Only
        # replace the wrapper that the previous managed environment installed.
        python = Path(previous['python'])
        if len(python.parents) >= 4:
            expected = command_wrapper(python, python.parents[3]/'launch.py')
            if content == expected or (os.name == 'nt' and content == expected.replace('\n', '\n\n')):
                return
    # Migrate a Python console entrypoint, preserving the original file or symlink.
    if not content.startswith('#!') or not any(s in content.splitlines() for s in ('from tide.cli import main', 'from tide.app.cli import main')):
        raise ValueError('Refusing to replace an unrelated command: '+str(path))


def register_external_skill(path):
    """Transfer only ownership metadata when a registry replaces a local Skill."""
    root = default_root()
    raw_abs = os.path.abspath(os.path.expanduser(str(path)))
    resolved = str(Path(path).expanduser().resolve())
    entries = {resolved, raw_abs} if (os.name == 'nt' and raw_abs.casefold() != resolved.casefold()) else {resolved}
    initial = read_state(root)
    if not initial:
        raise ValueError('The shared Tide installation is missing.')
    existing_ext = set(initial.get('externalSkills', []))
    existing_skills = {str(Path(p).resolve()) for p in initial.get('skills', [])}
    if (entries <= existing_ext and not (entries & existing_skills)
            and (os.name == 'nt' or (root/'current').exists())):
        return 0
    try:
        lock_ctx = install_lock(root)
        with lock_ctx:
            state = read_state(root)
            if not state:
                raise ValueError('The shared Tide installation is missing.')
            external = set(state.get('externalSkills', [])) | entries
            skills = [p for p in state.get('skills', []) if str(Path(p).resolve()) not in external]
            if sorted(external) != state.get('externalSkills', []) or skills != state.get('skills', []):
                state.update(externalSkills=sorted(external), skills=skills)
                atomic_write(root/'install.json', json.dumps(state, indent=2)+'\n')
            ensure_current(root, state=state)
    except ValueError as exc:
        if 'Another Tide installation or update is running' in str(exc):
            return 0
        raise
    return 0


def shell_command(command):
    return subprocess.list2cmdline([str(command)]) if os.name == 'nt' else shlex.quote(str(command))


def stage_skill(destination, assets, command, root, version):
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.tide-stage-', dir=destination.parent))
    try:
        for name in RESOURCES:
            text = (assets/name).read_text(encoding='utf-8')
            text = text.replace('python3 <skill-dir>/scripts/tide.py', shell_command(command)+' skill')
            text = text.replace('Requires Python 3.10+.', 'Uses the shared Tide installation; no separate Python setup is required.')
            text = text.replace('Python 3.10+; ', '')
            path = stage/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        # Keep old agent instructions working, without a second runtime snapshot.
        script = stage/'scripts/tide.py'
        script.parent.mkdir(parents=True)
        script.write_text(
            "import json, os, subprocess, sys\nfrom pathlib import Path\nroot = Path("+repr(str(root))+")\n"
            "state = json.loads((root/'install.json').read_text(encoding='utf-8'))\n"
            "os.environ['TIDE_INSTALL_ROOT'] = str(root)\n"
            "os.environ.setdefault('PYTHONUTF8', '1')\n"
            "if os.name == 'nt':\n"
            "    raise SystemExit(subprocess.call([state['python'], '-m', 'tide.skill_cli', *sys.argv[1:]]))\n"
            "os.execv(state['python'], [state['python'], '-m', 'tide.skill_cli', *sys.argv[1:]])\n",
            encoding='utf-8',
        )
        files = {p.relative_to(stage).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in stage.rglob('*') if p.is_file()}
        (stage/MARKER).write_text(json.dumps({'name':'tide', 'formatVersion':1, 'version':version,
                                            'installationRoot':str(root), 'files':files}, indent=2), encoding='utf-8')
        return stage
    except BaseException:
        shutil.rmtree(stage)
        raise


def ensure_current(root, environment=None, state=None):
    """Point install_root/current at the active version env for the registry fast path.

    Registry tide.sh execs $TIDE_INSTALL_ROOT/current/bin/python. Without this
    link every show falls through to version checks and may re-run install.sh.
    """
    root = Path(root)
    if environment is None:
        if state is None:
            path = root/'install.json'
            if not path.exists():
                return False
            try:
                state = read_state(root)
            except ValueError:
                state = json.loads(path.read_text(encoding='utf-8'))
        python = Path((state or {}).get('python') or '')
        if not python:
            return False
        environment = python.parent.parent
    environment = Path(environment)
    probe = environment/('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not probe.exists():
        return False
    current = root/'current'
    if os.name == 'nt':
        # Directory junctions need elevated privileges on some hosts; the
        # PowerShell launcher reads install.json directly instead.
        return False
    try:
        target = Path(os.path.relpath(environment, root))
    except ValueError:
        target = environment
    if current.is_symlink() and os.path.normpath(os.path.join(root, os.readlink(current))) == os.path.normpath(environment):
        return True
    if current.exists() and not current.is_symlink():
        raise ValueError(f'Refusing to replace existing non-symlink path {current}; move or remove it manually.')
    tmp = root/('.current-'+uuid.uuid4().hex[:10])
    try:
        tmp.symlink_to(target)
        tmp.replace(current)
    except OSError:
        try:
            if tmp.is_symlink() or tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return False
    return True


def commit_install(root, state, staged):
    """Roll back every entrypoint on failure; old environments remain runnable."""
    replaced = []
    old_manifest = (root/'install.json').read_text(encoding='utf-8') if (root/'install.json').exists() else None
    try:
        for target, stage in staged:
            backup = None
            if target.exists() or target.is_symlink():
                backup = target.with_name('.'+target.name+'-backup-'+uuid.uuid4().hex[:12])
                target.rename(backup)
            replaced.append((target, backup))
            stage.rename(target)
        atomic_write(root/'install.json', json.dumps(state, indent=2)+'\n')
    except BaseException:
        for target, backup in reversed(replaced):
            if target.is_dir() and not target.is_symlink(): shutil.rmtree(target)
            else: target.unlink(missing_ok=True)
            if backup: backup.rename(target)
        if old_manifest is not None: atomic_write(root/'install.json', old_manifest)
        else: (root/'install.json').unlink(missing_ok=True)
        raise
    return [str(backup) for _, backup in replaced if backup]


def _local_source_missing(source):
    if not isinstance(source, str) or '://' in source or source.startswith('git+'):
        return False
    looks_local = (source.startswith(('/', './', '../', '~', '\\'))
                   or (len(source) >= 3 and source[1] == ':' and source[2] in ('/', '\\'))
                   or source.endswith('.whl'))
    return looks_local and not Path(source).expanduser().exists()


def install(args):
    root = args.root.expanduser().absolute()
    with install_lock(root):
        previous = read_state(root)
        source = source_value(args.source, args.bundle, previous)
        if _local_source_missing(source):
            raise ValueError('The previous package source no longer exists: '+source+'. Run tide update --source PATH_OR_URL.')
        command = (args.bin_dir.expanduser().absolute()/('tide.cmd' if os.name == 'nt' else 'tide')) if args.bin_dir else Path(previous.get('command', Path.home()/'.local/bin'/('tide.cmd' if os.name == 'nt' else 'tide')))
        external = {p for p in previous.get('externalSkills', []) if Path(p).exists()}
        external.update(str(p.expanduser().resolve()) for p in args.external_skill or [])
        # Marketplace clients own Skill placement. Their bootstrap installs the
        # shared runtime only; direct installs can still discover client folders.
        # Updates preserve registered clients without enrolling new ones.
        additions = args.skill_dir or ([] if previous or args.external_skill else default_skills())
        destinations = list(dict.fromkeys([*(Path(p) for p in previous.get('skills', [])),
                                          *(p.expanduser().absolute() for p in additions)]))
        destinations = [p for p in destinations if str(p.resolve()) not in external]
        for destination in destinations: check_skill(destination, root)
        check_command(command, previous)
        if os.name != 'nt' and (root/'current').exists() and not (root/'current').is_symlink():
            raise ValueError(f'Refusing to replace existing non-symlink path {root/"current"}; move or remove it manually.')
        uv = os.environ.get('TIDE_UV') or shutil.which('uv') or previous.get('uv')
        if not uv or not Path(uv).is_file():
            raise ValueError('uv is missing. Run the Tide install.sh or install.ps1 bootstrap again.')
        environment = root/'versions'/uuid.uuid4().hex
        environment.parent.mkdir(parents=True, exist_ok=True)
        staged = []
        committed = False
        try:
            print('Preparing Tide in an isolated environment...', file=sys.stderr, flush=True)
            uv_env = uv_environment(root)
            run([uv, 'venv', '--python', sys.executable, environment], env=uv_env)
            python = environment/('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
            run([uv, 'pip', 'install', '--python', python, '--refresh', source], env=uv_env)
            with tempfile.TemporaryDirectory(prefix='tide-install-check-') as probe:
                env = {k:v for k,v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')}
                env['TIDE_DATA_DIR'] = probe
                health = json.loads(run([python, '-I', '-m', 'tide.cli', 'doctor', '--runtime-only'], env=env))
                if not health.get('ok'): raise ValueError('The installed Tide runtime failed its self-check.')
                assets = Path(run([python, '-I', '-c', 'import pathlib,tide.app; print(pathlib.Path(tide.app.__file__).parent/"skill_assets")'], env=env))
                if not (assets/'SKILL.md').is_file():
                    fallback = Path(source)/'skills/tide'
                    if (fallback/'SKILL.md').is_file():
                        assets = fallback
            for destination in destinations:
                staged.append((destination, stage_skill(destination, assets, command, root, health['version'])))
            launcher_stage = root/('launch-'+uuid.uuid4().hex+'.py')
            launcher_stage.write_text(LAUNCHER, encoding='utf-8')
            staged.append((root/'launch.py', launcher_stage))
            command.parent.mkdir(parents=True, exist_ok=True)
            wrapper = command.with_name('.tide-command-'+uuid.uuid4().hex)
            wrapper.write_text(command_wrapper(python, root/'launch.py'), encoding='utf-8')
            if os.name != 'nt':
                wrapper.chmod(0o755)
            staged.append((command, wrapper))
            state = {'name':'tide', 'formatVersion':1, 'version':health['version'], 'source':source,
                     'python':str(python), 'uv':str(uv), 'command':str(command), 'skills':[str(p) for p in destinations],
                     'externalSkills':sorted(external)}
            if args.bundle and not args.source:
                state['bundle'] = str(args.bundle.resolve())
            elif previous.get('bundle') and not args.source:
                state['bundle'] = previous['bundle']
            backups = commit_install(root, state, staged)
            committed = True
            ensure_current(root, environment, state)
            return {**state, 'backups':backups, 'root':str(root)}
        finally:
            for _, stage in staged:
                if stage.is_dir(): shutil.rmtree(stage)
                else: stage.unlink(missing_ok=True)
            if not committed and environment.exists(): shutil.rmtree(environment)


def run_warmup(result):
    """Warm initial recommendations after install commit; never fail installation."""
    env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')}
    env['TIDE_INSTALL_ROOT'] = str(result['root'])
    print('Preparing initial personalized recommendations (waiting for first 10; background continues toward 100; press Ctrl+C anytime to skip waiting)...',
          file=sys.stderr, flush=True)
    try:
        completed = subprocess.run([result['python'], '-I', '-m', 'tide.cli', 'warmup'],
                                   stdout=subprocess.PIPE, stderr=None, text=True,
                                   encoding='utf-8', errors='replace', env=env)
    except KeyboardInterrupt:
        print('\nSkipped foreground warmup wait; Tide is installed and background preparation continues (check progress anytime with: tide status).',
              file=sys.stderr, flush=True)
        return {'status': 'interrupted'}
    except OSError:
        return {'status': 'skipped'}
    if completed.returncode or not (completed.stdout or '').strip():
        return {'status': 'stopped'}
    try:
        return json.loads(completed.stdout.strip().splitlines()[-1])
    except ValueError:
        return {'status': 'stopped'}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            try: stream.reconfigure(encoding='utf-8', errors='replace')
            except (OSError, ValueError): pass
    parser = argparse.ArgumentParser(description='Install or update Tide, its Web UI and client Skills together.')
    parser.add_argument('--source', help='Package directory, wheel, HTTPS package URL or pip-compatible Git URL; remembered for updates')
    parser.add_argument('--root', type=Path, default=default_root(), help='Managed program directory (separate from user data)')
    parser.add_argument('--bin-dir', type=Path, help='Command directory; defaults to ~/.local/bin')
    parser.add_argument('--skill-dir', type=Path, action='append', help='Additional full Skill destination; repeat for multiple clients')
    parser.add_argument('--no-warmup', action='store_true', help='Skip initial recommendation warmup after installing')
    parser.add_argument('--bundle', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--external-skill', type=Path, action='append', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        result = install(args)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print('Tide installation failed: '+str(error), file=sys.stderr)
        return 1
    if args.external_skill:
        # The registry launcher uses an absolute command path. No shell-profile
        # registration or a second installation tutorial is needed here.
        print('Tide is ready.')
        return 0
    print('Tide '+result['version']+' installed. CLI, Web and Skills share one runtime.')
    try:
        ensure_command_path(Path(result['command']))
    except OSError as error:
        print('Could not register the command in your shell; the full command below still works: '+str(error), file=sys.stderr)
    skip_warmup = args.no_warmup or os.environ.get('TIDE_NO_WARMUP', '').strip().lower() in ('1', 'true', 'yes')
    if not skip_warmup:
        warmed = run_warmup(result)
        if isinstance(warmed.get('summary'), str) and warmed['summary']:
            print(warmed['summary'])
        if warmed.get('backgroundRunning'):
            print('Check background refresh progress anytime: '+shell_command(Path(result['command']))+' status')
    print('Next: In Codex, Trae or TraeX, type /tide, select Tide and send to get recommendations (or invoke $tide). Send it again for another batch.')
    print('For installation assistants: include that short usage tip and the current recommendation warmup/background refresh status in your final reply, in the user\'s language.')
    print('Open Tide: '+shell_command(Path(result['command'])))
    print('Upgrade: '+shell_command(Path(result['command']))+' update')
    for path in result['skills']: print('Skill: '+path)
    print('Reload skills or open a new chat if your client does not reload them automatically.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
