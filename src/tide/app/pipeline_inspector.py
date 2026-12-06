"""Read-only, allowlisted inspection of persisted pipeline artifacts."""
import json
import os
import re
import sqlite3
import threading
from pathlib import Path
from contextlib import contextmanager

_CACHE_LOCK = threading.Lock()
_JSON_CACHE = {}
_FOLDER_CACHE = {}
_RESULT_ORDER = (
    'user-synthesis.json', 'user-understanding.json', 'analyses', 'transcripts',
    'selected_imports.json', 'targeted-discoveries.json', 'keyword-discoveries.json',
    'open-discoveries.json', 'skills-sh-discoveries.json', 'discoveries.json', 'social-discoveries.json',
    'material-quality.json', 'article-excerpts.json', 'cards', 'todos',
    'deliveries', 'feedbackEvents', 'selectionEvents', 'web', 'exposures', 'source-stats.json',
)

STAGES = [
    ('sources', '采集', 'Sources', '会话与公开素材', 'Sessions and public material'),
    ('understanding', '理解', 'Understanding', '画像、分块分析与语言', 'Profiles, chunk analysis and language'),
    ('selection', '准备素材', 'Prepare material', '正文、取样与使用记录', 'Excerpts, sampling and usage'),
    ('generation', '生成', 'Generation', '输入批次、任务与预算', 'Input batches, jobs and budget'),
    ('delivery', '交付', 'Delivery', '卡片、待办与交付回执', 'Cards, todos and receipts'),
    ('feedback', '反馈', 'Feedback', '曝光、评价与来源效果', 'Exposures, feedback and source results'),
]
FILES = {
    'user-synthesis.json': ('understanding','跨会话工作流与主题','Cross-session synthesis'),
    'user-understanding.json': ('understanding','兴趣与需求','Interests and needs'),
    'material-quality.json': ('selection','素材质检结论','Source quality decisions'),
    'material-pool.json': ('selection','素材取样与使用','Material sampling and usage'),
    'discoveries.json': ('sources','订阅素材','Feed material'),
    'social-discoveries.json': ('sources','社交搜索','Social search'),
    'open-discoveries.json': ('sources','公开科技发现','Public tech discovery'),
    'skills-sh-discoveries.json': ('sources','公开技能发现','Public skills'),
    'targeted-discoveries.json': ('sources','定向搜索','Targeted search'),
    'keyword-discoveries.json': ('sources','关键词搜索','Keyword search'),
    'discovered-sources.json': ('sources','发现的来源','Discovered sources'),
    'article-excerpts.json': ('selection','正文摘录','Article excerpts'),
    'private-names.json': ('selection','隐私名称过滤','Private-name filters'),
    'site-denylist.json': ('selection','来源排除','Source exclusions'),
    'language-state.json': ('understanding','语言检测证据','Language evidence'),
    'context-state.json': ('understanding','会话覆盖与版本','Session coverage and revisions'),
    'source-stats.json': ('feedback','来源效果','Source performance'),
    'source-images.json': ('delivery','来源预览图缓存','Source preview cache'),
    'selected_imports.json': ('sources','导入会话','Imported sessions'),
}
LEDGER = {
    'behavior':('feedback','行为信号','Behavior signals'),
    'feedbackEvents':('feedback','反馈时间线','Feedback timeline'),
    'selectionEvents':('feedback','选卡记录','Card selections'),
    'preferencePolicies':('selection','偏好规则与证据','Preference rules and evidence'),
    'cards':('delivery','全部卡片记录','All saved cards'), 'todos':('delivery','会话待办','Session todos'),
    'deliveries':('delivery','交付回执','Delivery receipts'), 'exposures':('feedback','曝光记录','Exposure ledger'),
    'web':('feedback','网页反馈与互动','Web feedback and interactions'),
    'todoScans':('understanding','待办扫描进度','Todo scan checkpoints'),
    'todoCoverage':('understanding','待办覆盖范围','Todo coverage'),
    'jobs':('generation','推荐任务记录','Refill jobs'), 'todoJobs':('generation','待办任务记录','Todo jobs'),
    'jobHistory':('generation','任务归档','Run archive'),
    'budgetReservations':('generation','生成预算记录','Generation budget'),
}
SECRET_KEYS = {'apikey','api_key','authorization','password','access_token','refresh_token','secret','credential'}


def clean(value):
    if isinstance(value,dict): return {k: '[redacted]' if k.lower() in SECRET_KEYS else clean(v) for k,v in value.items()}
    if isinstance(value,list): return [clean(v) for v in value]
    return value


