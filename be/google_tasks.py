"""Official Google Tasks OAuth and read-only task collection."""
import os
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException
from psycopg2.extras import RealDictCursor

from auth import require_auth
from source_import import import_items

SCOPE = 'https://www.googleapis.com/auth/tasks.readonly'
BASE = 'https://tasks.googleapis.com/tasks/v1'


class TasksError(Exception):
    """Only safe, actionable error codes; never include HTTP bodies or tokens."""


def init_tables(get_db):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute('''CREATE TABLE IF NOT EXISTS google_tasks_connections (
                email TEXT PRIMARY KEY, refresh_token TEXT NOT NULL,
                last_synced_at TIMESTAMPTZ, last_count INTEGER, last_error TEXT,
                connected_at TIMESTAMPTZ NOT NULL DEFAULT now())''')


def save_connection(get_db, email, token):
    if SCOPE not in token.get('scope', '').split():
        raise HTTPException(400, 'Google Tasks 읽기 권한을 허용해주세요.')
    refresh = token.get('refresh_token')
    if not refresh:
        raise HTTPException(400, '자동 연동 권한을 받지 못했습니다. 다시 연결해주세요.')
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', ('google-tasks:' + email,))
            cur.execute('''INSERT INTO google_tasks_connections(email,refresh_token) VALUES (%s,%s)
                ON CONFLICT(email) DO UPDATE SET refresh_token=EXCLUDED.refresh_token,
                connected_at=now(),last_error=NULL''', (email, refresh))


def _check_response(response):
    if response.is_success:
        return response.json()
    if response.status_code == 401:
        raise TasksError('RECONNECT_REQUIRED')
    if response.status_code == 403:
        raise TasksError('TASKS_API_OR_PERMISSION_REQUIRED')
    raise TasksError('GOOGLE_TASKS_HTTP_' + str(response.status_code))


def collect_tasks(client):
    """Read every page of every list, including subtasks and assigned tasks."""
    items = []
    params = {'maxResults': 1000}
    while True:
        data = _check_response(client.get(BASE + '/users/@me/lists', params=params))
        for tasklist in data.get('items', []):
            task_params = {'maxResults': 100, 'showCompleted': 'false',
                           'showDeleted': 'false', 'showHidden': 'false', 'showAssigned': 'true'}
            while True:
                page = _check_response(client.get(BASE + '/lists/' + quote(tasklist['id'], safe='') + '/tasks', params=task_params))
                for task in page.get('items', []):
                    if task.get('status') != 'needsAction' or task.get('deleted') or task.get('hidden'):
                        continue
                    title = task.get('title', '').strip()
                    if not title:
                        continue
                    details = ['Google Tasks 목록: ' + tasklist.get('title', ''), task.get('notes', '')]
                    if task.get('due'):
                        details.append('예정일: ' + task['due'][:10])
                    if task.get('parent'):
                        details.append('상위 Google Task ID: ' + task['parent'])
                    details.append('Google Tasks: ' + task.get('webViewLink', 'https://tasks.google.com/'))
                    items.append({'id': tasklist['id'] + '/' + task['id'], 'title': title, 'text': '\n\n'.join(details)})
                if not page.get('nextPageToken'):
                    break
                task_params['pageToken'] = page['nextPageToken']
        if not data.get('nextPageToken'):
            break
        params['pageToken'] = data['nextPageToken']
    return items


def sync_account(get_db, get_cfg, create_issue, email, refresh_token):
    # Account lock serializes imports and token renewal with disconnect/reconnect.
    with get_db() as lock_conn:
        with lock_conn.cursor() as cur:
            cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', ('google-tasks:' + email,))
            cur.execute('SELECT refresh_token FROM google_tasks_connections WHERE email=%s', (email,))
            current = cur.fetchone()
            if not current or current[0] != refresh_token:
                return {'skipped': True}
            try:
                with httpx.Client(timeout=30) as client:
                    response = client.post('https://oauth2.googleapis.com/token', data={
                        'grant_type': 'refresh_token', 'refresh_token': refresh_token,
                        'client_id': os.environ['GOOGLE_CLIENT_ID'],
                        'client_secret': os.environ['GOOGLE_CLIENT_SECRET']})
                    if not response.is_success:
                        raise TasksError('RECONNECT_REQUIRED')
                    access = response.json()['access_token']
                    client.headers['Authorization'] = 'Bearer ' + access
                    items = collect_tasks(client)
                results = import_items(email, items, get_db, get_cfg, create_issue, 'google_tasks')
                cur.execute("SELECT count(*) FROM google_tasks_imports WHERE email=%s AND state IN ('reserved','unknown')", (email,))
                unknown = cur.fetchone()[0]
                cur.execute('UPDATE google_tasks_connections SET last_synced_at=now(),last_count=%s,last_error=%s WHERE email=%s',
                            (len(items), 'JIRA_IMPORT_NEEDS_REVIEW' if unknown else None, email))
                return {'eligible_tasks': len(items), 'created': sum(item['status'] == 'created' for item in results), 'unknown': unknown}
            except Exception as exc:
                error = str(exc) if isinstance(exc, TasksError) else 'SYNC_FAILED_' + type(exc).__name__
                cur.execute('UPDATE google_tasks_connections SET last_error=%s WHERE email=%s', (error, email))
                return {'error': error}


def create_router(get_db):
    router = APIRouter(prefix='/api/google-tasks')

    @router.get('')
    def status(user=Depends(require_auth)):
        with get_db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute('SELECT email,last_synced_at,last_count,last_error FROM google_tasks_connections WHERE email=%s', (user['email'],))
                row = cur.fetchone()
        return {'connected': bool(row), **(dict(row) if row else {})}

    @router.delete('')
    def disconnect(user=Depends(require_auth)):
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', ('google-tasks:' + user['email'],))
                cur.execute('DELETE FROM google_tasks_connections WHERE email=%s', (user['email'],))
        return {'ok': True}

    return router


if __name__ == '__main__':
    import json
    from app import get_db, get_user_jira_cfg
    from jira import create_issue
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT email,refresh_token FROM google_tasks_connections')
            connections = cur.fetchall()
    for email, refresh_token in connections:
        print(json.dumps({'email': email, **sync_account(get_db, get_user_jira_cfg, create_issue, email, refresh_token)}))
