import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'be'))
import jira


class RecommendationStatusTests(unittest.TestCase):
    def test_only_in_progress_status_is_recommended(self):
        cfg = SimpleNamespace(project_key='TEST', base_url='https://jira.example', auth=('u', 'p'))
        issues = [
            {'key': f'TEST-{i}', 'fields': {'status': {'name': status}, 'assignee': {'accountId': 'owner'}}}
            for i, status in enumerate(['Backlog', 'Selected for Development', 'In Progress', 'Done'])
        ]
        response = Mock()
        response.json.return_value = {'issues': issues}
        with patch.object(jira, '_recommendation_account_ids', return_value={'owner'}), \
             patch.object(jira.httpx, 'get', return_value=response) as get, \
             patch.object(jira, '_recommendation_issue', side_effect=lambda raw, cfg: raw):
            result = jira.get_recommendation_issues(cfg, 'owner@example.com')
        self.assertEqual([issue['key'] for issue in result], ['TEST-2'])
        self.assertIn('AND status = "In Progress" AND', get.call_args.kwargs['params']['jql'])
