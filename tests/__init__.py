"""Tide regression bootstrap for source imports and child process checks."""
import os
import sys
from pathlib import Path
root = Path(__file__).resolve().parents[1]
paths = [str(root/'src'), str(root/'tests')]
sys.path[:0] = paths
os.environ['PYTHONPATH'] = os.pathsep.join([*paths, *filter(None, [os.environ.get('PYTHONPATH')])])
