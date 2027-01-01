"""Container integration tests; isolated PostgreSQL schema and mocked Google/Jira."""
import os
import sys
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from jose import jwt
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import RedirectResponse
sys.path.insert(0, '/app')
import app as main_app
import auth
from google_tasks import SCOPE, collect_tasks, create_router, init_tables, save_connection, sync_account


class TasksTests(unittest.TestCase):
    def setUp(self):
        self.schema = 'tasks_test_' + uuid.uuid4().hex
        with main_app.get_db() as conn:
            with conn.cursor() as cur:
                cur.execute('CREATE SCHEMA ' + self.schema)
                cur.execute('CREATE TABLE ' + self.schema + '.print_jobs (title TEXT,printed_by TEXT,status TEXT,sort_order INTEGER,jira_key TEXT,jira_type TEXT)')
        self.real_db = main_app.get_db
        self.email = 'tasks@example.invalid'
        self.cfg = SimpleNamespace(ticket_mode='TASK')
        init_tables(self.db)
        self.fastapp = FastAPI()
        self.fastapp.add_middleware(SessionMiddleware, secret_key='test-session')
        self.fastapp.include_router(create_router(self.db))
        self.fastapp.include_router(auth.router)
        self.client = TestClient(self.fastapp)
        self.headers = {'Authorization': 'Bearer ' + jwt.encode({'email': self.email}, os.environ['SECRET_KEY'], algorithm='HS256')}
        self.token = {'scope': SCOPE, 'refresh_token': 'test-refresh'}

    def db(self):
        conn = self.real_db()
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.schema)
        conn.commit()
        return conn

    def tearDown(self):
        self.client.close()
        with self.real_db() as conn:
            with conn.cursor() as cur:
                cur.execute('DROP SCHEMA ' + self.schema + ' CASCADE')

    def test_scope_and_refresh_are_required(self):
        for token in ({'scope': '', 'refresh_token': 'secret'}, {'scope': SCOPE}):
            with self.assertRaises(HTTPException):
                save_connection(self.db, self.email, token)

    def test_status_never_exposes_credentials_and_disconnect_is_isolated(self):
        save_connection(self.db, self.email, self.token)
        save_connection(self.db, 'other@example.invalid', self.token)
        self.assertIn(self.client.get('/api/google-tasks').status_code, (401,403))
        response = self.client.get('/api/google-tasks', headers=self.headers)
        self.assertTrue(response.json()['connected'])
        self.assertNotIn('test-refresh', response.text)
        self.client.delete('/api/google-tasks', headers=self.headers)
        self.assertFalse(self.client.get('/api/google-tasks', headers=self.headers).json()['connected'])
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT email FROM google_tasks_connections')
                self.assertEqual(cur.fetchall(), [('other@example.invalid',)])

    def test_pagination_all_lists_and_active_tasks_only(self):
        def serve(request):
            if request.url.path.endswith('/users/@me/lists'):
                if request.url.params.get('pageToken') == 'lists-2':
                    return httpx.Response(200, json={'items': [{'id': 'list-two', 'title': 'Two'}]})
                return httpx.Response(200, json={'items': [{'id': 'list/one', 'title': 'One'}], 'nextPageToken': 'lists-2'})
            self.assertEqual(request.url.params['showCompleted'], 'false')
            if request.url.params.get('pageToken') == 'tasks-2':
                return httpx.Response(200, json={'items': [{'id': 'sub', 'title': 'Subtask', 'parent': 'same', 'status': 'needsAction'}]})
            data = {'items': [{'id': 'same', 'title': 'Active', 'status': 'needsAction', 'notes': 'Details', 'due': '2026-11-14T00:00:00Z'},
                              {'id': 'done', 'title': 'Done', 'status': 'completed'},
                              {'id': 'deleted', 'title': 'Deleted', 'status': 'needsAction', 'deleted': True}]}
            if 'list%2Fone' in request.url.raw_path.decode():
                data['nextPageToken'] = 'tasks-2'
            return httpx.Response(200, json=data)
        with httpx.Client(transport=httpx.MockTransport(serve)) as client:
            result = collect_tasks(client)
        self.assertEqual([item['id'] for item in result], ['list/one/same', 'list/one/sub', 'list-two/same'])
        self.assertIn('Details', result[0]['text'])
        self.assertIn('2026-11-14', result[0]['text'])

    def test_sync_refreshes_and_deduplicates_without_keep_ids(self):
        save_connection(self.db, self.email, self.token)
        client = Mock()
        client.__enter__ = Mock(return_value=client)
        client.__exit__ = Mock(return_value=False)
        client.headers = {}
        client.post.return_value = httpx.Response(200, json={'access_token': 'test-access'})
        create = Mock(return_value='TEST-1')
        items = [{'id': 'list/task', 'title': 'Task', 'text': 'Description'}]
        with patch('google_tasks.httpx.Client', return_value=client), patch('google_tasks.collect_tasks', return_value=items):
            a = sync_account(self.db, lambda email:self.cfg, create, self.email, 'test-refresh')
            b = sync_account(self.db, lambda email:self.cfg, create, self.email, 'test-refresh')
        self.assertEqual((a['created'], b['created']), (1,0))
        create.assert_called_once()
        self.assertEqual(client.headers['Authorization'], 'Bearer test-access')
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT status FROM print_jobs')
                self.assertEqual(cur.fetchall(), [('backlog',)])

    def test_auth_failure_is_not_reported_as_empty_tasks(self):
        save_connection(self.db, self.email, self.token)
        client = Mock()
        client.__enter__ = Mock(return_value=client)
        client.__exit__ = Mock(return_value=False)
        client.post.return_value = httpx.Response(400, json={'error': 'invalid_grant'})
        with patch('google_tasks.httpx.Client', return_value=client):
            result = sync_account(self.db, lambda email:self.cfg, Mock(), self.email, 'test-refresh')
        self.assertEqual(result['error'], 'RECONNECT_REQUIRED')
        data = self.client.get('/api/google-tasks', headers=self.headers).json()
        self.assertIsNone(data['last_count'])
        self.assertEqual(data['last_error'], 'RECONNECT_REQUIRED')

    def test_oauth_binds_verified_google_account_to_logged_in_owner(self):
        async def redirect(request, redirect_uri, **kwargs):
            return RedirectResponse('https://accounts.google.com/?state=' + kwargs['state'])
        with patch('app.get_user_jira_cfg', return_value=self.cfg), patch.object(auth.oauth.google, 'authorize_redirect', side_effect=redirect):
            response = self.client.post('/auth/tasks/connect', headers=self.headers)
        from urllib.parse import urlparse, parse_qs
        state = parse_qs(urlparse(response.json()['url']).query)['state'][0]
        token = dict(self.token, userinfo={'email': 'wrong@example.invalid', 'email_verified': True})
        with patch.object(auth.oauth.google, 'authorize_access_token', new=AsyncMock(return_value=token)), patch('app.get_db', side_effect=self.db):
            response = self.client.get('/auth/callback', params={'state': state})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.client.get('/api/google-tasks', headers=self.headers).json()['connected'])

    def test_verified_callback_saves_connection(self):
        async def redirect(request, redirect_uri, **kwargs):
            return RedirectResponse('https://accounts.google.com/?state=' + kwargs['state'])
        with patch('app.get_user_jira_cfg', return_value=self.cfg), patch.object(auth.oauth.google, 'authorize_redirect', side_effect=redirect):
            response = self.client.post('/auth/tasks/connect', headers=self.headers)
        from urllib.parse import urlparse, parse_qs
        state = parse_qs(urlparse(response.json()['url']).query)['state'][0]
        token = dict(self.token, userinfo={'email': self.email, 'email_verified': True})
        with patch.object(auth.oauth.google, 'authorize_access_token', new=AsyncMock(return_value=token)), patch('app.get_db', side_effect=self.db):
            response = self.client.get('/auth/callback', params={'state': state}, follow_redirects=False)
        self.assertEqual(response.status_code, 307)
        self.assertEqual(response.headers['location'], '/settings?google_tasks=connected')
        self.assertTrue(self.client.get('/api/google-tasks', headers=self.headers).json()['connected'])


if __name__ == '__main__':
    unittest.main()
