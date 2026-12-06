"""Presentation localization only; never translate evidence or user content."""
import json
import re
from functools import lru_cache
from pathlib import Path

@lru_cache(maxsize=1)
def catalog():return json.loads((Path(__file__).parent/'messages-en.json').read_text(encoding='utf-8'))

@lru_cache(maxsize=1)
def chinese_catalog():
    # Runtime diagnostics originate in English. Retain Chinese UI output and
    # recognize older persisted messages through the existing forward catalog.
    return {english:chinese for chinese,english in catalog().items() if chinese!=english}

@lru_cache(maxsize=2)
def templates(language):
    messages=catalog() if language=='en' else chinese_catalog()
    rows=[]
    for source,target in messages.items():
        parts=re.split(r'(\{[a-zA-Z_][a-zA-Z_0-9]*\})',source)
        names=[part[1:-1] for part in parts if re.fullmatch(r'\{[a-zA-Z_][a-zA-Z_0-9]*\}',part)]
        if not names or len(names)!=len(set(names)):continue
        pattern=''.join('(?P<'+part[1:-1]+'>.+?)' if part.startswith('{') and part.endswith('}') else re.escape(part) for part in parts)
        rows.append((re.compile(pattern,re.S),target))
    return rows

def text(value,language):
    if not isinstance(value,str) or language not in ('en','zh-CN'):return value
    messages=catalog() if language=='en' else chinese_catalog()
    if value in messages:return messages[value]
    for pattern,target in templates(language):
        match=pattern.fullmatch(value)
        if match:
            values=match.groupdict()
            # Provider hints are fixed application diagnostics, not upstream text.
            # Translate only these known catalog values; arbitrary parameters stay intact.
            if target.startswith(('模型 API 返回 HTTP ', 'Model API returned HTTP ')) and 'hint' in values:
                values['hint']=messages.get(values['hint'],values['hint'])
            return target.format_map(values)
    # Reverse substring replacement can corrupt unrecognized English or user
    # text (for example a title containing "First card"). Only full messages and
    # explicit templates are eligible for Chinese localization.
    if language=='zh-CN':return value
    for key in sorted(messages,key=len,reverse=True):
        if len(key)>=4:value=value.replace(key,messages[key])
    return value

def error(value,language):
    result=text(value,language)
    if language=='en' and isinstance(value,str) and value.startswith('未检测到 '):
        name=re.fullmatch(r'未检测到 ([A-Z_][A-Z0-9_]*)。请在启动 Tide 的终端设置此环境变量后重启。',value)
        if name:return f'{name.group(1)} is not set. Set this environment variable in the terminal that starts Tide, then restart.'
    if language == 'en' and isinstance(value, str) and value.startswith('还差'):
        count = re.search(r'还差 (\d+) 张', value)
        cause = ('The selected sessions yielded no evidenced user interests or work anchors; no knowledge-card writing was started.'
                 if '用户兴趣或工作线索' in value else
                 'Search and screening found no materials related to the selected sessions; no knowledge-card writing was started.'
                 if '关联这些会话的材料' in value else
                 'No additional candidates were available from the selected sessions and materials in this wave.')
        return ('Recommendation shortfall: '+count.group(1)+' cards remain. ' if count else 'Recommendation shortfall. ')+ cause
    if language=='en' and re.search('[\u3400-\u9fff]',result):
        return 'The request could not be completed. Check the options, permitted sources and local configuration, then retry.'
    return result

def progress(value, language):
    result = text(value, language)
    if language != 'en' or not re.search('[\u3400-\u9fff]', result):
        return result
    patterns = [
        (r'正在筛选公开材料中的具体知识（(\d+) 篇新材料，结果会缓存）…',
         r'Screening \1 new public articles; results will be cached.'),
        (r'已筛选 (\d+) 篇新材料，正在准备可用的知识内容…',
         r'Screened \1 new articles; preparing recommendations.'),
        (r'已完成 (\d+)/(\d+) 张话题，其他卡片正在准备…',
         r'Prepared \1/\2 cards; preparing the remaining cards.'),
    ]
    for pattern, replacement in patterns:
        if re.fullmatch(pattern, value):
            return re.sub(pattern, replacement, value)
    return 'Background preparation is in progress.'

def warning(value, language):
    result = text(value, language)
    if language == 'en' and isinstance(result, str) and re.search('[\u3400-\u9fff]', result):
        return 'Some background inputs could not be processed; other permitted inputs are still being used.'
    return result

def diagnostics(value,language):
    # Human-facing diagnostics only; titles, quotes, source names and stored records remain untouched.
    if isinstance(value,dict):return {k:([warning(x,language) for x in v] if k=='warnings' and isinstance(v,list) else (progress(v,language) if k=='message' else error(v,language)) if k in ('error','message') and isinstance(v,str) else diagnostics(v,language) if isinstance(v,(dict,list)) and k not in ('cards','todos','settings','references','externalReferences','rows','record','datasets','text') else v) for k,v in value.items()}
    if isinstance(value,list):return [diagnostics(x,language) for x in value]
    return value
