"""Compatibility import; implementation lives in tide.app.skill_cli."""
import importlib
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
module = importlib.import_module('tide.app.skill_cli')
if __name__ == '__main__':
    raise SystemExit(module.main())
sys.modules[__name__] = module
