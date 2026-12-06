"""Explicit Web runtime and session/source services, constructed when serving begins."""
import threading

from tide.app.application import Application
from tide.app.web_feed import WebFeedService
from tide.core.cache_control import activity, control, paused
from tide.core.providers import detect_provider
from tide.sessions.remote_sessions import RemoteSessionStore
from tide.sessions.session_store import SessionStore
from tide.sources.previews import PreviewStore
from tide.sources.site_mining import SiteStore
from tide.sources.source_stats import SourceStats

ENGAGEMENT_MINUTES = 5


class WebRuntime:
    def __init__(self, directory=None):
        self.application = Application(directory)
        self.recommendations = WebFeedService(self.application)
        self.epoch_lock = threading.Lock()
        self.epoch = control(self.recommendations.directory).get('epoch')
        self.rebuild_services()

    def rebuild_services(self):
        self.remote = RemoteSessionStore(self.recommendations.directory)
        self.sessions = SessionStore(
            remote=self.remote,
            settings=self.recommendations.settings,
            directory=self.recommendations.directory / 'session-context',
        )
        self.previews = PreviewStore(self.recommendations.directory)
        self.sites = SiteStore(self.recommendations.directory)
        self.stats = SourceStats(self.recommendations.directory)

    def sync_cache_epoch(self):
        epoch = control(self.recommendations.directory).get('epoch')
        if epoch == self.epoch:
            return
        with self.epoch_lock:
            if epoch == self.epoch:
                return
            self.remote.close()
            self.rebuild_services()
            self.epoch = epoch

    def close(self):
        self.remote.close()
        self.application.feed.close()

    def mine_sites(self, cfg):
        """Record sanitized local session hosts when siteMining is explicitly enabled; never probes network automatically."""
        if paused(self.recommendations.directory) or not cfg.get('siteMining', False):
            return
        try:
            with self.sessions.lock:
                sessions = list(self.sessions.details.values())
            self.sites.observe(sessions, cfg)
        except (OSError, ValueError, TypeError, KeyError):
            pass

    def mark_topic(self, topic_id, stage):
        ids = self.recommendations.card_external_ids(topic_id)
        try:
            self.stats.mark(ids, stage)
        except (OSError, ValueError, TypeError, KeyError):
            pass

    def observe_engagement(self, cfg=None):
        """Rule-based closed loop over the scan just made: what happened in sessions started from a card."""
        try:
            with self.sessions.lock:
                sessions = list(self.sessions.details.values())
            for topic_id, ids in self.recommendations.observe_sessions(sessions, cfg).items():
                self.stats.mark(ids, 'engaged', self.recommendations.card_external_sources(topic_id))
        except (OSError, ValueError, TypeError, KeyError):
            pass

    def generate_from_history(self, automatic=False, request=None):
        # One persistent worker path for all clients. Auto checks do not deliver cards.
        if automatic:
            self.application.automatic_refill(request or {})
        else:
            self.application.refill(request or {})
        return self.recommendations.public(request)

    def setup_state(self):
        scanned = {'sessions': [], 'providers': []} if paused(self.recommendations.directory) else self.sessions.scan(120)
        cfg = self.recommendations.settings.get()
        self.observe_engagement(cfg)
        projects = {s.get('projectKey') or s.get('cwd') or s['project']: s['project'] for s in scanned['sessions']}
        return {
            'settings': cfg, 'detection': detect_provider(cfg), 'providers': scanned['providers'],
            'projects': [{'id': k, 'name': v} for k, v in projects.items()],
            'suggestedIds': [], 'sessions': scanned['sessions'], **self.sources_state(),
        }

    def sources_state(self):
        from tide.sources.catalog import editorial_feeds
        cfg = self.recommendations.settings.get()
        return {
            'catalog': [
                {'id': f[0], 'name': f[1], 'category': f[2], 'url': f[3], 'enabled': f[0] not in cfg['disabledFeeds']}
                for f in editorial_feeds(self.application.language(observe=False)['language'])
            ],
            'discoveredSources': self.sites.public(),
            'sourceStats': self.stats.table(),
        }

    def background(self, stop):
        minutes = 0
        while not stop.wait(60):
            minutes += 1
            if paused(self.recommendations.directory):
                continue
            try:
                with activity(self.recommendations.directory):
                    self.sync_cache_epoch()
                    self.background_tick(minutes)
            except ValueError:
                pass

    def background_tick(self, minutes):
        cfg = self.recommendations.settings.get()
        if cfg.get('remoteSessions'):
            try:
                self.remote.snapshot(cfg)
            except Exception:
                pass
        if minutes % ENGAGEMENT_MINUTES == 0:
            try:
                self.sessions.scan(120)
                self.observe_engagement(cfg)
            except (OSError, ValueError, TypeError):
                pass
        if cfg['external'] and (minutes == 1 or minutes % 60 == 0):
            from tide.sources.discovery import DiscoveryStore
            DiscoveryStore(self.recommendations.directory).load(wait_seconds=0)
        if cfg['autoGenerate']:
            try:
                self.generate_from_history(automatic=True)
            except (ValueError, OSError):
                pass
