"""Isolated replay through the production quality, publication and delivery services."""
import copy
import json
import time
from pathlib import Path
from tide.app.application import Application
from tide.core.settings import write_json
from tide.recommendation.generation.skill_generation import INSTRUCTIONS, SCHEMA, writer_materials
from tide.recommendation.quality.publication import checked_publish


def replay(material, cfg, model, directory, language='en', context=None):
    app = Application(Path(directory))
    app.settings.update({**cfg, 'autoGenerate':False, 'sources':[], 'external':False,
                         'defaults':{**cfg['defaults'],'language':language,'history':'off'}})
    request = app.request({'history':'off','external':'off','language':language,'types':['knowledge']})
    batch = app.prepare(str(directory), history='off', external='off', limit=1,
                        materials={'materials':[material]}, context=context)
    batch['cacheScope'] = app.feed.scope(request)
    batch['requestCriteria'] = request
    # Preserve the actual classification used by the writer, after import normalization.
    for m in batch['materials']:
        if m['url'] == material['url'] and material.get('content'): m['content'] = material['content']
    write_json(app.feed.directory/'batches'/(batch['id']+'.json'), batch)
    items = batch['materials']
    if not items: return {'status':'no_material','seconds':0}
    payload = {
        'requested': 1, 'preferencePolicy': {'rules': []},
        'configuredPreferences': {'prefer': [], 'less': [], 'exclude': []},
        'mode': 'learn', 'understanding': [], 'installedSkills': [],
        'currentContext': '', 'sessions': batch['sessions'],
        'materials': writer_materials(items, limit=1), 'past': [],
        'requestCriteria': {'types': ['knowledge'], 'topics': [], 'excludeTopics': [], 'language': language, 'userMessage': ''},
    }
    prompt = INSTRUCTIONS + '\n' + json.dumps(payload, ensure_ascii=False)
    schema = copy.deepcopy(SCHEMA)
    schema['properties']['candidates'].update(minItems=0, maxItems=1)
    started = time.monotonic()
    try:
        raw, resolved = model(prompt,schema,'card-replay')
        published = checked_publish(app.feed, batch['id'], raw, batch['preferencePolicy'],
                                    model, request, items, batch['cacheScope'])
        delivery = app.recommend(request, refill=False)
        cards = published['cards']
        return {'status':'delivered' if delivery['cards'] else 'rejected', 'model':resolved,
                'seconds':round(time.monotonic()-started,3), 'published':len(cards),
                'delivered':len(delivery['cards']), 'rejections':published.get('rejections',{}),
                'title':cards[0]['title'] if cards else '', 'hook':cards[0]['hook'] if cards else '',
                'evidenceChecked':bool(cards and cards[0].get('evidenceSupport'))}
    except (OSError,ValueError,RuntimeError):
        return {'status':'failed','seconds':round(time.monotonic()-started,3)}
