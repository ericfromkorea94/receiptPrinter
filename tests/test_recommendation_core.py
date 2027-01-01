import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'be'))
from recommendation_core import parse_json, render_email, validate_suggestions, validate_execution, worker_token


class RecommendationTests(unittest.TestCase):
    def setUp(self):
        self.context = {'issues': [{'key': 'TEST-1'}]}
        self.item = {'issue_key': 'TEST-1', 'minutes': 1, 'title': '오류 재현 조건 기록', 'action': '재현 단계 하나를 작성한다', 'starter': '로그인 버튼을 누르면 표시되는 오류: [메시지]', 'completion': '단계와 기대 결과가 기록됨'}

    def test_minutes_and_issue_must_be_valid(self):
        for changed in ({'minutes': 2}, {'minutes': 5}, {'minutes': 11}, {'minutes': 0}, {'minutes': True}, {'issue_key': 'OTHER-1'}, {'completion': ''}, {'starter': ''}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                validate_suggestions({'suggestions': [dict(self.item, **changed)]}, self.context)
        self.assertEqual(validate_suggestions({'suggestions': [self.item]}, self.context)[0]['minutes'], 1)

    def test_output_is_structured_and_bounded(self):
        for items in ([], [self.item] * 4, 'fake', [None]):
            with self.assertRaises(ValueError):
                validate_suggestions({'suggestions': items}, self.context)
        self.assertEqual(parse_json('```json\n{"ok": true}\n```'), {'ok': True})
        with self.assertRaises(ValueError):
            validate_execution({'status': 'deployed', 'result': 'done', 'limitations': 'none'})

    def test_email_escapes_source_and_links_to_confirmation(self):
        task = dict(self.item, id='123', title='<script>alert(1)</script>', context={'issue': {'url': 'https://jira.example/browse/TEST-1'}})
        _, plain, html = render_email({'kind': 'recommend', 'suggestions': [task]}, 'https://example.com/jira-manage')
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)
        self.assertIn('https://example.com/jira-manage/recommendations?task=123', html)
        self.assertNotIn('/execute', html)
        self.assertIn('예상 1분', plain)
        task['context']['issue']['url'] = 'javascript:alert(1)'
        with self.assertRaises(ValueError):
            render_email({'kind': 'recommend', 'suggestions': [task]}, 'https://example.com')

    def test_many_actions_are_allowed_but_limited_per_ticket(self):
        context = {'issues': [{'key': 'TEST-1'}, {'key': 'TEST-2'}]}
        items = [dict(self.item, issue_key=key, title=f'한 문장 {n}') for key in ('TEST-1','TEST-2') for n in range(3)]
        self.assertEqual(len(validate_suggestions({'suggestions': items}, context)), 6)
        with self.assertRaises(ValueError):
            validate_suggestions({'suggestions': [self.item,self.item]}, self.context)
        with self.assertRaises(ValueError):
            validate_suggestions({'suggestions': [dict(self.item,title=str(i)) for i in range(4)]}, context)

    def test_email_groups_actions_and_includes_starters(self):
        tasks = [dict(self.item, id=str(i), title=f'첫 문장 {i}', context={'issue': {'url':'https://jira.example/browse/TEST-1','summary':'교수님께 연락'}}) for i in range(2)]
        subject,plain,html = render_email({'kind':'recommend','suggestions':tasks},'https://example.com')
        self.assertIn('1분 행동',subject)
        self.assertEqual(html.count('<section'),1)
        self.assertIn('교수님께 연락',html)
        self.assertIn(self.item['starter'],plain)
        self.assertIn('2개의 작은 행동',html)

    def test_empty_and_failure_emails_are_distinct(self):
        _, plain, _ = render_email({'kind': 'recommend', 'suggestions': []}, 'https://example.com')
        self.assertIn('진행 중인 Jira 이슈가 없어', plain)
        _, plain, _ = render_email({'kind': 'recommend', 'suggestions': [], 'error': 'AI 실패'}, 'https://example.com')
        self.assertIn('AI 실패', plain)
        self.assertNotIn('이슈가 없어', plain)

    def test_worker_token_is_domain_separated(self):
        self.assertEqual(worker_token('a'), worker_token('a'))
        self.assertNotEqual(worker_token('a'), worker_token('b'))
        self.assertEqual(len(worker_token('a')), 64)


if __name__ == '__main__':
    unittest.main()
