"""Pure validation and email rendering shared by the API and host worker."""
import hashlib
import hmac
import html
import json
from urllib.parse import urlsplit
from collections import Counter


def worker_token(secret):
    return hmac.new(secret.encode(), b'jira-manage-recommendation-worker-v1', hashlib.sha256).hexdigest()


def parse_json(text):
    text = text.strip()
    if text.startswith('```'):
        text = text.split('\n', 1)[1].rsplit('```', 1)[0].strip()
    return json.loads(text)


def required_text(value, limit=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError('AI 응답의 텍스트가 비어 있거나 너무 깁니다.')
    return value.strip()


def validate_suggestions(data, context):
    issues = {i['key']: i for i in context['issues']}
    items = data.get('suggestions') if isinstance(data, dict) else None
    if not isinstance(items, list) or not 1 <= len(items) <= min(60, len(issues) * 3):
        raise ValueError('추천은 티켓당 최대 3개, 전체 최대 60개여야 합니다.')
    result = []
    counts = Counter()
    titles = set()
    for item in items:
        if not isinstance(item, dict) or item.get('issue_key') not in issues:
            raise ValueError('제공하지 않은 Jira 이슈입니다.')
        minutes = item.get('minutes')
        if type(minutes) is not int or minutes != 1:
            raise ValueError('새 추천의 예상 시간은 1분이어야 합니다.')
        counts[item['issue_key']] += 1
        title = required_text(item.get('title'), 200)
        fingerprint = (item['issue_key'], title.casefold())
        if counts[item['issue_key']] > 3 or fingerprint in titles:
            raise ValueError('한 티켓에 최대 3개의 서로 다른 행동만 추천할 수 있습니다.')
        titles.add(fingerprint)
        result.append({
            'issue_key': item['issue_key'], 'minutes': minutes,
            'title': title,
            'starter': required_text(item.get('starter'), 1500),
            'action': required_text(item.get('action')),
            'completion': required_text(item.get('completion'), 1000),
        })
    return result


def validate_execution(data):
    if not isinstance(data, dict) or data.get('status') not in ('completed', 'needs_input'):
        raise ValueError('실행 결과 상태가 올바르지 않습니다.')
    return {'status': data['status'], 'result': required_text(data.get('result'), 24000),
            'limitations': required_text(data.get('limitations'), 4000)}


def safe_url(value):
    parts = urlsplit(value)
    if parts.scheme not in ('https', 'http') or not parts.netloc:
        raise ValueError('올바른 HTTP URL이 필요합니다.')
    return value


def render_email(job, base_url):
    base = safe_url(base_url).rstrip('/')
    esc = html.escape
    blocks, plain = [], []
    if job['kind'] == 'recommend':
        subject = '[Jira Manage] 오늘의 1분 행동 — 티켓을 작게 시작하기'
        plain.append('각 항목은 1분 안에 끝내는 것을 목표로 한 작은 행동입니다. 전부 할 필요 없이 하나만 골라 시작하세요.')
        groups = {}
        for item in job['suggestions']:
            groups.setdefault(item['issue_key'], []).append(item)
        blocks.append(f'<p>{len(groups)}개 티켓에서 {len(job["suggestions"])}개의 작은 행동을 준비했습니다. 각 1분은 추정치입니다. 하나만 골라 시작하세요.</p>')
        for key, items in groups.items():
            issue = items[0]['context']['issue']
            issue_url = safe_url(issue['url'])
            plain.append(f"\n━━ {key} · {issue.get('summary', key)} ━━")
            cards = []
            for index, item in enumerate(items, 1):
                link = f"{base}/recommendations?task={item['id']}"
                starter = item.get('starter', '')
                plain.append(f"{index}. {item['title']} · 예상 {item['minutes']}분\n{item['action']}\n바로 쓸 내용:\n{starter}\n완료: {item['completion']}\nAI에게 맡기기: {link}")
                cards.append(f"<div style=\"padding:16px 0;border-top:1px solid #eee\"><h3>{index}. {esc(item['title'])} · 예상 {item['minutes']}분</h3>"
                             f"<p>{esc(item['action'])}</p><p><b>바로 쓸 내용</b></p>"
                             f'<pre style="white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f6f8;padding:12px;border-radius:8px;font-family:inherit">{esc(starter)}</pre>'
                             f"<p><b>완료:</b> {esc(item['completion'])}</p>"
                             f'<p><a style="display:inline-block;padding:10px 16px;background:#0071e3;color:white;border-radius:8px;text-decoration:none" href="{esc(link, quote=True)}">AI에게 맡기기</a></p></div>')
            blocks.append(f'<section style="margin:24px 0"><h2><a href="{esc(issue_url, quote=True)}">{esc(key)}</a> · {esc(issue.get("summary", key))}</h2>' + ''.join(cards) + '</section>')
            plain.append('Jira: ' + issue_url)
        omitted = (job.get('result') or {}).get('omitted_issues', [])
        if omitted:
            text = '목표가 더 필요한 티켓 (내용을 추측하지 않았습니다): ' + ', '.join(i['key'] + ' ' + i['summary'] for i in omitted)
            plain.append(text)
            blocks.append('<p style="color:#6e6e73">' + esc(text) + '</p>')
        if not groups:
            plain.append(job.get('error') or '진행 중인 Jira 이슈가 없어 추천할 작업이 없습니다.')
            blocks.append('<p>' + esc(plain[-1]) + '</p>')
    else:
        subject = '[Jira Manage] AI 작업 결과'
        link = f"{base}/recommendations?task={job['suggestion_id']}"
        result = job['result'] or {}
        text = result.get('result') or job.get('error') or '작업 처리에 실패했습니다. 제품에서 확인해주세요.'
        plain.append(f"상태: {result.get('status', job['status'])}\n{text}\n{result.get('limitations', '')}\n결과 확인: {link}")
        blocks.append(f'<p>상태: {esc(result.get("status", job["status"]))}</p><pre style="white-space:pre-wrap">{esc(text)}</pre><p>{esc(result.get("limitations", ""))}</p><a href="{esc(link, quote=True)}">결과 확인</a>')
    body = '<html><body style="font-family:sans-serif;max-width:640px;margin:24px auto;padding:16px"><h1>Jira Manage</h1>' + ''.join(blocks) + '<p>AI는 전달된 Jira 정보로 분석과 초안을 작성합니다. 실제 파일 수정·테스트·배포는 수행하지 않습니다.</p><p>메일 수신 설정: <a href="' + esc(base + '/recommendations', quote=True) + '">추천 설정</a></p></body></html>'
    return subject, '\n\n'.join(plain), body
