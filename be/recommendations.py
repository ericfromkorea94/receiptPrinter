"""Persistent recommendation queue; only the local worker can claim work."""
import hmac
import logging
import os
import random
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg2.extras import Json, RealDictCursor
from pydantic import BaseModel, Field

from auth import require_auth
from recommendation_core import worker_token, validate_suggestions, validate_execution
import jira

logger = logging.getLogger(__name__)
KST = timezone(timedelta(hours=9))


class Preferences(BaseModel):
    enabled: bool = False
    interval_days: int | None = Field(default=None, ge=1, le=30)
    send_time: str = Field(default='09:00', pattern=r'^(?:[01]\d|2[0-3]):[0-5]\d$')


class Heartbeat(BaseModel):
    ai_ready: bool


class Finish(BaseModel):
    result: dict | None = None
    error: str | None = Field(default=None, max_length=1000)


class NotificationFinish(BaseModel):
    status: str = Field(pattern=r'^(sent|failed|unknown)$')


def create_router(get_db, get_cfg):
    router = APIRouter(prefix='/api/recommendations')
    bearer = HTTPBearer()

    def worker_auth(credentials: HTTPAuthorizationCredentials = Depends(bearer)):
        expected = worker_token(os.environ['SECRET_KEY'])
        if not hmac.compare_digest(credentials.credentials, expected):
            raise HTTPException(403, 'Worker access required')

    def query_one(sql, args=()):
        with get_db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(sql, args)
                row = cur.fetchone()
        return dict(row) if row else None

    def owned_task(task_id, email):
        row = query_one('SELECT * FROM task_suggestions WHERE id=%s AND email=%s', (task_id, email))
        if not row:
            raise HTTPException(404, '작업을 찾을 수 없습니다.')
        return row

    def enqueue(email, scheduled_for=None):
        cfg = get_cfg(email)
        if not cfg:
            raise HTTPException(400, 'JIRA_NOT_CONFIGURED')
        # A per-user advisory lock also covers the Jira fetch and rate limit.
        with get_db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', ('recommend:' + email,))
                if scheduled_for:
                    cur.execute("SELECT id FROM recommendation_runs WHERE email=%s AND kind='recommend' AND scheduled_for=%s", (email, scheduled_for))
                    existing_schedule = cur.fetchone()
                    if existing_schedule:
                        return {'id': existing_schedule['id']}
                cur.execute("SELECT id FROM recommendation_runs WHERE email=%s AND kind='recommend' AND status IN ('queued','running')", (email,))
                active = cur.fetchone()
                if active:
                    if scheduled_for:
                        cur.execute('UPDATE recommendation_runs SET scheduled_for=COALESCE(scheduled_for,%s) WHERE id=%s', (scheduled_for, active['id']))
                    return {'id': active['id']}
                cur.execute("SELECT id FROM recommendation_runs WHERE email=%s AND kind='recommend' AND created_at > now()-interval '5 minutes'", (email,))
                if cur.fetchone():
                    raise HTTPException(429, '추천은 5분 간격으로 요청할 수 있습니다.')
                try:
                    context = {'issues': jira.get_recommendation_issues(cfg, email)}
                    cur.execute('SELECT issue_key,title,action FROM task_suggestions WHERE email=%s ORDER BY created_at DESC LIMIT 60', (email,))
                    context['recent_suggestions'] = [dict(row) for row in cur.fetchall()]
                except Exception:
                    logger.exception('Recommendation Jira fetch failed')
                    raise HTTPException(502, 'Jira 조회에 실패했습니다. 연동 설정을 확인해주세요.')
                run_id = str(uuid.uuid4())
                cur.execute("INSERT INTO recommendation_runs (id,email,kind,context,scheduled_for) VALUES (%s,%s,'recommend',%s,%s)", (run_id, email, Json(context), scheduled_for))
        return {'id': run_id}

    @router.get('/preferences')
    def settings(user=Depends(require_auth)):
        row = query_one('SELECT enabled,send_time,interval_days FROM recommendation_settings WHERE email=%s', (user['email'],))
        worker = query_one("SELECT ai_ready, last_seen > now()-interval '15 minutes' AS online FROM recommendation_worker_state WHERE id=1")
        return {**(row or {'enabled': False, 'send_time': '09:00', 'interval_days': 1}), 'email': user['email'], 'timezone': 'Asia/Seoul', 'worker': worker}

    @router.put('/preferences')
    def save_settings(body: Preferences, user=Depends(require_auth)):
        if body.enabled and not get_cfg(user['email']):
            raise HTTPException(400, 'JIRA_NOT_CONFIGURED')
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute('INSERT INTO recommendation_settings (email,enabled,send_time,interval_days) VALUES (%s,%s,%s,COALESCE(%s,1)) ON CONFLICT (email) DO UPDATE SET enabled=EXCLUDED.enabled,send_time=EXCLUDED.send_time,interval_days=COALESCE(%s,recommendation_settings.interval_days)', (user['email'], body.enabled, body.send_time, body.interval_days, body.interval_days))
        return {'ok': True}

    @router.post('/request', status_code=202)
    def request_recommendation(user=Depends(require_auth)):
        return enqueue(user['email'])

    @router.get('/runs')
    def list_runs(user=Depends(require_auth)):
        with get_db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute('SELECT id,kind,status,email_status,error,created_at,suggestion_id FROM recommendation_runs WHERE email=%s ORDER BY created_at DESC LIMIT 30', (user['email'],))
                return cur.fetchall()

    @router.get('/tasks')
    def list_tasks(user=Depends(require_auth)):
        with get_db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT id,issue_key,title,action,starter,completion,minutes,created_at,expires_at,context->'issue'->>'summary' AS issue_summary FROM task_suggestions WHERE email=%s AND run_id=(SELECT id FROM recommendation_runs WHERE email=%s AND kind='recommend' AND status='completed' ORDER BY created_at DESC LIMIT 1) ORDER BY position,created_at,id LIMIT 60", (user['email'], user['email']))
                return cur.fetchall()

    @router.get('/tasks/{task_id}')
    def task_detail(task_id: uuid.UUID, user=Depends(require_auth)):
        task = owned_task(str(task_id), user['email'])
        task['execution'] = query_one('SELECT id,status,result,error,email_status,jira_comment_status,created_at FROM recommendation_runs WHERE suggestion_id=%s AND email=%s', (str(task_id), user['email']))
        return task

    @router.post('/tasks/{task_id}/execute', status_code=202)
    def execute_task(task_id: uuid.UUID, user=Depends(require_auth)):
        task = owned_task(str(task_id), user['email'])
        prior = query_one('SELECT id FROM recommendation_runs WHERE suggestion_id=%s AND email=%s', (str(task_id), user['email']))
        if prior:
            return {'id': prior['id']}
        if task['expires_at'] < datetime.now(timezone.utc):
            raise HTTPException(410, '추천이 만료되었습니다. 새 추천을 요청해주세요.')
        cfg = get_cfg(user['email'])
        if not cfg:
            raise HTTPException(400, 'JIRA_NOT_CONFIGURED')
        try:
            issue = jira.get_recommendation_issue(cfg, task['issue_key'], user['email'])
        except Exception:
            raise HTTPException(502, '실행 전 Jira 상태 확인에 실패했습니다.')
        if not issue or issue.get('status', '').casefold() != 'in progress':
            raise HTTPException(409, 'In Progress 상태인 이슈만 실행할 수 있습니다. 새 추천을 요청해주세요.')
        context = {'issue': issue, 'task': {k: task[k] for k in ('title','action','starter','completion','minutes')}}
        run_id = str(uuid.uuid4())
        with get_db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("INSERT INTO recommendation_runs (id,email,kind,suggestion_id,context) VALUES (%s,%s,'execute',%s,%s) ON CONFLICT (suggestion_id) DO UPDATE SET suggestion_id=EXCLUDED.suggestion_id RETURNING id", (run_id, user['email'], str(task_id), Json(context)))
                return {'id': cur.fetchone()['id']}

    @router.post('/worker/heartbeat', dependencies=[Depends(worker_auth)])
    def heartbeat(body: Heartbeat):
        query_one('INSERT INTO recommendation_worker_state (id,ai_ready,last_seen) VALUES (1,%s,now()) ON CONFLICT (id) DO UPDATE SET ai_ready=EXCLUDED.ai_ready,last_seen=now() RETURNING id', (body.ai_ready,))
        return {'ok': True}

    @router.post('/worker/schedule', dependencies=[Depends(worker_auth)])
    def schedule():
        now = datetime.now(KST)
        with get_db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute('SELECT email FROM recommendation_settings WHERE enabled AND send_time<=%s AND (last_scheduled_date IS NULL OR last_scheduled_date+interval_days<=%s)', (now.strftime('%H:%M'), now.date()))
                emails = [r['email'] for r in cur.fetchall()]
        for email in emails:
            try:
                # Persist the daily key in the same transaction as the queue row.
                # A crash before marking settings cannot create a second daily run.
                enqueue(email, scheduled_for=now.date())
            except HTTPException as exc:
                if exc.status_code != 429:
                    logger.warning('Scheduled recommendation could not be queued (HTTP %s)', exc.status_code)
                    continue
            with get_db() as conn:
                with conn.cursor() as cur:
                    cur.execute('UPDATE recommendation_settings SET last_scheduled_date=%s WHERE email=%s', (now.date(), email))
        return {'scheduled': len(emails)}

    @router.post('/worker/claim', dependencies=[Depends(worker_auth)])
    def claim():
        with get_db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("UPDATE recommendation_runs SET status='failed',error='AI 워커 응답 시간이 초과되었습니다.',updated_at=now(),email_status=CASE WHEN kind='execute' THEN 'pending' ELSE 'none' END WHERE status='running' AND updated_at<now()-interval '15 minutes'")
                cur.execute("UPDATE recommendation_runs SET status='running',updated_at=now() WHERE id=(SELECT id FROM recommendation_runs WHERE status='queued' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *")
                row = cur.fetchone()
        return dict(row) if row else None

    @router.post('/worker/{run_id}/finish', dependencies=[Depends(worker_auth)])
    def finish(run_id: uuid.UUID, body: Finish):
        with get_db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute('SELECT * FROM recommendation_runs WHERE id=%s FOR UPDATE', (str(run_id),))
                run = cur.fetchone()
                if not run:
                    raise HTTPException(404)
                if run['status'] != 'running':
                    raise HTTPException(409, 'Run is no longer running')
                result = None
                if not body.error:
                    try:
                        if run['kind'] == 'recommend':
                            candidates = validate_suggestions(body.result, run['context']) if run['context']['issues'] else []
                            covered_keys = {item['issue_key'] for item in candidates}
                            # Pick once and persist: email and web share the same random three.
                            items = random.sample(candidates, min(3, len(candidates)))
                            issues = {i['key']: i for i in run['context']['issues']}
                            for position, item in enumerate(items):
                                cur.execute('INSERT INTO task_suggestions (id,run_id,email,issue_key,title,action,starter,completion,minutes,context,position) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)', (str(uuid.uuid4()), str(run_id), run['email'], item['issue_key'], item['title'], item['action'], item['starter'], item['completion'], item['minutes'], Json({'issue': issues[item['issue_key']]}), position))
                            result = {'count': len(items), 'candidate_count': len(candidates), 'omitted_issues': [{'key': issue['key'], 'summary': issue['summary']} for issue in run['context']['issues'] if issue['key'] not in covered_keys]}
                        else:
                            result = validate_execution(body.result)
                    except (ValueError, TypeError, KeyError) as exc:
                        raise HTTPException(422, str(exc))
                cur.execute("UPDATE recommendation_runs SET status=%s,result=%s,error=%s,email_status='pending',updated_at=now() WHERE id=%s", ('failed' if body.error else 'completed', Json(result), body.error, str(run_id)))
        return {'ok': True}

    @router.post('/worker/notifications/claim', dependencies=[Depends(worker_auth)])
    def claim_notification():
        with get_db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("UPDATE recommendation_runs SET email_status='unknown' WHERE email_status='sending' AND updated_at<now()-interval '5 minutes'")
                cur.execute("UPDATE recommendation_runs SET jira_comment_status='unknown' WHERE jira_comment_status='sending' AND updated_at<now()-interval '5 minutes'")
                cur.execute("UPDATE recommendation_runs SET email_status='sending',updated_at=now() WHERE id=(SELECT id FROM recommendation_runs WHERE email_status='pending' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *")
                row = cur.fetchone()
                if not row:
                    return None
                row = dict(row)
                if row['kind'] == 'recommend':
                    cur.execute('SELECT * FROM task_suggestions WHERE run_id=%s ORDER BY position,created_at,id', (row['id'],))
                    row['suggestions'] = cur.fetchall()
        return row

    @router.post('/worker/{run_id}/notification', dependencies=[Depends(worker_auth)])
    def notification_done(run_id: uuid.UUID, body: NotificationFinish):
        run = query_one('UPDATE recommendation_runs SET email_status=%s,updated_at=now() WHERE id=%s AND email_status=\'sending\' RETURNING *', (body.status, str(run_id)))
        if not run:
            raise HTTPException(409)
        return {'ok': True}

    @router.post('/worker/{run_id}/comment', dependencies=[Depends(worker_auth)])
    def post_comment(run_id: uuid.UUID):
        # Reserve before the network call so an ambiguous response cannot duplicate comments.
        run = query_one("UPDATE recommendation_runs SET jira_comment_status='sending' WHERE id=%s AND kind='execute' AND status='completed' AND jira_comment_status='pending' RETURNING *", (str(run_id),))
        if not run:
            return {'ok': True}
        cfg = get_cfg(run['email'])
        try:
            if not cfg:
                raise ValueError('Jira not configured')
            result = run['result']
            text = f"Jira Manage AI 결과 ({result['status']})\n\n{result['result']}\n\n제약 사항: {result['limitations']}"
            jira.add_recommendation_comment(cfg, run['context']['issue']['key'], text)
            status = 'sent'
        except Exception:
            logger.warning('Jira result comment could not be confirmed')
            status = 'unknown'
        query_one('UPDATE recommendation_runs SET jira_comment_status=%s WHERE id=%s RETURNING id', (status, str(run_id)))
        return {'status': status}

    return router


