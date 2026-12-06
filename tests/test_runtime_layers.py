"""Foundation contracts: stores and schemas do not pull in generation facades."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from tide.core.ledger import LedgerStore
from tide.core.settings import write_json


class RuntimeLayerTests(unittest.TestCase):
    def test_foundations_import_without_generation_or_recommendation_facades(self):
        script = '''import importlib,json,sys
importlib.import_module(sys.argv[1])
print(json.dumps([name for name in ('tide.recommendation.generation.pipeline','tide.web.server') if name in sys.modules]))
'''
        for name in ('tide.core.ledger','tide.core.model_schemas','tide.sessions.session_evidence','tide.sessions.session_selection','tide.sessions.session_store','tide.todos.todo_store','tide.sessions.supplied_inputs','tide.recommendation.rules.candidate_rules',
                     'tide.core.feed_policy','tide.feed.card_store','tide.feed.feed_inventory','tide.core.job_registry','tide.feed.refill_queue','tide.feed.skill_cache'):
            with self.subTest(module=name):
                result=subprocess.run([sys.executable,'-c',script,name],capture_output=True,text=True,check=True)
                self.assertEqual(json.loads(result.stdout),[])

    def test_transaction_rolls_back_and_parallel_processes_do_not_lose_updates(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=LedgerStore(root,root)
            store.save({'cards':[],'counter':0})
            before=store.path.read_bytes()
            with self.assertRaises(RuntimeError):
                with store.transaction() as state:
                    state['counter']=999
                    raise RuntimeError('abort')
            self.assertEqual(store.path.read_bytes(),before)
            script='''from tide.core.ledger import LedgerStore
import sys
store=LedgerStore(sys.argv[1],sys.argv[1])
for _ in range(10):
    with store.transaction() as state:state['counter']+=1
'''
            def update(_):
                subprocess.run([sys.executable,'-c',script,str(root)],capture_output=True,text=True,check=True)
            with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(update,range(4)))
            self.assertEqual(store.state()['counter'],40)

    def test_todo_store_has_no_recommendation_preparation_or_publication(self):
        from tide.todos.todo_store import TodoStore
        with tempfile.TemporaryDirectory() as directory:
            store=TodoStore(directory,directory)
            self.assertIsInstance(store,LedgerStore)
            self.assertFalse(hasattr(store,'prepare'));self.assertFalse(hasattr(store,'publish'))
            self.assertEqual(store.state(),{'cards':[],'jobs':{},'todoJobs':{}})

    def test_cache_and_generation_do_not_import_each_other(self):
        script = "import importlib,sys; importlib.import_module(sys.argv[1]); assert sys.argv[2] not in sys.modules"
        for module, forbidden in (('tide.feed.skill_cache','tide.recommendation.generation.skill_generation'), ('tide.recommendation.generation.skill_generation','tide.feed.skill_cache')):
            with self.subTest(module=module):
                subprocess.run([sys.executable, '-c', script, module, forbidden], capture_output=True, text=True, check=True)

    def test_server_import_does_not_construct_runtime(self):
        script = "import tide.web.server as server; assert server._runtime is None"
        subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, check=True)

    def test_layered_runtime_has_no_internal_source_import_cycles(self):
        import runpy
        root = Path(__file__).resolve().parents[1]
        check = runpy.run_path(str(root/'scripts/check_architecture.py'))
        self.assertEqual(check['import_cycles'](root/'src'), [])
