# Bootstrap a released bundle or checkout without requiring system Python.
$ErrorActionPreference = 'Stop'
$installer = Join-Path $PSScriptRoot 'install.py'
if (!(Test-Path $installer)) { $installer = Join-Path $PSScriptRoot 'src/tide/app/installation.py' }
if (!(Test-Path $installer)) { throw 'Use install.ps1 from the extracted Tide release or complete checkout.' }
$root = if ($env:TIDE_INSTALL_ROOT) { $env:TIDE_INSTALL_ROOT } else { Join-Path $HOME '.local/share/tide-install' }
for ($i = 0; $i -lt $args.Count; $i++) {
    if ($args[$i] -eq '--root') { $i++; if ($i -ge $args.Count) { throw '--root requires a path' }; $root = $args[$i] }
    elseif ($args[$i] -like '--root=*') { $root = $args[$i].Substring(7) }
}
if ($root -eq '~') { $root = $HOME }
elseif ($root.StartsWith('~/') -or $root.StartsWith('~\')) { $root = Join-Path $HOME $root.Substring(2) }
$uv = Get-Command uv -ErrorAction SilentlyContinue
if ($uv) { $uvCommand = $uv.Source } else {
    $uvDir = Join-Path $root 'tools'
    $uvCommand = Join-Path $uvDir 'uv.exe'
    if (!(Test-Path $uvCommand)) {
        $oldDir = $env:UV_INSTALL_DIR
        $oldModify = $env:UV_NO_MODIFY_PATH
        try {
            $env:UV_INSTALL_DIR = $uvDir
            $env:UV_NO_MODIFY_PATH = '1'
            Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
        } finally {
            $env:UV_INSTALL_DIR = $oldDir
            $env:UV_NO_MODIFY_PATH = $oldModify
        }
    }
}
$env:TIDE_UV = $uvCommand
$oldCache = $env:UV_CACHE_DIR
$oldPython = $env:UV_PYTHON_INSTALL_DIR
$oldUtf8 = $env:PYTHONUTF8
$result = 1
try {
    $env:UV_CACHE_DIR = Join-Path $root 'cache/uv'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $root 'python'
    $env:PYTHONUTF8 = '1'
    & $uvCommand run --no-project --python 3.12 $installer --bundle $PSScriptRoot @args
    $result = $LASTEXITCODE
} finally {
    $env:UV_CACHE_DIR = $oldCache
    $env:UV_PYTHON_INSTALL_DIR = $oldPython
    $env:PYTHONUTF8 = $oldUtf8
}
exit $result
