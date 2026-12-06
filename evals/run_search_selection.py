"""Opt-in live retrieval/selection comparison; never writes recommendation cards."""
import argparse
import json
import sys
import time
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--source-root', type=Path, default=Path(__file__).resolve().parents[1])
parser.add_argument('--provider', choices=['codex', 'traex'], required=True)
parser.add_argument('--query', action='append', required=True)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
sys.path.insert(0, str(args.source_root.resolve()/'src'))
from tide.core.settings import DEFAULTS
from tide.core.providers import ModelClient
from tide.sources.social_discovery import search_materials
from tide.sources.article_text import ArticleStore
from tide.sources.material_quality import screen

args.output.mkdir(parents=True, exist_ok=False)
client = ModelClient({**DEFAULTS, 'provider':args.provider,
                      'model':'gpt-6-luna' if args.provider == 'codex' else '', 'reasoningEffort':'low'})
report = client.search_public(args.query)
materials = search_materials(report['results'], time.time(), open_web=True)
materials = ArticleStore(args.output).enrich(materials)
selected, decisions = screen(materials, client, args.output)
report.update(selectedSources=[{k:m.get(k) for k in ('title','url','materialQuality')} for m in selected],
              postFetchDecisions=decisions)
report.update(requestedTopics=args.query, calls=client.calls,
              scope='Live public retrieval and source selection only; no writing or personal sessions. Search results may change between runs.')
(args.output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
print(json.dumps({'provider':args.provider,'results':len(report['results']),
                  'searches':report['searchCount'], 'workers':[{k:w.get(k) for k in
                  ('channel','status','returnedCount','qualifiedCount','error')} for w in report['workers']]}), flush=True)
assert any(w['status']=='completed' for w in report['workers']), 'Every live search failed'