def init_tables(get_db):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute('''
                CREATE TABLE IF NOT EXISTS recommendation_worker_state (
                    id INTEGER PRIMARY KEY CHECK (id=1), ai_ready BOOLEAN NOT NULL,
                    last_seen TIMESTAMPTZ NOT NULL
                );
                CREATE TABLE IF NOT EXISTS recommendation_settings (
                    email TEXT PRIMARY KEY, enabled BOOLEAN NOT NULL DEFAULT false,
                    send_time TEXT NOT NULL DEFAULT '09:00', last_scheduled_date DATE
                );
                ALTER TABLE recommendation_settings ADD COLUMN IF NOT EXISTS interval_days INTEGER NOT NULL DEFAULT 1 CHECK (interval_days BETWEEN 1 AND 30);
                CREATE TABLE IF NOT EXISTS recommendation_runs (
                    id TEXT PRIMARY KEY, email TEXT NOT NULL, kind TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued', suggestion_id TEXT UNIQUE,
                    context JSONB NOT NULL, result JSONB, error TEXT,
                    email_status TEXT NOT NULL DEFAULT 'none',
                    jira_comment_status TEXT NOT NULL DEFAULT 'pending',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                CREATE TABLE IF NOT EXISTS task_suggestions (
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES recommendation_runs(id),
                    email TEXT NOT NULL, issue_key TEXT NOT NULL, title TEXT NOT NULL,
                    action TEXT NOT NULL, completion TEXT NOT NULL, minutes INTEGER NOT NULL CHECK (minutes BETWEEN 1 AND 10),
                    context JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    expires_at TIMESTAMPTZ NOT NULL DEFAULT now()+interval '2 days'
                );
                -- Keep the legacy 1..10 DB check so historical mail links remain accurate.
                -- All newly generated recommendations are validated as exactly one minute.
                ALTER TABLE task_suggestions ADD COLUMN IF NOT EXISTS starter TEXT NOT NULL DEFAULT '';
                ALTER TABLE task_suggestions ADD COLUMN IF NOT EXISTS position INTEGER NOT NULL DEFAULT 0;
                ALTER TABLE recommendation_runs ADD COLUMN IF NOT EXISTS scheduled_for DATE;
                CREATE UNIQUE INDEX IF NOT EXISTS recommendation_daily_slot ON recommendation_runs(email,scheduled_for) WHERE kind='recommend' AND scheduled_for IS NOT NULL;
                CREATE INDEX IF NOT EXISTS recommendation_runs_owner ON recommendation_runs(email,created_at DESC);
                CREATE INDEX IF NOT EXISTS recommendation_runs_queue ON recommendation_runs(status,created_at);
                CREATE INDEX IF NOT EXISTS task_suggestions_owner ON task_suggestions(email,created_at DESC);
            ''')
