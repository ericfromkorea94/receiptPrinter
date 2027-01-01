"""Run in backend container; external Jira writes are mocked, DB schema is isolated."""
import sys
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import Mock
sys.path.insert(0, '/app')
from app import get_db
from keep_import import import_notes


class KeepImportTests(unittest.TestCase):
    def setUp(self):
        self.schema = 'keep_test_' + uuid.uuid4().hex
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute('CREATE SCHEMA ' + self.schema)
                cur.execute('CREATE TABLE ' + self.schema + '.print_jobs (title TEXT,printed_by TEXT,status TEXT,sort_order INTEGER,jira_key TEXT,jira_type TEXT)')
        self.cfg = SimpleNamespace(ticket_mode='TASK')
        self.create = Mock(return_value='TEST-1')
        self.note = {'id': 'note-1', 'title': 'A note', 'text': 'Body'}

    def db(self):
        conn = get_db()
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.schema)
        conn.commit()
        return conn

    def tearDown(self):
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute('DROP SCHEMA ' + self.schema + ' CASCADE')

    def run_import(self, email='test@example.invalid', note=None):
        return import_notes(email, [note or self.note], self.db, lambda email: self.cfg, self.create)

    def test_repeat_is_deduplicated_and_body_is_preserved(self):
        self.assertEqual(self.run_import()[0]['status'], 'created')
        self.assertEqual(self.run_import()[0]['status'], 'already_seen')
        self.create.assert_called_once()
        self.assertEqual(self.create.call_args.kwargs['description'], 'Body\n\nGoogle Keep: https://keep.google.com/#NOTE/note-1')
        self.assertFalse(self.create.call_args.kwargs['add_to_board'])
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT status,jira_key FROM print_jobs')
                self.assertEqual(cur.fetchall(), [('backlog', 'TEST-1')])

    def test_uncertain_result_never_retries_jira(self):
        self.create.side_effect = TimeoutError()
        self.assertEqual(self.run_import()[0]['status'], 'unknown')
        self.assertEqual(self.run_import()[0]['status'], 'already_seen')
        self.create.assert_called_once()

    def test_owner_isolation_and_title_fallback(self):
        note = dict(self.note, title='', text='First line\nSecond line')
        self.run_import(note=note)
        self.run_import(email='other@example.invalid', note=note)
        self.assertEqual(self.create.call_count, 2)
        self.assertEqual(self.create.call_args.args[0], 'First line')


if __name__ == '__main__':
    unittest.main()
