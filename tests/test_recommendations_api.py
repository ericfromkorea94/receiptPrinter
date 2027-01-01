"""Run inside the backend container against its DB; all rows use a test owner.
No real Jira calls, AI calls, emails, or printer operations are made.
"""
import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from jose import jwt
from psycopg2.extras import Json

sys.path.insert(0, '/app')
from app import get_db
from recommendations import create_router, init_tables
from recommendation_core import worker_token


class RecommendationApiTests(unittest.TestCase):
    def setUp(self):
        self.email = 'recommendation-test-' + uuid.uuid4().hex + '@example.invalid'
        self.other = 'other-' + self.email
        self.schema = 'recommendation_test_' + uuid.uuid4().hex
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute('CREATE SCHEMA ' + self.schema)
        def isolated_db():
            conn = get_db()
            with conn.cursor() as cur:
                cur.execute('SET search_path TO ' + self.schema)
            conn.commit()
            return conn
        self.db = isolated_db
        init_tables(self.db)
        self.app = FastAPI()
        self.app.include_router(create_router(self.db, lambda email: object()))
        self.client = TestClient(self.app)
        self.user = {'Authorization': 'Bearer ' + jwt.encode({'email': self.email}, os.environ['SECRET_KEY'], algorithm='HS256')}
        self.other_user = {'Authorization': 'Bearer ' + jwt.encode({'email': self.other}, os.environ['SECRET_KEY'], algorithm='HS256')}
        self.worker = {'Authorization': 'Bearer ' + worker_token(os.environ['SECRET_KEY'])}
        self.issue = {'key': 'TEST-1', 'summary': 'Small task', 'description': 'Context', 'url': 'https://jira.example/browse/TEST-1', 'status': 'In Progress', 'status_category': 'indeterminate'}
        self.base = '/api/recommendations'
        self.run_id = str(uuid.uuid4())

    def tearDown(self):
        self.client.close()
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute('DROP SCHEMA ' + self.schema + ' CASCADE')

    def insert_run(self):
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO recommendation_runs (id,email,kind,status,context) VALUES (%s,%s,'recommend','running',%s)", (self.run_id,self.email,Json({'issues':[self.issue]})))

    def finish_suggestion(self):
        self.insert_run()
        response = self.client.post(self.base+f'/worker/{self.run_id}/finish', headers=self.worker, json={'result':{'suggestions':[{'issue_key':'TEST-1','minutes':1,'title':'Draft a checklist','action':'Write one question','starter':'Which browser shows the error?','completion':'Three checks exist'}]}})
        self.assertEqual(response.status_code,200,response.text)
        return self.client.get(self.base+'/tasks',headers=self.user).json()[0]['id']

    def test_auth_and_preferences(self):
        self.assertIn(self.client.get(self.base+'/tasks').status_code,(401,403))
        self.assertEqual(self.client.post(self.base+'/worker/claim',headers=self.user).status_code,403)
        self.assertEqual(self.client.put(self.base+'/preferences',headers=self.user,json={'enabled':True,'send_time':'25:00'}).status_code,422)
        self.assertEqual(self.client.put(self.base+'/preferences',headers=self.user,json={'enabled':False,'send_time':'09:30'}).status_code,200)
        self.assertEqual(self.client.get(self.base+'/preferences',headers=self.user).json()['send_time'],'09:30')

    def test_get_has_no_execution_and_post_is_idempotent_and_isolated(self):
        task_id=self.finish_suggestion()
        url=self.base+'/tasks/'+task_id
        self.assertEqual(self.client.get(url,headers=self.other_user).status_code,404)
        self.assertIsNone(self.client.get(url,headers=self.user).json()['execution'])
        with patch('jira.get_recommendation_issue', return_value=self.issue):
            a=self.client.post(url+'/execute',headers=self.user)
            b=self.client.post(url+'/execute',headers=self.user)
        self.assertEqual(a.status_code,202,a.text)
        self.assertEqual(a.json(),b.json())
        self.assertEqual(self.client.post(url+'/execute',headers=self.other_user).status_code,404)

    def test_expired_and_done_tasks_do_not_execute(self):
        task_id=self.finish_suggestion()
        url=self.base+'/tasks/'+task_id+'/execute'
        with patch('jira.get_recommendation_issue', return_value=dict(self.issue,status='Done',status_category='done')):
            self.assertEqual(self.client.post(url,headers=self.user).status_code,409)
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE task_suggestions SET expires_at=now()-interval '1 hour' WHERE id=%s",(task_id,))
        self.assertEqual(self.client.post(url,headers=self.user).status_code,410)

    def test_invalid_ai_output_is_atomic_and_finish_cannot_repeat(self):
        self.insert_run()
        url=self.base+f'/worker/{self.run_id}/finish'
        item={'issue_key':'TEST-1','minutes':1,'title':'Draft','action':'Write','starter':'A short draft','completion':'Written'}
        response=self.client.post(url,headers=self.worker,json={'result':{'suggestions':[item,dict(item,minutes=15)]}})
        self.assertEqual(response.status_code,422)
        self.assertEqual(self.client.get(self.base+'/tasks',headers=self.user).json(),[])
        self.assertEqual(self.client.post(url,headers=self.worker,json={'result':{'suggestions':[item]}}).status_code,200)
        self.assertEqual(self.client.post(url,headers=self.worker,json={'result':{'suggestions':[item]}}).status_code,409)

    def test_only_one_minute_actions_with_starters_are_saved(self):
        self.insert_run()
        url=self.base+f'/worker/{self.run_id}/finish'
        item={'issue_key':'TEST-1','minutes':1,'title':'One sentence','action':'Write a greeting','starter':'Hello Professor [name],','completion':'A greeting exists'}
        for bad in (dict(item,minutes=5),{k:v for k,v in item.items() if k!='starter'}):
            response=self.client.post(url,headers=self.worker,json={'result':{'suggestions':[bad]}})
            self.assertEqual(response.status_code,422,response.text)
        self.assertEqual(self.client.post(url,headers=self.worker,json={'result':{'suggestions':[item]}}).status_code,200)
        task=self.client.get(self.base+'/tasks',headers=self.user).json()[0]
        self.assertEqual(task['minutes'],1)
        self.assertEqual(task['starter'],item['starter'])
        self.assertEqual(task['action'],item['action'])
        self.assertEqual(task['issue_summary'],'Small task')

    def test_request_reuses_active_run_and_rate_limits_completed_requests(self):
        with patch('jira.get_recommendation_issues',return_value=[self.issue]):
            a=self.client.post(self.base+'/request',headers=self.user)
            b=self.client.post(self.base+'/request',headers=self.user)
        self.assertEqual(a.status_code,202,a.text)
        self.assertEqual(a.json(),b.json())
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE recommendation_runs SET status='completed' WHERE id=%s",(a.json()['id'],))
        self.assertEqual(self.client.post(self.base+'/request',headers=self.user).status_code,429)

    def test_schedule_reserves_one_slot_per_day(self):
        self.client.put(self.base+'/preferences',headers=self.user,json={'enabled':True,'send_time':'00:00'})
        with patch('jira.get_recommendation_issues',return_value=[self.issue]) as fetch:
            a=self.client.post(self.base+'/worker/schedule',headers=self.worker)
            b=self.client.post(self.base+'/worker/schedule',headers=self.worker)
        self.assertEqual(a.json()['scheduled'],1)
        self.assertEqual(b.json()['scheduled'],0)
        self.assertEqual(fetch.call_count,1)
        # Simulate a crash after enqueue and before the preferences marker commits.
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('UPDATE recommendation_settings SET last_scheduled_date=NULL')
                cur.execute("UPDATE recommendation_runs SET status='completed',created_at=now()-interval '1 hour'")
        with patch('jira.get_recommendation_issues') as fetch:
            self.client.post(self.base+'/worker/schedule',headers=self.worker)
        fetch.assert_not_called()
        self.assertEqual(len(self.client.get(self.base+'/runs',headers=self.user).json()),1)

    def test_every_other_day_skips_tomorrow_and_sends_two_days_later(self):
        from datetime import datetime, timedelta
        from recommendations import KST
        today = datetime.now(KST).date()
        response = self.client.put(self.base+'/preferences',headers=self.user,json={'enabled':True,'send_time':'00:00','interval_days':2})
        self.assertEqual(response.status_code,200)
        # Older clients changing the time must preserve the saved interval.
        self.client.put(self.base+'/preferences',headers=self.user,json={'enabled':True,'send_time':'00:00'})
        self.assertEqual(self.client.get(self.base+'/preferences',headers=self.user).json()['interval_days'],2)
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('UPDATE recommendation_settings SET last_scheduled_date=%s',(today-timedelta(days=1),))
        with patch('jira.get_recommendation_issues') as fetch:
            self.assertEqual(self.client.post(self.base+'/worker/schedule',headers=self.worker).json()['scheduled'],0)
            fetch.assert_not_called()
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('UPDATE recommendation_settings SET last_scheduled_date=%s',(today-timedelta(days=2),))
        with patch('jira.get_recommendation_issues',return_value=[self.issue]) as fetch:
            self.assertEqual(self.client.post(self.base+'/worker/schedule',headers=self.worker).json()['scheduled'],1)
            self.assertEqual(self.client.post(self.base+'/worker/schedule',headers=self.worker).json()['scheduled'],0)
            self.assertEqual(fetch.call_count,1)
        for invalid in [0,-1,31]:
            self.assertEqual(self.client.put(self.base+'/preferences',headers=self.user,json={'interval_days':invalid}).status_code,422)

    def test_recommendation_persists_only_random_three_for_web_and_email(self):
        self.insert_run()
        second = dict(self.issue, key='TEST-2', summary='Another task')
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('UPDATE recommendation_runs SET context=%s WHERE id=%s', (Json({'issues':[self.issue,second]}), self.run_id))
        items = [{'issue_key':key, 'minutes':1, 'title':f'Action {i}', 'action':'Write a line', 'starter':'First line', 'completion':'Line written'}
                 for key in ['TEST-1','TEST-2'] for i in range(3)]
        # Select only the second ticket to ensure random omissions are not
        # falsely described as tickets lacking enough context.
        with patch('recommendations.random.sample', return_value=items[3:]) as sample:
            response = self.client.post(self.base+f'/worker/{self.run_id}/finish',headers=self.worker,json={'result':{'suggestions':items}})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(sample.call_args.args[1],3)
            self.assertEqual(len(sample.call_args.args[0]),6)
        web = self.client.get(self.base+'/tasks',headers=self.user).json()
        self.assertEqual(len(web),3)
        self.assertEqual({task['issue_key'] for task in web},{'TEST-2'})
        mail = self.client.post(self.base+'/worker/notifications/claim',headers=self.worker).json()
        self.assertEqual({task['id'] for task in mail['suggestions']},{task['id'] for task in web})
        self.assertEqual(mail['result']['count'],3)
        self.assertEqual(mail['result']['candidate_count'],6)
        self.assertEqual(mail['result']['omitted_issues'],[])
        # Finish cannot resample or add more actions on a retry.
        self.assertEqual(self.client.post(self.base+f'/worker/{self.run_id}/finish',headers=self.worker,json={'result':{'suggestions':items}}).status_code,409)

    def test_worker_claims_once_and_notifications_do_not_repeat(self):
        self.finish_suggestion()
        first=self.client.post(self.base+'/worker/notifications/claim',headers=self.worker)
        self.assertEqual(first.json()['id'],self.run_id)
        self.assertIsNone(self.client.post(self.base+'/worker/notifications/claim',headers=self.worker).json())
        self.assertEqual(self.client.post(self.base+f'/worker/{self.run_id}/notification',headers=self.worker,json={'status':'sent'}).status_code,200)
        self.assertIsNone(self.client.post(self.base+'/worker/notifications/claim',headers=self.worker).json())
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE recommendation_runs SET status='queued' WHERE id=%s",(self.run_id,))
        first=self.client.post(self.base+'/worker/claim',headers=self.worker)
        self.assertEqual(first.json()['id'],self.run_id)
        self.assertIsNone(self.client.post(self.base+'/worker/claim',headers=self.worker).json())

    def test_jira_failure_does_not_become_empty_recommendation(self):
        with patch('jira.get_recommendation_issues',side_effect=RuntimeError('unavailable')):
            self.assertEqual(self.client.post(self.base+'/request',headers=self.user).status_code,502)
        self.assertEqual(self.client.get(self.base+'/runs',headers=self.user).json(),[])


if __name__ == '__main__':
    unittest.main()
