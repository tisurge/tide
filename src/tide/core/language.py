"""Bounded local language detection. Persist hashes/votes, never message text."""
import hashlib
import json
import os
import re
import time
from pathlib import Path

from tide.core.settings import file_lock, permitted_sources, read_json, write_json

LANGUAGES = ('auto', 'zh-CN', 'en')


def locale_language(value=None):
    value = value or os.environ.get('LC_ALL') or os.environ.get('LC_MESSAGES') or os.environ.get('LANG', '')
    for part in re.split(r'[,;]', value):
        tag = part.strip().lower().replace('_', '-')
        if tag.startswith('zh'):
            return 'zh-CN'
        if tag.startswith('en'):
            return 'en'
    return 'en'


def original_text(text):
    if not isinstance(text, str):
        return ''
    text = text[:16000]
    # Agent wrappers, quoted documents and code are not the user's writing.
    text = re.sub(r'<([\w-]+)[^>]*>[\s\S]*?</\1>', '', text)
    text = re.sub(r'```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)', '', text)
    text = re.sub(r'`[^`]*`|https?://\S+|\[[^\]]*\]\([^)]*\)', '', text)
    text = re.sub(r'“[^”]*”|"[^"\n]*"', '', text)
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if not line or re.match(r'^(>|\$ |Traceback|File "|\w*Error:|\d{4}-\d{2}-\d{2}|\{|\[|def |class |import |from |const |let |function |//|#include)', line):
            continue
        if len(line) > 800 or sum(line.count(x) for x in '{};=\\') > 3:
            continue
        lines.append(line)
    return ' '.join(lines)[:3000]


def vote(text):
    text = original_text(text)
    chinese = len(re.findall(r'[\u3400-\u9fff]', text))
    words = re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text)
    # Chinese prose often contains English technical terms; those are not a switch.
    if chinese >= 4 and chinese >= len(words):
        return 'zh-CN'
    if chinese == 0 and len(words) >= 6 and any(
        w.lower() in {'i', 'you', 'we', 'the', 'a', 'is', 'are', 'please', 'can', 'how', 'what', 'why', 'could', 'would', 'this', 'my'}
        for w in words
    ):
        return 'en'
    return None


def scope_key(request, cfg):
    allowed = sorted(permitted_sources(request, cfg))
    value = [allowed, sorted(cfg['excludedProjects'])]
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:24]


class LanguageStore:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.path = self.directory / 'language-state.json'

    def state(self, request, cfg):
        return read_json(self.path, {}).get(scope_key(request, cfg), {})

    def observe(self, sessions, request, cfg):
        votes = []
        for session in sorted(sessions, key=lambda s: s.get('updated', ''))[-32:]:
            messages = session.get('messages', [])
            # Generated handoff openings are user-role transport, not original user prose.
            if messages:
                first_text = str(messages[0].get('text', messages[0].get('content', '')))
                if '[tide-topic:' in first_text or '[tide-card:' in first_text:
                    messages = messages[1:]
            for message in messages[-24:]:
                if message.get('role') != 'user':
                    continue
                text = message.get('text', message.get('content', ''))
                lang = vote(text)
                if lang:
                    votes.append({'id': hashlib.sha256(text.encode()).hexdigest()[:24], 'language': lang})
        if not votes:
            return self.state(request, cfg)
        with file_lock(self.directory, '.language.lock'):
            all_state = read_json(self.path, {})
            key = scope_key(request, cfg)
            state = all_state.get(key, {})
            seen = {v['id'] for v in state.get('votes', [])}
            new = []
            for item in votes:
                if item['id'] not in seen:
                    new.append(item)
                    seen.add(item['id'])
            if not new:
                return state
            history = (state.get('votes', []) + new)[-48:]
            window = history[-12:]
            counts = {lang: sum(v['language'] == lang for v in window) for lang in ('zh-CN', 'en')}
            winner = max(counts, key=counts.get)
            confidence = counts[winner] / len(window)
            stable = state.get('language')
            if counts[winner] >= 3 and confidence >= .75 and (
                not stable or winner == stable or len(window) >= 4 and all(v['language'] == winner for v in window[-4:])
            ):
                stable = winner
            state = {**state, 'language': stable, 'confidence': round(confidence, 3), 'votes': history, 'updatedAt': time.time()}
            all_state[key] = state
            # Keep a bounded number of scope summaries.
            all_state = dict(sorted(all_state.items(), key=lambda pair: pair[1].get('updatedAt', 0))[-64:])
            write_json(self.path, all_state)
            return state

    def _conversation_key(self, raw, cfg):
        project = Path(raw.get('project') or cfg['defaults'].get('project') or '.').expanduser().resolve()
        agent = raw.get('agent') or (raw.get('execution') or {}).get('agent') or cfg['provider']
        return hashlib.sha256(json.dumps([str(project), agent]).encode()).hexdigest()[:24]

    def remember_conversation(self, raw, cfg, language):
        key = scope_key(raw, cfg)
        context = self._conversation_key(raw, cfg)
        if self.state(raw, cfg).get('conversations', {}).get(context) == language:
            return
        with file_lock(self.directory, '.language.lock'):
            all_state = read_json(self.path, {})
            state = all_state.setdefault(key, {})
            hints = state.setdefault('conversations', {})
            hints.pop(context, None)
            hints[context] = language
            state['conversations'] = dict(list(hints.items())[-64:])
            state['updatedAt'] = time.time()
            write_json(self.path, dict(sorted(all_state.items(), key=lambda item: item[1].get('updatedAt', 0))[-64:]))

    def resolve(self, raw, cfg, observe=True):
        if raw.get('language') is not None and raw['language'] not in LANGUAGES:
            raise ValueError('Language must be auto, zh-CN or en.')
        preference = raw.get('language') or cfg['defaults']['language']
        if preference in ('zh-CN', 'en'):
            return {'language': preference, 'source': 'request' if raw.get('language') else 'settings', 'preference': preference}
        host_language = raw.get('conversationLanguage')
        if host_language is not None and host_language not in ('zh-CN', 'en'):
            raise ValueError('Conversation language must be zh-CN or en.')
        state = self.state(raw, cfg)
        message = raw.get('userMessage')
        if observe and message:
            state = self.observe([{'messages': [{'role': 'user', 'text': message}]}], raw, cfg)
        current = vote(message) if message else None
        if current:
            return {'language': current, 'source': 'message', 'preference': 'auto'}
        has_chat_context = bool(
            (message and str(message).strip()) or (raw.get('currentContext') and str(raw.get('currentContext')).strip())
        )
        if host_language and has_chat_context:
            return {'language': host_language, 'source': 'conversation', 'preference': 'auto'}
        if state.get('language'):
            return {'language': state['language'], 'source': 'messages', 'preference': 'auto', 'confidence': state.get('confidence')}
        if host_language:
            return {'language': host_language, 'source': 'conversation', 'preference': 'auto'}
        remembered = state.get('conversations', {}).get(self._conversation_key(raw, cfg))
        if remembered in ('zh-CN', 'en'):
            return {'language': remembered, 'source': 'saved_conversation', 'preference': 'auto'}
        return {'language': locale_language(raw.get('locale')), 'source': 'locale', 'preference': 'auto'}
