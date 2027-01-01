import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'be'))
import jira


class KeepDescriptionTests(unittest.TestCase):
    def test_body_is_adf_and_no_board_move_occurs(self):
        cfg = jira.JiraConfig('https://jira.example', 'u', 'token', 'TEST', ticket_mode='TASK')
        response = Mock()
        response.json.return_value = {'key': 'TEST-1'}
        with patch.object(jira, '_discover_types', return_value={'task': ['Task']}), \
             patch.object(jira.httpx, 'post', return_value=response) as post, \
             patch.object(jira, '_assign_to_email', return_value=True), \
             patch.object(jira, '_move_to_board') as move:
            key = jira.create_issue('Title', cfg, add_to_board=False, assignee_email='owner@example.invalid', description='One\n\nTwo')
        self.assertEqual(key, 'TEST-1')
        content = post.call_args.kwargs['json']['fields']['description']['content']
        self.assertEqual(content[0]['content'][0]['text'], 'One')
        self.assertEqual(content[1]['content'], [])
        self.assertEqual(content[2]['content'][0]['text'], 'Two')
        move.assert_not_called()
