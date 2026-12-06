import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.app.application import Application
from tide.core.job_history import archive, HISTORY_LIMIT
from tide.core.settings import write_json


class JobHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.app = Application(Path(self.tmp.name))
        self.request = self.app.request({'project': self.tmp.name, 'history': 'off', 'external': 'off'})
        self.launch = lambda _: SimpleNamespace(pid=os.getpid())

    def test_archives_replaced_runs_and_redacts_payloads(self):
        self.request['context'] = {'secret': 'PRIVATE TRANSCRIPT'}
        first = self.app.feed.refill(self.request, self.launch)
        self.app.feed.job_update(first['id'], status='completed', finishedAt=time.time(), generated=4)
        second = self.app.feed.refill(self.request, self.launch)
        result = Application(self.app.directory).jobs()
        self.assertEqual([r['id'] for r in result['active']], [second['id']])
        self.assertEqual([r['id'] for r in result['history']], [first['id']])
        self.assertNotIn('PRIVATE TRANSCRIPT', json.dumps(result))
        self.assertEqual(result['history'][0]['generated'], 4)

    def test_cancel_is_idempotent_and_worker_cannot_overwrite(self):
        job = self.app.feed.refill(self.request, self.launch)
        self.assertEqual(self.app.cancel_job(job['id'])['status'], 'cancelled')
        self.assertEqual(self.app.cancel_job(job['id'])['status'], 'cancelled')
        self.assertIsNone(self.app.feed.job_update(job['id'], status='completed'))
        self.assertEqual(self.app.jobs()['active'], [])
        self.assertEqual(self.app.jobs()['history'][0]['status'], 'cancelled')
        with self.assertRaises(ValueError): self.app.cancel_job('missing')

    def test_todo_cancellation_is_not_overwritten_by_completion(self):
        request = {**self.request, 'history': 'project'}
        job = self.app.todos.refresh(request, self.launch)
        def update(*args, **kwargs):
            self.app.cancel_job(job['id'])
            return {'accepted': 99}
        with patch('tide.todos.todo_generation.update', side_effect=update):
            self.app.todos.run_job(job['id'])
        rows = self.app.jobs()['history']
        self.assertEqual(rows[0]['status'], 'cancelled')
        self.assertNotIn('accepted', rows[0])
        next_job = self.app.todos.refresh(request, self.launch)
        self.assertNotEqual(job['id'], next_job['id'])
        self.assertEqual(self.app.jobs()['history'][0]['id'], job['id'])

    def test_lists_other_scopes_without_consuming_cards(self):
        first = self.app.feed.refill(self.request, self.launch)
        second = self.app.feed.refill({**self.request, 'project': self.tmp.name+'/other'}, self.launch)
        before = self.app.feed.state()['exposures']
        self.assertEqual({r['id'] for r in self.app.jobs()['active']}, {first['id'], second['id']})
        self.assertEqual(before, self.app.feed.state()['exposures'])

    def test_retention_and_invalid_limits(self):
        state = {}
        for i in range(HISTORY_LIMIT+2):
            archive(state, {'id':str(i), 'createdAt':i, 'status':'completed'}, 'refill')
        self.assertEqual(len(state['jobHistory']), HISTORY_LIMIT)
        self.assertEqual(state['jobHistory'][0]['id'], '2')
        for limit in (0, 501, True, '10'):
            with self.assertRaises(ValueError): self.app.jobs(limit)

    def test_dead_todo_is_persisted_as_failure(self):
        request = {**self.request, 'history': 'project'}
        job = self.app.todos.refresh(request, self.launch)
        with patch('tide.todos.todo_store.os.kill', side_effect=ProcessLookupError):
            result = self.app.jobs()
        self.assertEqual(result['history'][0]['status'], 'failed')
        self.assertIn('finishedAt', result['history'][0])

if __name__ == '__main__': unittest.main()
