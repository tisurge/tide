"""Warm show must not import generation/network stacks."""
import subprocess
import sys
import unittest


class DeliveryImportTests(unittest.TestCase):
    def test_spread_cards_and_inventory_skip_provider_and_http_stacks(self):
        script = r'''
import sys
from tide.recommendation.rules.diversity import spread_cards, publisher
assert "tide.core.providers" not in sys.modules, sorted(m for m in sys.modules if m.startswith("tide."))
assert "tide.sources.content_selection" not in sys.modules
assert "tide.sources.article_text" not in sys.modules
assert "tide.sources.material_quality" not in sys.modules
from tide.feed.feed_inventory import inventory, ExposureIndex
from tide.recommendation.quality.preference_policy import eligible, score, current_policy
assert "tide.core.providers" not in sys.modules
assert "tide.sources.content_selection" not in sys.modules
assert "tide.sources.article_text" not in sys.modules
assert "tide.sessions.session_context" not in sys.modules
assert current_policy({}, 's', {'prefer': [], 'less': [], 'exclude': []}) is None
assert score({'preferenceAssessment': {'score': 1}}) == 1
assert eligible({'preferenceAssessment': {'blocked': False}})
# Delivery-only helpers stay usable without the screening stack.
cards = [{"id": "a", "title": "One", "category": "x", "editorialReview": {}, "externalReferences": [], "interestIds": []},
         {"id": "b", "title": "Two", "category": "y", "editorialReview": {}, "externalReferences": [], "interestIds": []}]
assert [c["id"] for c in spread_cards(cards)] == ["a", "b"]
assert publisher({"url": "https://example.com/path"}) == "example.com"
assert "tide.core.providers" not in sys.modules
assert "tide.sources.content_selection" not in sys.modules
assert "tide.sources.material_quality" not in sys.modules
'''
        completed = subprocess.run([sys.executable, '-B', '-c', script], capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)

    def test_feedback_terms_and_rank_skip_article_fetch_stack(self):
        script = r'''
import sys
from tide.recommendation.rules.feed_ranking import terms
assert "tide.sources.content_selection" not in sys.modules
assert "tide.sources.article_text" not in sys.modules
assert "alpha" in terms("alpha beta")
from tide.recommendation.reading.behavior_feedback import rank, history
state = {"cards": [
    {"id": "c1", "title": "Ready", "hook": "x", "category": "a", "editorialReview": {}, "externalReferences": [], "interestIds": []},
    {"id": "c2", "title": "Also", "hook": "y", "category": "b", "editorialReview": {}, "externalReferences": [], "interestIds": [], "feedback": "liked"},
], "todos": {}, "behavior": {}}
# No behavior rows and only legacy feedback on c2: history stays bounded.
past = history(state)
assert [c["id"] for c in past] == ["c2"]
cards = [c for c in state["cards"] if c["id"] == "c1"]
ranked = rank(cards, state)
assert [c["id"] for c in ranked] == ["c1"]
assert "tide.sources.article_text" not in sys.modules
assert "tide.core.providers" not in sys.modules
'''
        completed = subprocess.run([sys.executable, '-B', '-c', script], capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)

    def test_content_selection_semantic_helpers_skip_article_text(self):
        script = r'''
import sys
from tide.sources.content_selection import semantic, same_subject, overlap
assert semantic({"content": {"kind": "case"}}).get("kind") == "case"
assert not same_subject({"content": {"topic": "alpha"}}, {"content": {"topic": "beta"}})
assert overlap({"content": {"topic": "cast iron"}}, {"content": {"topic": "cast iron"}}, "topic")
assert "tide.sources.article_text" not in sys.modules
assert "tide.core.providers" not in sys.modules
'''
        completed = subprocess.run([sys.executable, '-B', '-c', script], capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)

    def test_warm_recommend_skips_session_archive_and_fetch_stacks(self):
        script = r'''
import sys, tempfile
from pathlib import Path
from tide.app.application import Application
root = Path(tempfile.mkdtemp())
app = Application(root/"settings", root/"state")
app.recommend({"count": 1, "project": str(root), "history": "off", "external": "off"}, refill=False)
blocked = [m for m in sys.modules if m.startswith("tide.") and any(x in m for x in (
    "providers", "article_text", "content_selection", "material_quality", "session_context"))]
assert not blocked, blocked
'''
        completed = subprocess.run([sys.executable, '-B', '-c', script], capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)


if __name__ == '__main__':
    unittest.main()
