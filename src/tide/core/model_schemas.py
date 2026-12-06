"""Model-output contracts shared by independent runtime features.

Schemas are data definitions: importing them starts no model, store or pipeline.
"""
CARD_POOLS = ['继续深挖', '连接新发现', '自由探索']


def obj(properties):
    return {'type': 'object', 'additionalProperties': False, 'properties': properties, 'required': list(properties)}


def arr(items):
    return {'type': 'array', 'items': items}


STRING = {'type': 'string'}
QUOTE = {'type': 'string', 'minLength': 10, 'maxLength': 180}
REF = obj({'session_id': STRING, 'quote': QUOTE})
WEBREF = obj({'web_id': STRING, 'quote': QUOTE})
# Strict structured output needs every property listed as required; validation
# still treats a missing or malformed opening as absent (older cards, legacy runner).
OPENING = obj({'intent': {**STRING, 'description': 'The first thing the reader wants to understand about the source or session itself; do not infer projects or work.'},
               'questions': {**arr(STRING), 'maxItems': 5,
                             'description': 'Explain the source itself: context, question, method, results and limits. At most one neutral open question at the end; do not infer how the user will apply it.'},
               'notes': {**arr(STRING), 'maxItems': 3}, 'readSource': {'type': 'boolean'}})
TOPIC_SCHEMA = obj({'candidates': arr(obj({**{k: STRING for k in ['title', 'hook', 'why']},
    'direction': {'type': 'string', 'enum': CARD_POOLS}, 'category': STRING,
    'readerProfile': obj({'domain': STRING, 'level': {'type':'string','enum':['introductory','familiar','advanced']}, 'evidence': arr(REF)}),
    'value': {'type': 'number'}, 'references': arr(REF), 'externalReferences': arr(WEBREF), 'opening': OPENING}))})
PROFILE_SCHEMA = obj({'summaries': arr(obj({'session_id': STRING, 'theme': STRING, 'keywords': arr(STRING), 'privateTerms': arr(STRING),
    'exploration': obj({'focus': STRING, 'quote': STRING}),
    'knowledge': arr(obj({'domain': STRING, 'level': {'type':'string','enum':['beginner','intermediate','advanced']}, 'keywords':arr(STRING), 'quote':STRING})),
    'facts': arr(obj({'kind': {'type': 'string', 'enum': ['问题', '用户结论', '助手建议', '明确待探索']},
                      'text': STRING, 'role': {'type': 'string', 'enum': ['user', 'assistant']}, 'quote': STRING}))}))})

