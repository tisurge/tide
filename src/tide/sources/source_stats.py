"""Per-source funnel: how far each source's articles get, from the pool to a Codex handoff.

A bounded local ledger of article id -> (source, first time at each stage), so counts
are distinct articles across batches; evicted articles fold into per-source totals.
The card's useful/not useful rating is the one reversible column: the ledger keeps its current value.
"""
import threading
import time

from tide.core.settings import read_json, write_json, file_lock
from tide.sources.keyword_sources import LABELS

FILE = 'source-stats.json'
LIMIT = 5000
# 'engaged': the user followed up at least once in the session a handoff started.
STAGES = ('pool', 'screened', 'qualified', 'paired', 'planned', 'accepted', 'opened', 'handedOff', 'engaged')
USER_STAGES = ('opened', 'handedOff', 'engaged')
RATINGS = ('useful', 'notUseful')
_LOCK = threading.Lock()


def source_key(item):
    supply = item.get('supplySource')
    if supply in LABELS: return LABELS[supply]
    if supply == 'skills-sh': return 'skills.sh'
    methods = item.get('discoveryMethods') or ()
    if item.get('evidenceType') == 'search-snippet' or ('search' in methods and 'subscription' not in methods):
        # Open-web results would otherwise be one row per site, including after page-excerpt enrichment.
        return '网页搜索'+('（%s）' % item['source'] if item.get('source') in ('Reddit', 'X') else '')
    return str(item.get('source') or 'Unknown source.')[:80]


def effectiveness(row):
    # Cards and user actions per screened article: screening is what a source costs. A follow-up
    # after a handoff outweighs the click that started it; not useful takes back what a card earned.
    value = (row['accepted']+row['opened']+2*row['handedOff']+3*row.get('engaged', 0)
             +2*row.get('useful', 0)-2*row.get('notUseful', 0))
    denominator = max(row.get('planned', 0), row.get('screened', 0))
    return round(max(0, value)/denominator, 3) if denominator else 0.0


class SourceStats:
    def __init__(self, directory, clock=time.time):
        self.path, self.clock = directory/FILE, clock

    def _save(self, data):
        articles = data['articles']
        if len(articles) > LIMIT:
            archived = data.setdefault('archived', {})
            for key in sorted(articles, key=lambda k: articles[k].get('last', 0))[:len(articles)-LIMIT]:
                row = articles.pop(key)
                totals = archived.setdefault(row['source'], dict.fromkeys(STAGES, 0))
                for stage in row['at']: totals[stage] = totals.get(stage, 0)+1
                if row.get('rating') in RATINGS: totals[row['rating']] = totals.get(row['rating'], 0)+1
        write_json(self.path, data)

    def record(self, materials, stages):
        """materials: id -> item; stages: stage -> ids reached in this batch. Returns this batch's funnel."""
        now, batch = round(self.clock()), {}
        with _LOCK, file_lock(self.path.parent, '.'+self.path.name+'.lock'):
            data = read_json(self.path, {})
            articles = data.setdefault('articles', {})
            for stage in STAGES:
                for wid in stages.get(stage, ()):
                    if wid not in materials: continue
                    source = source_key(materials[wid])
                    batch.setdefault(source, dict.fromkeys(STAGES, 0))[stage] += 1
                    row = articles.setdefault(wid, {'source': source, 'at': {}})
                    row['at'].setdefault(stage, now); row['last'] = now
            self._save(data)
        return batch

    def mark(self, ids, stage, sources=None):
        """A user action on a card: only articles already in the ledger count.

        sources ({id: source}, from the card ledger): a follow-up on an article evicted
        since then still counts, in that source's archived totals. The caller reports
        each card's first follow-up once, so this does not double count.
        """
        with _LOCK, file_lock(self.path.parent, '.'+self.path.name+'.lock'):
            data = read_json(self.path, {})
            articles = data.setdefault('articles', {})
            rows = [articles.get(wid) for wid in ids]
            gone = [sources[wid] for wid in ids if wid not in articles and (sources or {}).get(wid)] if stage == 'engaged' else []
            if stage not in USER_STAGES or not (any(rows) or gone): return
            for row in filter(None, rows): row['at'].setdefault(stage, round(self.clock())); row['last'] = round(self.clock())
            for source in gone:
                totals = data.setdefault('archived', {}).setdefault(source, dict.fromkeys(STAGES, 0))
                totals[stage] = totals.get(stage, 0)+1
            self._save(data)

    def rate(self, ids, value):
        """The card's current useful/not useful; '' clears it (undo)."""
        with _LOCK, file_lock(self.path.parent, '.'+self.path.name+'.lock'):
            data = read_json(self.path, {})
            rows = [row for wid in ids if (row := data.get('articles', {}).get(wid))]
            if not rows or all(row.get('rating', '') == value for row in rows): return
            for row in rows:
                if value in RATINGS: row['rating'] = value
                else: row.pop('rating', None)
                row['last'] = round(self.clock())
            self._save(data)

    def table(self):
        data = read_json(self.path, {})
        blank = lambda: dict.fromkeys(STAGES+RATINGS, 0)
        totals = {s: {**blank(), **{k: v for k, v in row.items() if k in STAGES+RATINGS}} for s, row in data.get('archived', {}).items()}
        for row in data.get('articles', {}).values():
            counts = totals.setdefault(row['source'], blank())
            for stage in row['at']:
                if stage in counts: counts[stage] += 1
            if row.get('rating') in RATINGS: counts[row['rating']] += 1
        rows = [{'source': s, **c, 'effectiveness': effectiveness(c)} for s, c in totals.items()]
        return sorted(rows, key=lambda r: (-r['effectiveness'], -r['accepted'], -r['pool'], r['source']))
