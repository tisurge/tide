#!/usr/bin/env python3
"""Install a portable Tide skill snapshot using only the standard library."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
MARKER = '.tide-install.json'
RESOURCES = ('SKILL.md', 'agents/openai.yaml', 'scripts/tide.py', 'references/commands.md', 'references/workflows.md')
RUNTIME_MODULES = (
    # package root & launchers
    '__init__',
    'cli',
    'skill_cli',
    # L0 core
    'core.__init__',
    'core.cache_control',
    'core.capacity',
    'core.clients',
    'core.feed_policy',
    'core.feed_request',
    'core.generation_budget',
    'core.handoff',
    'core.host_runtime',
    'core.job_history',
    'core.job_registry',
    'core.job_state',
    'core.language',
    'core.ledger',
    'core.model_schemas',
    'core.model_selection',
    'core.processes',
    'core.providers',
    'core.reading_policy',
    'core.recommendation_intent',
    'core.run_activity',
    'core.settings',
    'core.text',
    'core.traex_search',
    'core.transport_diagnostics',
    # L1 sessions
    'sessions.__init__',
    'sessions.remote_reader',
    'sessions.remote_sessions',
    'sessions.session_context',
    'sessions.session_evidence',
    'sessions.session_memory',
    'sessions.session_parser',
    'sessions.session_scope',
    'sessions.session_selection',
    'sessions.session_signals',
    'sessions.session_store',
    'sessions.snapshots',
    'sessions.supplied_inputs',
    'sessions.trae_sessions',
    'sessions.user_synthesis',
    'sessions.user_understanding',
    # L1 sources
    'sources.__init__',
    'sources.article_text',
    'sources.catalog',
    'sources.content_selection',
    'sources.corpus',
    'sources.discovery',
    'sources.feed_parser',
    'sources.keyword_sources',
    'sources.material_quality',
    'sources.previews',
    'sources.provenance',
    'sources.public_words',
    'sources.search_policy',
    'sources.search_workers',
    'sources.site_mining',
    'sources.skill_discovery',
    'sources.social_discovery',
    'sources.source_identity',
    'sources.source_stats',
    # L2 recommendation
    'recommendation.__init__',
    'recommendation.generation.__init__',
    'recommendation.generation.evidence_preparation',
    'recommendation.generation.material_pool',
    'recommendation.generation.skill_generation',
    'recommendation.quality.__init__',
    'recommendation.quality.card_publication',
    'recommendation.quality.editorial',
    'recommendation.quality.evidence_quality',
    'recommendation.quality.preference_policy',
    'recommendation.quality.publication',
    'recommendation.reading.__init__',
    'recommendation.reading.behavior_feedback',
    'recommendation.reading.card_copy',
    'recommendation.reading.card_presentation',
    'recommendation.reading.engagement',
    'recommendation.reading.handoff',
    'recommendation.reading.reading',
    'recommendation.reading.small_tasks',
    'recommendation.rules.__init__',
    'recommendation.rules.candidate_rules',
    'recommendation.rules.diversity',
    'recommendation.rules.feed_ranking',
    # L3 todos
    'todos.__init__',
    'todos.todo_generation',
    'todos.todo_projection',
    'todos.todo_rules',
    'todos.todo_store',
    'todos.todo_views',
    # L4 feed
    'feed.__init__',
    'feed.card_store',
    'feed.feed_inventory',
    'feed.refill_continuation',
    'feed.refill_queue',
    'feed.refill_worker',
    'feed.skill_cache',
    # L5 app
    'app.__init__',
    'app.application',
    'app.cli',
    'app.cli_locale',
    'app.diagnostics',
    'app.installation',
    'app.localization',
    'app.pipeline_inspector',
    'app.skill_cli',
    'app.skill_display',
    'app.web_feed',
)


def default_destination():
    # CODEX_HOME is an explicit user override; otherwise use the current user skill directory.
    base = Path(os.environ['CODEX_HOME']).expanduser()/'skills' if os.environ.get('CODEX_HOME') else Path.home()/'.agents'/'skills'
    return base/'tide'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(destination):
    marker = destination/MARKER
    if not marker.exists():
        marker = destination/'.zhigeng-install.json'
    if destination.is_symlink() or not marker.is_file() or marker.is_symlink():
        raise ValueError('The destination is not an installer-managed Tide skill. Use another --dest.')
    manifest = json.loads(marker.read_text(encoding='utf-8'))
    if manifest.get('name') not in ('tide', 'zhigeng') or manifest.get('formatVersion') != 1 or not isinstance(manifest.get('files'), dict):
        raise ValueError('Invalid installation manifest.')
    changed = []
    for name, expected in manifest['files'].items():
        relative = PurePosixPath(name)
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('The installation manifest contains an invalid path.')
        path = destination/relative
        if path.is_symlink() or not path.is_file() or digest(path) != expected:
            changed.append(name)
    return manifest, changed


def build(stage):
    for name in RESOURCES:
        source = ROOT/'skills'/'tide'/name
        if source.is_symlink() or not source.is_file():
            raise ValueError('Skill resources are missing. Use the complete repository, not a standalone SKILL.md.')
        target = stage/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    shutil.copy2(ROOT/'LICENSE', stage/'LICENSE')
    runtime = stage/'scripts'/'runtime'/'tide'
    runtime.mkdir(parents=True)
    # An explicit source allowlist excludes personal helper scripts as well as
    # environments, caches, sessions, browser assets and repository metadata.
    for module in RUNTIME_MODULES:
        relative = Path(*module.split('.')).with_suffix('.py')
        source = ROOT/'src/tide'/relative
        if source.is_symlink(): raise ValueError('Runtime source must not be a symbolic link.')
        target = runtime/relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    shutil.copy2(ROOT/'src/tide/app/messages-en.json', runtime/'app/messages-en.json')
    text = (ROOT/'pyproject.toml').read_text(encoding='utf-8')
    version = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    files = {p.relative_to(stage).as_posix(): digest(p) for p in stage.rglob('*') if p.is_file()}
    manifest = {'name': 'tide', 'formatVersion': 1, 'version': version[1] if version else 'unknown', 'files': files}
    (stage/MARKER).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    # Catch missing runtime dependencies before installing or replacing anything.
    result = subprocess.run([sys.executable, '-B', str(stage/'scripts'/'tide.py'), 'doctor', '--runtime-only'],
                            cwd=stage, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=15)
    if result.returncode or not json.loads(result.stdout).get('ok'):
        raise ValueError('The built skill failed its self-check. The existing installation is unchanged.')
    probe = subprocess.run([sys.executable, '-B', str(stage/'scripts'/'tide.py'),
                            '--data-dir', str(stage.parent/'probe-state'), '--settings-dir', str(stage.parent/'probe-settings'),
                            'prepare', '--history', 'off', '--external', 'off'],
                           cwd=stage, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=15)
    if probe.returncode or not json.loads(probe.stdout).get('id'):
        raise ValueError('The skill runtime is incomplete. The existing installation is unchanged.')
    return manifest


def install(destination, update=False):
    destination = Path(os.path.abspath(destination.expanduser()))
    if destination.exists() or destination.is_symlink():
        check(destination)
        if not update:
            raise ValueError('Tide is already installed. Use --update to preserve a backup and upgrade.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    with tempfile.TemporaryDirectory(prefix='.tide-stage-', dir=destination.parent) as tmp:
        stage = Path(tmp)/'tide'
        stage.mkdir()
        manifest = build(stage)
        # Rename on the same filesystem; preserve all local edits and extra files in a backup.
        if destination.exists():
            backup = destination.parent/('.tide-backup-'+uuid.uuid4().hex[:12])
            destination.rename(backup)
        try:
            stage.rename(destination)
        except OSError:
            if backup and not destination.exists(): backup.rename(destination)
            raise
    return {'installed': str(destination), 'version': manifest['version'], 'files': len(manifest['files']),
            'backup': str(backup) if backup else None,
            'next': 'In your client (Codex, Trae or TraeX), invoke $tide to get recommendations. In Codex, you can also type /tide and select Tide. Send it again for another batch. Reload Skills or open a new chat only if Tide is not listed.',
            'assistantHint': 'Finish with a short usage tip in the user\'s language. Do not start recommendations just to demonstrate installation.'}


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            try: stream.reconfigure(encoding='utf-8', errors='replace')
            except (OSError, ValueError): pass
    if sys.version_info < (3, 10):
        print('Installing Tide requires Python 3.10 or newer.', file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dest', type=Path, default=default_destination(), help='Full skill installation directory, including the final tide component')
    parser.add_argument('--update', action='store_true', help='Upgrade a managed installation, preserving the old directory as a sibling backup')
    parser.add_argument('--check', action='store_true', help='Check the current installation without changing it')
    args = parser.parse_args()
    try:
        if args.check:
            manifest, changed = check(args.dest.expanduser())
            print(json.dumps({'ok': not changed, 'installed': str(args.dest.expanduser()),
                              'version': manifest['version'], 'changedFiles': changed}, ensure_ascii=False))
            return int(bool(changed))
        print(json.dumps(install(args.dest, args.update), ensure_ascii=False))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
