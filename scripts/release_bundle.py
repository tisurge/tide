"""Build portable, history-free release archives from explicit source lists."""
import hashlib
import re
import runpy
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
from install_skill import RUNTIME_MODULES, RESOURCES, MARKER, check

ROOT = Path(__file__).resolve().parents[1]
ROOT_FILES = ('AGENTS.md', 'README.md', 'README.en.md', 'LICENSE', 'NOTICE', 'SECURITY.md',
              'CONTRIBUTING.md', 'CHANGELOG.md', 'pyproject.toml', 'setup.py', 'MANIFEST.in',
              'requirements-dev.txt', 'cli.py', 'skill_cli.py', '.gitignore', '.gitleaksignore', 'install.sh', 'install.ps1')
DOCS = ('architecture.md', 'compatibility.md', 'release-validation.md', 'trae-validation.md', 'agent-memory.md',
        'internationalization.md', 'installation.md', 'recommendation-quality.md')
SCRIPTS = ('install_skill.py', 'registry_skill.py', 'test.py', 'check_architecture.py', 'check_javascript.py',
           'release_check.py', 'validate_release_journey.py', 'release_bundle.py', 'benchmark_ledger.py', 'try_sample.py', 'check_repository_language.py')
EVALS = ('README.md', 'run_cards.py', 'replay.py', 'run_selection.py', 'run_journeys.py',
         'run_source_selection.py', 'run_search_selection.py', 'source_topic_holdout.json',
         'reading_taste.json', 'release_holdout.json', 'source_taste_holdout.json', 'selection_cases.json', 'selection_holdout.json', 'selection_specificity.json')


def source_files(root=ROOT):
    root = Path(root)
    web = runpy.run_path(str(root/'setup.py'))['WEB_MODULES']
    files = [root/name for name in ROOT_FILES]
    files += [root/'src/tide'/Path(*m.split('.')).with_suffix('.py') for m in {*RUNTIME_MODULES, *web}]
    files += [root/'src/tide/app/messages-en.json']
    files += [p for p in (root/'src/tide/web/static').iterdir() if p.suffix in ('.js','.css','.html')]
    files += [root/'skills/tide'/name for name in RESOURCES]
    files += [root/'docs'/name for name in DOCS]
    files += [root/'scripts'/name for name in SCRIPTS]
    files += [root/'evals'/name for name in EVALS]
    files += list((root/'tests').glob('*.py'))
    for path in files:
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError('Release source is missing or symlinked: '+str(path.relative_to(root)))
    return sorted(set(files))


def audit(paths):
    """High-signal release checks, not a substitute for a full security review."""
    patterns={
        'private_key':r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',
        'github_token':r'gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,}',
        'model_api_key':r'sk-(?:proj-)?[A-Za-z0-9_-]{40,}',
        'developer_path':r'/Users/[^/\s]+/(?:Documents|\.codex|\.agents)/',
    }
    findings=[]
    for path in paths:
        text=path.read_text(encoding='utf-8')
        for category,pattern in patterns.items():
            if re.search(pattern,text):findings.append((path.name,category))
    if findings:raise ValueError('Release content needs review (values omitted): '+repr(findings))
    return {'filesScanned':len(paths),'highSignalFindings':0,
            'scope':'Release members only; no claim about Git history or all secret formats'}


def verify_source(root):
    """Check the exported checkout, including relative documentation targets."""
    root = Path(root).resolve()
    paths = source_files(root)
    missing = []
    for path in paths:
        if path.suffix != '.md': continue
        for target in re.findall(r'\[[^\]]*\]\(([^\s)]+)\)', path.read_text(encoding='utf-8')):
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc or not parsed.path: continue
            resolved = (path.parent/unquote(parsed.path)).resolve()
            if not resolved.is_relative_to(root) or not resolved.exists():
                missing.append((str(path.relative_to(root)), target))
    if missing: raise ValueError('Broken release documentation links: '+repr(missing))
    return {'sourceFiles':len(paths), 'localDocumentationLinks':True}


def archive(paths, root, destination, prefix):
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as output:
        for path in sorted(paths):
            # Stable metadata: rebuilding unchanged inputs yields the same ZIP.
            info = zipfile.ZipInfo(prefix+'/'+path.relative_to(root).as_posix(), (2020,1,1,0,0,0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            output.writestr(info, path.read_bytes())


def bundles(install, output, version):
    # Standalone bootstraps accompany the wheel; no source checkout is required.
    import shutil
    for name in ('install.sh', 'install.ps1'):
        shutil.copy2(ROOT/name, output/name)
    shutil.copy2(ROOT/'src/tide/app/installation.py', output/'install.py')
    manifest, changed = check(install)
    if changed: raise ValueError('The standalone Skill differs from its verified manifest.')
    skill = output/f'tide-skill-{version}.zip'
    archive([install/name for name in [*manifest['files'],MARKER]], install, skill, 'tide')
    source = output/f'tide-source-{version}.zip'
    paths=source_files()
    audit(paths)
    archive(paths, ROOT, source, 'tide')
    wheel = output/f'tide_local-{version}-py3-none-any.whl'
    if wheel.is_file():
        archive([wheel, *(output/n for n in ('install.sh', 'install.ps1', 'install.py'))],
                output, output/f'tide-install-{version}.zip', 'tide')
        import tempfile
        from registry_skill import build_registry_skill
        with tempfile.TemporaryDirectory(prefix='tide-registry-') as tmp:
            registry = build_registry_skill(Path(tmp)/'tide', wheel, version)
            archive([p for p in registry.rglob('*') if p.is_file()], registry,
                    output/f'tide-registry-skill-{version}.zip', 'tide')
    return skill, source


def checksums(output):
    files = sorted(p for p in output.iterdir() if p.is_file() and p.name != 'SHA256SUMS')
    (output/'SHA256SUMS').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n' for p in files), encoding='utf-8')
