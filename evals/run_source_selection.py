"""Compare source selection without card writing, using an immutable public pool.

Run once per revision/provider with the SAME --fixtures file. The report includes
every verdict and evidence, not only a pass count or the surviving cards.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--source-root', type=Path, default=Path(__file__).resolve().parents[1])
parser.add_argument('--fixtures', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--provider', choices=['codex', 'traex'], required=True)
args = parser.parse_args()
sys.path.insert(0, str(args.source_root.resolve()/'src'))
from tide.core.settings import DEFAULTS
from tide.core.providers import ModelClient
from tide.sources.material_quality import screen

materials = json.loads(args.fixtures.read_text())
if not isinstance(materials, list) or not materials:
    parser.error('Fixtures must be a non-empty JSON list.')
args.output.mkdir(parents=True, exist_ok=False)
for i, material in enumerate(materials):
    material['id'] = str(i)
    material.pop('materialQuality', None)
model = ModelClient({**DEFAULTS, 'provider':args.provider,
                     'model':'gpt-6-luna' if args.provider == 'codex' else '', 'reasoningEffort':'low'})
ready, decisions = screen(materials, model, args.output)
by_id = {r['id']:r for r in decisions}
report = {'fixtureDigest':hashlib.sha256(args.fixtures.read_bytes()).hexdigest(),
          'provider':args.provider, 'calls':model.calls, 'accepted':len(ready),
          'scope':'Source selection only; no writing, personal sessions or retrieval.',
          'sources':[{'title':m['title'], 'url':m['url'],
                      'expected':m.get('expect'), 'decision':by_id.get(m['id'])} for m in materials]}
(args.output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
for row in report['sources']:
    print(json.dumps(row, ensure_ascii=False), flush=True)
assert all(row['decision'] and row['decision'].get('verdict') != 'unreviewed' for row in report['sources']), 'Incomplete source evaluation'
assert all((row['decision']['verdict']=='accept') == (row['expected']=='keep')
           for row in report['sources'] if row['expected'] in ('keep','drop')), 'Keep/drop expectation failed; see full report'
