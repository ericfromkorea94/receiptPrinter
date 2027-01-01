import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'worker'))
from service import Worker


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = Worker.__new__(Worker)
        self.worker.api = Mock()
        self.worker.sender = 'sender@example.com'
        self.worker.password = 'not-a-real-password'
        self.worker.public = 'https://example.com/jira-manage'
        self.job = {'id': 'test', 'kind': 'recommend', 'email': 'recipient@example.com', 'suggestions': []}

    def test_no_claim_while_ai_auth_is_unavailable(self):
        self.worker.api.return_value = None
        self.assertFalse(self.worker.tick(ai_ready=False))
        self.worker.api.assert_called_once_with('/worker/notifications/claim')

    def test_smtp_auth_failure_is_failed_and_send_failure_is_unknown(self):
        for stage, expected in [('login', 'failed'), ('send_message', 'unknown')]:
            with self.subTest(stage=stage), patch('service.smtplib.SMTP_SSL') as smtp:
                client = smtp.return_value.__enter__.return_value
                getattr(client, stage).side_effect = RuntimeError('do not log secret')
                self.worker.notify(self.job)
                self.worker.api.assert_called_with('/worker/test/notification', {'status': expected})

    def test_successful_delivery_is_marked_sent(self):
        with patch('service.smtplib.SMTP_SSL') as smtp:
            self.worker.notify(self.job)
            client = smtp.return_value.__enter__.return_value
            message = client.send_message.call_args.args[0]
            self.assertEqual(message['To'], self.job['email'])
            self.assertEqual(message['Message-ID'], '<jira-manage-test@gmail.com>')
            self.worker.api.assert_called_with('/worker/test/notification', {'status': 'sent'})

    def test_ai_has_no_tools_and_does_not_receive_server_secrets(self):
        self.worker.cli, self.worker.model, self.worker.workspace = 'codex', '', Path('/tmp')
        data = {'status': 'needs_input', 'result': '재현 로그가 필요합니다.', 'limitations': '실제 테스트를 실행하지 않았습니다.'}
        with patch.dict(os.environ, {'GMAIL_APP_PASSWORD': 'secret', 'SECRET_KEY': 'jwt-key', 'OPENAI_API_KEY': 'key'}), patch('service.subprocess.run', return_value=subprocess.CompletedProcess([],0,json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps(data)}}),'')) as run:
            self.assertEqual(self.worker.ai({'issue': {}}, execute=True), data)
            command = run.call_args.args[0]
            self.assertEqual(command[command.index('--sandbox')+1], 'read-only')
            self.assertIn('--ignore-user-config', command)
            self.assertIn('shell_tool', command)
            self.assertIn('multi_agent', command)
            self.assertIn('web_search="disabled"', command)
            for key in ('GMAIL_APP_PASSWORD', 'SECRET_KEY', 'OPENAI_API_KEY'):
                self.assertNotIn(key, run.call_args.kwargs['env'])


if __name__ == '__main__':
    unittest.main()
