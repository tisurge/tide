#!/usr/bin/env python3
"""Run from this checkout or an installed, self-contained skill snapshot."""
import sys
from pathlib import Path


def main():
    if sys.version_info < (3, 10):
        print('Tide requires Python 3.10 or newer.', file=sys.stderr)
        return 1
    bundle = Path(__file__).resolve().parent/'runtime'
    if (bundle/'tide'/'skill_cli.py').is_file():
        sys.path.insert(0, str(bundle))
        from tide.skill_cli import main as run
    else:
        root = next(
            (p for p in Path(__file__).resolve().parents
             if (p/'src/tide/app/skill_cli.py').is_file() and (p/'pyproject.toml').is_file()),
            None,
        )
        if root is None:
            print('The Skill runtime is missing. Run scripts/install_skill.py from the checkout; copying SKILL.md alone is insufficient.', file=sys.stderr)
            return 1
        sys.path.insert(0, str(root/'src'))
        from tide.app.skill_cli import main as run
    return run()


if __name__ == '__main__':
    raise SystemExit(main())
