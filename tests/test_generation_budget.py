import tempfile
import unittest
from pathlib import Path
from tide.app.application import Application
from tide.core.generation_budget import reserve, public

class BudgetTests(unittest.TestCase):
    def test_shared_and_idempotent_reservations(self):
        with tempfile.TemporaryDirectory() as directory:
            app=Application(Path(directory))
            app.settings.set('dailyLimit',2)
            reserve(app.feed,'one','cards')
            reserve(app.feed,'one','cards')
            reserve(app.todos,'two','todos')
            with self.assertRaises(ValueError):reserve(app.feed,'three','review')
            self.assertEqual(public(app.feed.state(),app.settings.get())['used'],2)
            self.assertEqual(app.status({'history':'off'})['budget']['used'],2)

if __name__=='__main__':unittest.main()
