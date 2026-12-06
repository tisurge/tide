#!/usr/bin/env python3
"""Run Tide's skill_cli entrypoint from a source checkout."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent/'src'))
from tide.app.skill_cli import main
if __name__ == '__main__':
    raise SystemExit(main())
