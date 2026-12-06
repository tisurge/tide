#!/usr/bin/env python3
"""Build and verify distributable artifacts in a new, isolated directory (no model calls)."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import venv
import zipfile
import tarfile
from pathlib import Path
from release_bundle import bundles, checksums, audit, source_files, verify_source

ROOT=Path(__file__).resolve().parents[1]

def run(args,cwd,env):
    result=subprocess.run([str(a) for a in args],cwd=cwd,env=env,capture_output=True,
                          text=True,encoding='utf-8',errors='replace',timeout=180)
    if result.returncode:
        raise RuntimeError('Command failed: '+str(args[0])+'\n'+result.stdout[-3000:]+'\n'+result.stderr[-3000:])
    return result.stdout


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    folder=args.output.resolve() if args.output else Path(tempfile.mkdtemp(prefix='tide-release-'))
    if args.output: folder.mkdir(parents=True,exist_ok=False)
    env={**os.environ,'TIDE_DATA_DIR':str(folder/'data'),'PYTHONUTF8':'1'}
    env.pop('PYTHONPATH',None)
    run([sys.executable,ROOT/'scripts/check_repository_language.py'],ROOT,env)
    artifacts=folder/'dist'
    run([sys.executable,'-m','build','--no-isolation','--outdir',artifacts],ROOT,env)
    wheel=next(artifacts.glob('*.whl'))
    with zipfile.ZipFile(wheel) as archive:
        names=archive.namelist()
        assert any(n.endswith('/LICENSE') for n in names), 'Missing license'
        assert not any('/tests/' in n or '/.local/' in n or '/__pycache__/' in n for n in names), 'Private/development payload in wheel'
    sdist = next(artifacts.glob('*.tar.gz'))
    with tarfile.open(sdist) as archive:
        assert not any(set(n.split('/')) & {'.git','.local','.env','__pycache__'} for n in archive.getnames())
        assert all(m.isfile() or m.isdir() for m in archive.getmembers()), 'Unexpected sdist link or special file'
        assert all(not Path(m.name).is_absolute() and '..' not in Path(m.name).parts for m in archive.getmembers())
        archive.extractall(folder/'unpacked-sdist', **({'filter':'data'} if hasattr(tarfile,'data_filter') else {}))
    sdist_root = next((folder/'unpacked-sdist').iterdir())
    verify_source(sdist_root)
    run([sys.executable,sdist_root/'scripts/try_sample.py','--help'],folder,env)
    install=folder/'standalone-skill'
    run([sys.executable,ROOT/'scripts/install_skill.py','--dest',install],folder,env)
    run([sys.executable,ROOT/'scripts/install_skill.py','--dest',install,'--check'],folder,env)
    skill=[sys.executable,install/'scripts/tide.py']
    health=json.loads(run([*skill,'doctor','--runtime-only'],folder,env))
    assert health['ok']
    skill_zip,source_zip=bundles(install,artifacts,health['version'])
    for bundle,label in ((skill_zip,'unpacked-skill'),(source_zip,'unpacked-source')):
        unpack=folder/label
        with zipfile.ZipFile(bundle) as archive: archive.extractall(unpack)
        if label=='unpacked-skill':
            run([sys.executable,ROOT/'scripts/install_skill.py','--dest',unpack/'tide','--check'],folder,env)
        else:
            verify_source(unpack/'tide')
            run([sys.executable,unpack/'tide/scripts/try_sample.py','--help'],folder,env)
            run([sys.executable,unpack/'tide/scripts/install_skill.py','--dest',folder/'source-skill'],folder,env)
    environment=folder/'wheel-env';venv.EnvBuilder(with_pip=True).create(environment)
    python=environment/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    run([python,'-m','pip','install','--no-deps',wheel],folder,env)
    command=[python,'-m','tide.cli']
    assert json.loads(run([*command,'doctor','--runtime-only'],folder,env))['ok']
    # Rebuild from the actual sdist, outside the original checkout, then install
    # that wheel into the isolated environment as a separate packaging path.
    sdist_wheels = folder/'sdist-wheels'
    run([sys.executable,'-m','pip','wheel','--no-deps','--no-build-isolation',
         '--wheel-dir',sdist_wheels,sdist],folder,env)
    run([python,'-m','pip','install','--no-deps','--force-reinstall',
         next(sdist_wheels.glob('*.whl'))],folder,env)
    assert json.loads(run([*command,'doctor','--runtime-only'],folder,env))['ok']
    # Cross-entrypoint reads from the same isolated root; never read the user's sessions.
    for key,value in [('sources','[]'),('external','false'),('defaults.history','off'),
                      ('defaults.types','["knowledge"]'),('codexExecutable',str(folder/'missing-codex'))]:
        run([*skill,'config','set',key,value],folder,env)
    run([*skill,'profile','light'],folder,env)
    assert json.loads(run([*command,'config','get'],folder,env))['generation']['stockTarget']==5
    run([*skill,'refill'],folder,env)
    deadline=time.monotonic()+30
    while True:
        jobs=json.loads(run([*command,'jobs'],folder,env))
        if not jobs['active']:break
        if time.monotonic()>deadline: raise RuntimeError('Detached empty-input worker did not exit.')
        time.sleep(.2)
    assert jobs['history'], 'No detached completion recorded'
    assert all(not j.get('generated') and not j.get('modelCalls') for j in jobs['history']), 'Empty-input worker attempted model generation'
    delivery=json.loads(run([*skill,'show','--no-refill'],folder,env))
    assert not delivery['cards']
    checksums(artifacts)
    report={'wheel':wheel.name,'standaloneIntegrity':True,'wheelImports':True,
            'sourceArchiveInstalls':True,'sdistInstalls':True,'sourceDocumentationLinks':True,'skillArchiveIntegrity':True,
            'detachedEmptyInputCompleted':True,'modelCalls':0,
            'repositoryLanguage':True,
            'sourceAudit':audit(source_files()),
            'platform':sys.platform,'python':sys.version.split()[0]}
    (folder/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({'output':str(folder),**report}))

if __name__=='__main__':main()
