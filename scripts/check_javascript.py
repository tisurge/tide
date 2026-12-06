"""Syntax-check every shipped script using Node (development dependency only)."""
import subprocess
from pathlib import Path
for path in sorted((Path(__file__).resolve().parents[1]/'src/tide/web/static').glob('*.js')):
    subprocess.run(['node','--check',str(path)],check=True)
