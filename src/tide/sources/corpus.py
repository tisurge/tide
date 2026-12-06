"""Compose public RSS, open social search, keyword, and skills.sh discovery without legacy Pipeline."""
from pathlib import Path
from tide.sources.discovery import DiscoveryStore
from tide.sources.keyword_sources import KeywordSources
from tide.sources.material_quality import search_request
from tide.sources.skill_discovery import SkillsShSource
from tide.sources.social_discovery import CombinedDiscoveryStore, OpenDiscoveryStore


def build_discovery_store(directory, settings, model=None, request=None):
    """Build public RSS + optional open/keyword + skills.sh discovery store."""
    directory = Path(directory)
    cfg = settings or {}
    skills = SkillsShSource(directory) if cfg.get('external', True) else None
    if cfg.get('socialSearch') and model is not None:
        rss = DiscoveryStore(directory, sites=None if cfg.get('siteMining', False) else False, request=request)
        return CombinedDiscoveryStore(
            rss,
            OpenDiscoveryStore(directory, lambda queries: model.search_public(search_request(queries, directory)),
                               keywords=KeywordSources(directory)),
            skills=skills,
        )
    return DiscoveryStore(
        directory,
        sites=None if cfg.get('siteMining', False) else False,
        request=request,
        skills=skills,
    )
