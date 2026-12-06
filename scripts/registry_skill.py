"""Build a portable registry Skill with lazy installation of the shared runtime."""
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESOURCES = ('SKILL.md', 'agents/openai.yaml', 'references/commands.md', 'references/workflows.md')

POSIX = '''#!/bin/sh
set -eu
export PYTHONUTF8=1
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
skill=$(CDPATH= cd -- "$here/.." && pwd)
skill_real=$(CDPATH= cd -- "$here/.." && pwd -P)
tide_command="${TIDE_COMMAND:-$HOME/.local/bin/tide}"
if [ -z "${TIDE_COMMAND:-}" ]; then
    install_root="${TIDE_INSTALL_ROOT:-$HOME/.local/share/tide-install}"
    manifest="$install_root/install.json"
    fast_python="$install_root/current/bin/python"
    case "$skill$skill_real" in
        *\\"*|*\\\\*) ;;
        *)
            if [ -f "$manifest" ] && [ -x "$tide_command" ]; then
                installed_version=""
                installed_python=""
                registered=0
                in_skills=0
                while IFS= read -r line || [ -n "$line" ]; do
                    case "$line" in
                        *'"skills": []'*|*'"externalSkills": []'*)
                            in_skills=0
                            ;;
                        *'"skills": ['*|*'"externalSkills": ['*)
                            in_skills=1
                            ;;
                        *']'*)
                            in_skills=0
                            ;;
                        *'"version": "'*'"'*)
                            v=${line#*\\"version\\": \\"}
                            installed_version=${v%%\\"*}
                            ;;
                        *'"python": "'*'"'*)
                            p=${line#*\\"python\\": \\"}
                            installed_python=${p%%\\"*}
                            ;;
                        "    \\"$skill\\""|"    \\"$skill\\","|"    \\"$skill_real\\""|"    \\"$skill_real\\",")
                            if [ "$in_skills" = 1 ]; then
                                registered=1
                            fi
                            ;;
                    esac
                done < "$manifest"
                if [ ! -x "$fast_python" ] && [ -n "$installed_python" ] && [ -x "$installed_python" ]; then
                    fast_python="$installed_python"
                fi
                if [ "$registered" = 1 ] && [ -n "$installed_version" ] && [ -x "$fast_python" ]; then
                    c1=${installed_version%%.*}; crest=${installed_version#*.}
                    c2=${crest%%.*}; c3=${crest#*.}
                    minimum_version="@VERSION@"
                    m1=${minimum_version%%.*}; mrest=${minimum_version#*.}
                    m2=${mrest%%.*}; m3=${mrest#*.}
                    version_ok=1
                    if [ "$installed_version" = "$crest" ] || [ "$crest" = "$c3" ]; then version_ok=0; fi
                    case "$c3" in *.*) version_ok=0 ;; esac
                    case "$c1$c2$c3" in ''|*[!0-9]*) version_ok=0 ;; esac
                    if [ "$version_ok" = 1 ]; then
                        if [ "$c1" -gt "$m1" ] || { [ "$c1" -eq "$m1" ] && [ "$c2" -gt "$m2" ]; } || { [ "$c1" -eq "$m1" ] && [ "$c2" -eq "$m2" ] && [ "$c3" -ge "$m3" ]; }; then
                            TIDE_INSTALL_ROOT="$install_root" exec "$fast_python" -B -m tide.skill_cli "$@"
                        fi
                    fi
                fi
            fi
            ;;
    esac
fi
version=$({ "$tide_command" --version 2>/dev/null || true; } | awk '{print $2}')
# Reuse a newer core too: an older registry snapshot must not downgrade it.
if ! printf '%s\\n' "$version" | awk -v minimum="@VERSION@" '
    { if (NF == 0) exit 1; n=split($1,a,"."); split(minimum,b,".");
      if (n != 3) exit 1;
      for(i=1;i<=3;i++){if(a[i]+0>b[i]+0)exit 0;if(a[i]+0<b[i]+0)exit 1} }
' || ! "$tide_command" _register-skill "$skill" >/dev/null 2>&1; then
    sh "$here/package/install.sh" --external-skill "$skill" >&2
fi
exec "$tide_command" skill "$@"
'''