class PipelineInspector:
    def __init__(self, directory, state_directory):
        self.root, self.state = Path(directory).resolve(), Path(state_directory).resolve()

    def registry(self):
        result = {}
        def add(key, path, info, **extra):
            # A cache symlink must not turn this into an arbitrary-file reader.
            base = self.state if extra.get('storage') == 'skill' else self.root
            if not path.resolve().is_relative_to(base) or path.is_symlink(): return
            result[key] = dict(id=key,path=path,stage=info[0],label=info[1],labelEn=info[2],**extra)
        for storage, base in [('shared',self.root),('skill',self.state)]:
            for name, info in FILES.items(): add(storage+':'+name,base/name,info,storage=storage)
        for key, info in LEDGER.items(): add('ledger:'+key,self.state/'tide.db',info,storage='skill',field=key)
        for table, label, en in [('transcripts','会话快照','Session snapshots'),('memory_inputs','已有会话摘要','Existing conversation summaries'),('analyses','分块理解','Chunk understanding'),('understood_work','事项状态依据','Task state evidence'),('revisions','会话版本','Session revisions')]:
            add('sqlite:'+table,self.root/'session-context/sessions.sqlite3',('sources' if table=='transcripts' else 'understanding',label,en),storage='shared',table=table)
        for storage, base, folder, info in [('skill',self.state,'batches',('generation','生成输入批次','Generation input batches')),
                                             ('shared',self.root,'remote-sessions',('sources','远程会话缓存','Remote session cache'))]:
            add(storage+':'+folder,base/folder,info,storage=storage,folder=True)
        return result

    def _json(self, path):
        stat = path.stat()
        if stat.st_size > 64*1024*1024: raise ValueError('Cache exceeds the 64 MiB inspection limit.')
        cache_key = str(path.resolve())
        sig = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        with _CACHE_LOCK:
            cached = _JSON_CACHE.get(cache_key)
            if cached is not None and cached[0] == sig:
                return cached[1]
        with path.open(encoding='utf-8') as stream: data = json.load(stream)
        if path.name == 'user-understanding.json' and isinstance(data, dict):
            items = {}
            for scope, product in data.items():
                for item in product.get('items', []) if isinstance(product, dict) else []:
                    key = item.get('id')
                    if key not in items or item.get('updated','') > items[key].get('updated',''):
                        items[key] = item
            data = {'items':sorted(items.values(),key=lambda o:o.get('updated',''),reverse=True), 'scopes':data}
        elif path.name == 'user-synthesis.json' and isinstance(data, dict):
            flat = []
            for scope, product in data.items():
                if not isinstance(product, dict):
                    continue
                updated_at = product.get('updatedAt')
                for wf in product.get('workflows') or ():
                    if isinstance(wf, dict):
                        flat.append({**wf, 'kind': 'workflow', 'title': wf.get('name') or wf.get('id') or '',
                                     'scope': scope, **({'updatedAt': updated_at} if updated_at else {})})
                for th in product.get('themes') or ():
                    if isinstance(th, dict):
                        flat.append({**th, 'kind': 'theme', 'title': th.get('name') or th.get('id') or '',
                                     'scope': scope, **({'updatedAt': updated_at} if updated_at else {})})
                for proj in product.get('activeProjects') or ():
                    if isinstance(proj, dict):
                        flat.append({**proj, 'kind': 'active_project',
                                     'title': proj.get('project') or proj.get('name') or proj.get('id') or '',
                                     'scope': scope, **({'updatedAt': updated_at} if updated_at else {})})
            flat.sort(key=lambda row: (int(row.get('distinctSessions') or 0), str(row.get('lastSeen') or '')), reverse=True)
            data = {'items': flat, 'scopes': data}
        cleaned = clean(data)
        with _CACHE_LOCK:
            if len(_JSON_CACHE) >= 64:
                _JSON_CACHE.pop(next(iter(_JSON_CACHE)))
            _JSON_CACHE[cache_key] = (sig, cleaned)
        return cleaned

    @staticmethod
    def _scan_folder(path):
        stat = path.stat()
        root_resolved = path.resolve()
        cache_key = str(root_resolved)
        sig = (stat.st_ino, stat.st_mtime_ns)
        with _CACHE_LOCK:
            cached = _FOLDER_CACHE.get(cache_key)
            if cached is not None and cached[0] == sig:
                return cached[1]
        entries = []
        with os.scandir(path) as it:
            for entry in it:
                if not entry.name.endswith('.json') or entry.is_symlink():
                    continue
                p = Path(entry.path)
                if not p.resolve().is_relative_to(root_resolved):
                    continue
                fstat = entry.stat(follow_symlinks=False)
                entries.append((entry.name, p, fstat.st_size, fstat.st_mtime))
        entries.sort(key=lambda row: row[3], reverse=True)
        total_bytes = sum(row[2] for row in entries)
        latest_mtime = entries[0][3] if entries else stat.st_mtime
        summary = (entries, len(entries), total_bytes, latest_mtime)
        with _CACHE_LOCK:
            if len(_FOLDER_CACHE) >= 16:
                _FOLDER_CACHE.pop(next(iter(_FOLDER_CACHE)))
            _FOLDER_CACHE[cache_key] = (sig, summary)
        return summary

    @contextmanager
    def _db(self, path):
        db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)
        try:
            db.execute('PRAGMA query_only=ON')
            yield db
        finally: db.close()

    @staticmethod
    def _module_for(item):
        if item.get('stage') == 'sources' and re.search(r'transcripts|selected_imports|remote-sessions', item.get('id', '')):
            return 'understanding'
        return {
            'sessions': 'understanding', 'understanding': 'understanding',
            'search': 'sources', 'sources': 'sources', 'selection': 'sources',
            'generation': 'generation', 'delivery': 'generation', 'feedback': 'feedback',
        }.get(item.get('stage'), 'generation')

    def overview(self, bootstrap_stage=None):
        datasets=[]
        documents={}
        for entry in self.registry().values():
            path=entry['path']; item={k:v for k,v in entry.items() if k not in ('path','field','table','folder')}
            item.update(file=str(path.relative_to(self.state if entry['storage']=='skill' else self.root)),status='missing',count=0,bytes=0)
            try:
                if path.exists():
                    stat=path.stat();item.update(status='ready',bytes=stat.st_size,updatedAt=stat.st_mtime)
                    if entry.get('folder'):
                        _, count, total_bytes, latest_mtime = self._scan_folder(path)
                        item.update(count=count, bytes=total_bytes, updatedAt=latest_mtime)
                    elif 'table' in entry:
                        with self._db(path) as db:
                            exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(entry['table'],)).fetchone()
                            if exists: item['count']=db.execute('SELECT count(*) FROM '+entry['table']).fetchone()[0]
                            else: item['status']='missing'
                    elif 'field' in entry:
                        from tide.core.ledger import LedgerStore
                        data = LedgerStore(self.state, self.root).inspect_section(entry['field'])
                        if data is None:
                            item['status'] = 'missing'
                            data = {}
                        item['entryPath'] = []
                        item['count'] = len(data) if isinstance(data, (dict, list)) else 1
                    else:
                        if path not in documents: documents[path]=self._json(path)
                        data=documents[path]
                        item['entryPath'] = []
                        if isinstance(data, dict):
                            for container in ('items', 'articles'):
                                if isinstance(data.get(container), (list, dict)):
                                    item['entryPath'] = [container]
                                    data = data[container]
                                    break
                        item['count']=len(data) if isinstance(data,(dict,list)) else 1
            except (OSError,ValueError,sqlite3.Error): item.update(status='unreadable',error='Cache cannot currently be read; retry or inspect the local file.')
            datasets.append(item)
        result = {'stages':[dict(id=a,label=b,labelEn=c,description=d,descriptionEn=e) for a,b,c,d,e in STAGES],
                  'datasets':datasets,'readOnly':True}
        if bootstrap_stage in ('understanding', 'sources', 'generation', 'feedback'):
            candidates = [
                d for d in datasets
                if self._module_for(d) == bootstrap_stage
                and d.get('status') == 'ready' and d.get('count', 0) > 0
                and d['id'].split(':', 1)[-1] in _RESULT_ORDER
            ]
            if candidates:
                candidates.sort(key=lambda d: _RESULT_ORDER.index(d['id'].split(':', 1)[-1]))
                first = candidates[0]
                try:
                    result['initialDataset'] = first['id']
                    result['initialPage'] = self.inspect(first['id'], list(first.get('entryPath') or []), 0, 12, '', False)
                except ValueError:
                    result.pop('initialDataset', None)
        return result

    def inspect(self, dataset, path=None, offset=0, limit=25, query='', reading=False):
        if type(reading) is not bool:raise ValueError('Invalid reading mode.')
        if reading and not path:raise ValueError('Select a record to read.')
        if dataset not in self.registry():raise ValueError('Unknown dataset.')
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=50:raise ValueError('Invalid page.')
        if not isinstance(path or [],list) or len(path or [])>32 or any(not isinstance(k,(str,int)) or isinstance(k,bool) for k in (path or [])):raise ValueError('Invalid record path.')
        if not isinstance(query,str) or len(query)>200:raise ValueError('Invalid search.')
        entry=self.registry()[dataset];file=entry['path'];path=path or []
        try:
            already_clean = False
            if 'table' in entry:
                table=entry['table'];key='path' if table=='transcripts' else 'key' if table in ('analyses','understood_work') else 'sid'
                with self._db(file) as db:
                    db.row_factory=sqlite3.Row
                    if path:
                        row=db.execute('SELECT * FROM '+table+' WHERE '+key+'=?',(str(path[0]),)).fetchone()
                        if row is None:raise ValueError('Record no longer exists.')
                        data=dict(row)
                        if 'data' in data:data['data']=json.loads(data['data'])
                        path_rest=path[1:]
                    else:
                        column='version' if table=='revisions' else 'data'
                        if query:
                            escaped = query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
                            pattern = '%' + escaped + '%'
                            where = f" WHERE ({key} LIKE ? ESCAPE '\\' OR {column} LIKE ? ESCAPE '\\')"
                            params = (pattern, pattern)
                        else:
                            where, params = '', ()
                        total=db.execute('SELECT count(*) FROM '+table+where,params).fetchone()[0]
                        rows=db.execute('SELECT * FROM '+table+where+' ORDER BY '+key+' LIMIT ? OFFSET ?',params+(limit,offset)).fetchall()
                        return dict(dataset=dataset,path=path,type='object',total=total,offset=offset,limit=limit,
                            rows=[self.row(row[key],json.loads(row['data']) if 'data' in row.keys() else dict(row)) for row in rows])
            elif entry.get('folder'):
                entries, _, _, _ = self._scan_folder(file)
                files = {name: p for name, p, _, _ in entries}
                if path:
                    if path[0] not in files:raise ValueError('Record no longer exists.')
                    data=self._json(files[path[0]]);path_rest=path[1:];already_clean=True
                else:
                    data={name:{'file':name,'bytes':sz,'updatedAt':mt} for name, _, sz, mt in entries};path_rest=[];already_clean=True
            elif 'field' in entry:
                from tide.core.ledger import LedgerStore
                raw_section = LedgerStore(self.state, self.root).inspect_section(entry['field'])
                data = clean(raw_section if raw_section is not None else {})
                already_clean = True
                path_rest = path
            else:
                data=self._json(file);already_clean=True
                path_rest=path
            if not already_clean:
                data=clean(data)
            for part in path_rest:
                data=data[int(part)] if isinstance(data,list) else data[part]
            if not already_clean:
                data=clean(data)
            if reading:return reading_document(data)
            if isinstance(data,(dict,list)):
                rows=list(data.items()) if isinstance(data,dict) else list(enumerate(data))
                if query:rows=[(k,v) for k,v in rows if query.casefold() in (str(k)+' '+json.dumps(v,ensure_ascii=False)).casefold()]
                return dict(dataset=dataset,path=path,type='object' if isinstance(data,dict) else 'array',total=len(rows),offset=offset,limit=limit,rows=[self.row(k,v) for k,v in rows[offset:offset+limit]])
            text=data if isinstance(data,str) else json.dumps(data,ensure_ascii=False)
            return dict(dataset=dataset,path=path,type='text',total=len(text),offset=offset,limit=12000,text=text[offset:offset+12000])
        except (OSError,sqlite3.Error,json.JSONDecodeError,KeyError,IndexError,TypeError) as error:
            raise ValueError('Cache or record cannot currently be read. Refresh and retry.') from error

    @staticmethod
    def row(key,value):
        value=clean(value)
        label=str(key);preview=''
        if isinstance(value,dict):
            for field in ('title','subject','name','summary','text','hook','url','status'):
                if isinstance(value.get(field),str) and value[field]:label=value[field][:160];break
            preview=' · '.join(f'{k}: {str(v)[:120]}' for k,v in list(value.items())[:6] if not isinstance(v,(dict,list)))
        elif not isinstance(value,list):preview=str(value)[:300]
        view = presentation(value)
        if view.get('title'): label = view['title']
        return {'key':key,'label':label[:200],'preview':preview[:500], 'view':view,
                'type':'object' if isinstance(value,dict) else 'array' if isinstance(value,list) else 'value',
                'size':len(value) if isinstance(value,(dict,list,str)) else None}