POWERSHELL = '''$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$skill = (Resolve-Path (Split-Path $PSScriptRoot -Parent)).Path
if (-not $env:TIDE_COMMAND) {
    $installRoot = if ($env:TIDE_INSTALL_ROOT) { $env:TIDE_INSTALL_ROOT } else { Join-Path $HOME '.local/share/tide-install' }
    $manifestPath = Join-Path $installRoot 'install.json'
    $commandPath = Join-Path $HOME '.local/bin/tide.cmd'
    if ((Test-Path $manifestPath) -and (Test-Path $commandPath)) {
        try {
            $state = Get-Content -Raw -Encoding UTF8 $manifestPath | ConvertFrom-Json
            if ($state.python -and (Test-Path $state.python) -and ([version]$state.version -ge [version]'@VERSION@') -and ($state.externalSkills -contains $skill)) {
                $env:TIDE_INSTALL_ROOT = $installRoot
                & $state.python -B -m tide.skill_cli @args
                exit $LASTEXITCODE
            }
        } catch {}
    }
}
$command = if ($env:TIDE_COMMAND) { $env:TIDE_COMMAND } else { Join-Path $HOME '.local/bin/tide.cmd' }
$ready = $false
if (Test-Path $command) {
    try {
        $versionLine = (& $command --version 2>$null | Select-Object -Last 1)
        $installed = if ($null -ne $versionLine) { ([string]$versionLine).Trim() -replace '^tide ', '' } else { '' }
        $ready = $LASTEXITCODE -eq 0 -and [version]$installed -ge [version]'@VERSION@'
    } catch { $ready = $false }
}
if ($ready) {
    try { & $command _register-skill $skill 2>$null | Out-Null; $ready = $LASTEXITCODE -eq 0 } catch { $ready = $false }
}
if (!$ready) {
    & (Join-Path $PSScriptRoot 'package/install.ps1') --external-skill $skill | ForEach-Object { [Console]::Error.WriteLine([string]$_) }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
& $command skill @args
exit $LASTEXITCODE
'''


def build_registry_skill(destination, wheel, version):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    for name in RESOURCES:
        text = (ROOT/'skills/tide'/name).read_text(encoding='utf-8')
        text = text.replace('python3 <skill-dir>/scripts/tide.py', 'sh "<skill-dir>/scripts/tide.sh"')
        text = text.replace('Requires Python 3.10+.', 'The launcher automatically prepares the shared Tide runtime on first use.')
        text = text.replace('Python 3.10+; ', '')
        if name == 'SKILL.md':
            text = text.replace('# Tide\n', '# Tide\n\nCommands below use macOS/Linux syntax. On Windows, replace\n'
                                '`sh "<skill-dir>/scripts/tide.sh"` with\n'
                                '`powershell -ExecutionPolicy Bypass -File "<skill-dir>/scripts/tide.ps1"`.\n'
                                'Resolve `<skill-dir>` from this file. The launcher installs or updates the\n'
                                'shared program automatically, without adding Skills to other clients.\n'
                                'Registry-managed Skill files remain owned by the registry.\n', 1)
        path = destination/name; path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    scripts = destination/'scripts'; scripts.mkdir()
    (scripts/'tide.sh').write_text(POSIX.replace('@VERSION@', version), encoding='utf-8')
    (scripts/'tide.ps1').write_text(POWERSHELL.replace('@VERSION@', version), encoding='utf-8')
    package = scripts/'package'; package.mkdir()
    for name in ('install.sh', 'install.ps1'): shutil.copy2(ROOT/name, package/name)
    shutil.copy2(ROOT/'src/tide/app/installation.py', package/'install.py')
    shutil.copy2(wheel, package/Path(wheel).name)
    shutil.copy2(ROOT/'LICENSE', destination/'LICENSE')
    return destination