def presentation(value):
    """Bounded display fields, never a substitute for the complete raw drill-down."""
    value = clean(value)
    if isinstance(value, list) and value and isinstance(value[0], dict):
        entries = [v for v in value if isinstance(v, dict)]
        titles = [str(v.get('subject') or v.get('title') or v.get('text') or '')[:160] for v in entries]
        return {'kind':'insight', 'title':next((t for t in titles if t), ''),
                'text':next((str(v['text'])[:400] for v in entries if isinstance(v.get('text'), str)), ''),
                'tags':list(dict.fromkeys(str(v.get('kind') or v.get('type') or '') for v in entries))[:6],
                'facts':[t for t in titles[1:4] if t], 'stats':{'count':len(value)}}
    if not isinstance(value, dict):
        return {'kind':'collection' if isinstance(value,list) else 'value',
                'text': str(value)[:1200] if not isinstance(value,list) else '',
                'count':len(value) if isinstance(value,list) else None}
    data = value
    kind = 'record'
    if isinstance(value.get('profile'),dict): data=value['profile'];kind='profile'
    elif isinstance(value.get('content'),dict): data=value['content'];kind='insight'
    elif 'messages' in value: kind='session'
    elif isinstance(value.get('at'),dict): kind='metric'
    elif 'channel' in value and 'at' in value: kind='event'
    elif 'status' in value: kind='task'
    elif 'hook' in value or 'presentation' in value: kind='card'
    elif 'url' in value and ('title' in value or 'text' in value): kind='article'
    elif value.get('kind') in ('workflow', 'theme', 'active_project'): kind='insight'
    elif 'related' in value or ('subject' in value and 'text' in value): kind='insight'
    def first(*keys):
        return next((str(data[k])[:1200] for k in keys if isinstance(data.get(k),(str,int,float)) and not isinstance(data[k],bool) and str(data[k])), '')
    title=first('title','theme','subject','topic','name','project','file')
    if not title and kind in ('task','metric','event'): title=first('source','project','stage','channel')
    text=first('hook','summary','description','text','gain','reason','nextStep','condition')
    tags=[]
    for key in ('keywords','categories','entities','publicTerms','toolsOrSkills'):
        if isinstance(data.get(key),list): tags += [x[:60] for x in data[key] if isinstance(x,str)][:6]
    for key in ('area','kind','cadence','activity','currentStage','direction','source','language','role'):
        if isinstance(data.get(key),str): tags.append(data[key][:60])
    facts=[]
    for key in ('facts','knowledge','learningFocus'):
        if isinstance(data.get(key),list):facts += [x[:240] for x in data[key] if isinstance(x,str)][:3]
    stats={}
    for key in ('quality','followups','userChars','activeDays','distinctSessions','distinctDays','completed','requested','count','bytes','beforeSignal','afterSignal'):
        if isinstance(data.get(key),(int,float)) and not isinstance(data[key],bool):stats[key]=data[key]
    if kind=='metric': stats.update({k:1 for k in data['at'] if k in ('pool','screened','qualified','accepted','opened','handedOff','engaged')})
    for key in ('messages','cards','sessions','materials','rules'):
        if isinstance(data.get(key),(list,dict)):stats[key]=len(data[key])
    return {'kind':kind,'title':title[:200],'text':text,'tags':list(dict.fromkeys(tags))[:8],
            'facts':facts[:4], 'stats':stats, 'status':first('status','value'),
            'source':first('source','project','cwd'), 'time':first('updatedAt','updated','createdAt','published','at','lastUsedAt','checkedAt'),
            'url':first('url'), 'quote':first('quote'), 'channel':first('channel')}


def reading_document(value):
    """A bounded, redacted record for semantic reading; raw paths remain authoritative."""
    budget = {'nodes': 1200, 'chars': 60000, 'truncated': False}
    def bounded(item, depth=0):
        if budget['nodes'] <= 0 or budget['chars'] <= 0 or depth > 12:
            budget['truncated'] = True
            return None
        budget['nodes'] -= 1
        if isinstance(item, str):
            size = min(len(item), 12000, budget['chars'])
            budget['chars'] -= size
            budget['truncated'] |= size < len(item)
            return item[:size]
        if isinstance(item, (dict, list)):
            pairs = list(item.items()) if isinstance(item, dict) else list(enumerate(item))
            output = {} if isinstance(item, dict) else []
            for key, child in pairs[:50]:
                if budget['nodes'] <= 0 or budget['chars'] <= 0:
                    budget['truncated'] = True
                    break
                result = bounded(child, depth+1)
                if isinstance(output, dict):output[key] = result
                else:output.append(result)
            budget['truncated'] |= len(pairs) > len(output)
            return output
        return item
    result = bounded(clean(value))
    return {'record': result, 'truncated': budget['truncated']}
