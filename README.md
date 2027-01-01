# Jira Manage

USB 열영수증 프린터와 Jira를 연동한 웹 기반 태스크 관리 앱.

할 일을 입력하면 영수증으로 출력되고, 진행 중/완료 상태로 관리하며, Jira 이슈와 자동으로 동기화됩니다.

## 기능

- **Google OAuth 로그인** — 메인 페이지(`/`)에서 모달로 인증, 서브페이지는 미인증 시 메인으로 리다이렉트
- **프린트 보드** (`/print`) — 할 일 입력 → 영수증 출력 → 진행 중 / 완료 칸반 보드
- **태스크 관리** (`/manage_task`) — 에픽 / 태스크 / 서브태스크 생성 · 수정 · 삭제, 상태 전환, 마감일 설정
- **에픽 → 태스크 배열** (`/arrange_task`) — 드래그 앤 드롭으로 태스크를 에픽에 할당
- **태스크 → 서브태스크 배열** (`/arrange_subtask`) — 드래그 앤 드롭으로 서브태스크를 태스크에 할당
- **Jira 동기화** — 프린트 시 Jira 이슈 자동 생성 / 완료 / 삭제 연동, 수동 동기화 지원
- **사용자별 Jira 설정** (`/settings`) — 각 사용자가 독립된 Jira 계정과 프로젝트를 설정

## 스택

| 레이어 | 기술 |
|--------|------|
| Backend | FastAPI, python-escpos, Pillow, psycopg2, httpx |
| Frontend | Vanilla JS, Nginx |
| Database | PostgreSQL 16 |
| Auth | Google OAuth 2.0 + JWT (HS256) |
| E2E | Playwright |
| 배포 | Docker Compose |

## 시작하기

### 사전 요구사항

- Docker & Docker Compose
- USB 열영수증 프린터 (`/dev/usb/lp0`, Sewoo 또는 ESC/POS 호환)
- Google OAuth 앱 ([Google Cloud Console](https://console.cloud.google.com))

### 설정

```bash
cp be/.env.example be/.env
# be/.env 편집
```

| 변수 | 설명 |
|------|------|
| `SECRET_KEY` | JWT 서명용 랜덤 문자열 |
| `GOOGLE_CLIENT_ID` | Google OAuth 클라이언트 ID |
| `GOOGLE_CLIENT_SECRET` | Google OAuth 클라이언트 시크릿 |
| `REDIRECT_URI` | OAuth 콜백 URL (`https://utility.ericfromkorea.com/jira-manage/auth/callback`) |

> Jira 설정은 환경 변수 대신 `/settings` 페이지에서 사용자별로 입력합니다.

### 실행

```bash
docker compose up -d
```

기본 포트: `http://localhost:60021`

---

## 빌드 및 배포

### 운영 주소와 라우팅

- 서비스: https://utility.ericfromkorea.com/jira-manage/
- Google 승인된 리디렉션 URI: https://utility.ericfromkorea.com/jira-manage/auth/callback
- JavaScript 원본(필요 시): https://utility.ericfromkorea.com
- 프로젝트: `/home/son/prj/jira-manage`, Compose 프로젝트 이름: `jira-manage`

시스템 Nginx의 `/etc/nginx/snippets/consolidated-utility.conf`가
`/jira-manage/`를 내부 라우터 `127.0.0.1:18106`으로 전달하고,
내부 라우터는 프런트엔드 `127.0.0.1:60021`에 연결합니다.
프런트엔드 컨테이너가 정적 파일과 백엔드 `be:8000` 프록시를 제공합니다.
공개 경로의 링크·쿠키·리디렉션은 시스템 Nginx에서 접두사를 붙입니다.

아래 문서의 `/print`, `/api/print` 등은 앱 내부의 인쇄 기능 경로입니다.
실제 공개 경로에는 `/jira-manage`를 앞에 붙입니다.
기존 `/print/` 접속과 옛 서브도메인은 호환용 리디렉션으로 남아 있습니다.

컨테이너는 `jira-manage-fe-1`, `jira-manage-be-1`, `jira-manage-db-1`입니다.
기존 데이터 보존을 위해 외부 볼륨 `printer_pgdata`와 DB 이름/사용자 `printer`는
유지합니다. `docker compose down -v`로도 이 외부 볼륨은 삭제되지 않습니다.

### 컨테이너 구성

| 서비스 | 이미지 | 포트 | 역할 |
|--------|--------|------|------|
| `fe` | nginx:alpine | 60021:80 | 정적 파일 서빙 + API 프록시 |
| `be` | python:3.11-slim | 8000 (내부) | FastAPI 백엔드 |
| `db` | postgres:16-alpine | 5432 (내부) | PostgreSQL, 볼륨 `pgdata` |

### 앱 내부 nginx 라우팅 (`fe/nginx.conf`)

| 경로 패턴 | 처리 |
|-----------|------|
| `/api/`, `/history`, `/jobs`, `/jira`, `/settings/` | FastAPI 백엔드로 프록시 |
| `/auth/` | FastAPI 백엔드로 프록시 |
| 그 외 | 정적 파일 → 없으면 `index.html` (SPA 폴백) |

캐시: 모든 경로에 `Cache-Control: no-store, no-cache, must-revalidate`

### 빌드 및 재기동

```bash
cd /home/son/prj/jira-manage

# 코드 업데이트 후 재빌드·재기동
git pull
docker compose up -d --build

# 로그 확인
docker compose logs -f

# 컨테이너 상태 확인
docker compose ps
```

> **프린터 없이 실행할 때**: `docker-compose.yml`의 `devices` 항목을 주석처리. 백엔드가 `/dev/usb/lp0` 접근 실패 시에도 잡 생성은 동작합니다.

## 인증 흐름

```
사용자가 / 접근
  └─ 토큰 없음 → 로그인 모달 표시 → Google 로그인 버튼 클릭
       └─ /auth/login → Google OAuth → /auth/callback
            └─ JWT 발급 → /?token={jwt} → localStorage 저장 → 앱 표시

서브페이지 접근 (예: /print)
  └─ 토큰 없음 → localStorage에 목적지 저장 → / 로 리다이렉트
       └─ 로그인 완료 → 저장된 경로로 복귀
```

## E2E 테스트

```bash
cd e2e
npm install
npx playwright install
npm test
```

테스트는 실제 백엔드(`localhost:60021`)에 요청합니다. `docker compose up -d` 후 실행하세요.

## 프로젝트 구조

```
├── be/                        # FastAPI 백엔드
│   ├── app.py                 # 메인 API (프린트, 잡 관리, Jira 연동)
│   ├── auth.py                # Google OAuth + JWT
│   ├── jira.py                # Jira REST API v3 클라이언트
│   ├── printer.py             # ESC/POS 영수증 유틸
│   ├── Dockerfile
│   └── .env.example
├── fe/                        # Nginx 프론트엔드 (Vanilla JS)
│   ├── index.html             # 메인 허브 (인증 포함)
│   ├── print.html             # 프린트 보드
│   ├── manage_task.html       # 태스크 관리
│   ├── arrange_task.html      # 에픽 → 태스크 배열
│   ├── arrange_subtask.html   # 태스크 → 서브태스크 배열
│   ├── settings.html          # Jira 설정
│   ├── script.js              # 프린트 페이지 로직
│   ├── auth.js                # 인증 헬퍼 (모든 페이지에서 공유)
│   ├── style.css              # 프린트 페이지 스타일시트
│   ├── nginx.conf
│   └── Dockerfile
├── e2e/                       # Playwright E2E 테스트
│   ├── tests/
│   │   ├── auth.spec.js       # 인증 흐름
│   │   ├── board.spec.js      # 프린트 보드 UI
│   │   ├── jobs.spec.js       # 잡 CRUD API
│   │   └── lifecycle.spec.js  # 전체 워크플로우
│   ├── helpers/auth.js        # JWT 생성 + API 요청 헬퍼
│   └── playwright.config.js
├── docker-compose.yml
└── README.md
```

## API 개요

| 메서드 | 경로 | 설명 |
|--------|------|------|
| `POST` | `/api/print` | 잡 생성 + 영수증 출력 + Jira 이슈 생성 |
| `POST` | `/jobs/{id}/reprint` | 기존 잡 재출력 (DB·Jira 변경 없음) |
| `GET` | `/history` | 사용자의 진행 중 / 완료 잡 목록 |
| `PATCH` | `/jobs/{id}/done` | 잡 완료 처리 |
| `DELETE` | `/jobs/{id}` | 잡 삭제 |
| `POST` | `/jobs/sync-jira` | Jira → DB 동기화 |
| `GET` | `/jira/all-items` | 에픽 / 태스크 / 서브태스크 전체 조회 |
| `POST` | `/jira/epics` | 에픽 생성 |
| `POST` | `/jira/tasks` | 태스크 생성 |
| `POST` | `/jira/subtasks` | 서브태스크 생성 |
| `POST` | `/jira/order` | 수동 순서 저장 |
| `GET` | `/settings/jira` | Jira 설정 조회 |
| `PUT` | `/settings/jira` | Jira 설정 저장 |
| `GET` | `/auth/login` | Google OAuth 시작 |
| `GET` | `/auth/callback` | OAuth 콜백 + JWT 발급 |

> 모든 `/api`, `/history`, `/jobs`, `/jira`, `/settings` 경로는 Bearer 토큰 인증 필요.

## 주요 설계 결정

- **언어 독립적 Jira 상태**: `statusCategory.key` (`"done"` / `"indeterminate"` / `"new"`)를 사용해 한국어/영어 Jira 모두 지원
- **이슈 타입 자동 감지**: `_discover_types()`로 에픽/태스크/서브태스크 타입명을 런타임에 탐색해 언어 무관하게 동작
- **사용자별 데이터 격리**: 모든 잡·설정이 `email` 기준으로 분리됨
- **수동 순서**: `jira_order` 테이블에 별도 저장, Jira 기본 순서 오버라이드
- **티켓 모드**: SUBTASK (부모 이슈 하위 생성) / TASK (독립 태스크 + 보드 이동) 전환 가능
- **인증 UI 단일화**: 로그인 UI는 메인(`/`)의 `#login-modal` 하나만 존재. 서브페이지는 미인증 시 `/`로 리다이렉트하며 별도 로그인 화면 없음
- **`#app` 표시 전략**: CSS 기본 `display: flex`, 미인증 시 인라인 `display: none` 오버라이드, 인증 후 `removeProperty('display')`로 제거
- **스크립트 초기화**: `</body>` 직전 `<script>` 배치로 DOM 준비 보장 → `DOMContentLoaded` 래퍼 불필요
- **sort_order 안전성**: `init_db()` 마이그레이션의 `UPDATE ... WHERE sort_order = 0` 재시작 시 반복 실행 문제 → 해당 라인 제거. reorder API는 `enumerate(0, 1, 2...)` 기준으로 배정

## 1분 행동 추천 이메일 / AI 처리

`/recommendations`에서 로그인 이메일로 추천을 요청하고, 자동 발송 여부·발송 주기(매일/2일마다)와 한국 시간 기준
발송 시간을 설정합니다. 자동 발송은 기본적으로 꺼져 있습니다. 격일 발송은 마지막 예약 날짜에서 한국 날짜 기준 2일 후부터 발송합니다. Jira 담당자가 로그인 사용자와
일치하는 `In Progress` 상태의 이슈만 최대 20개 읽고 설명·상위 항목·하위 작업을
ChatGPT에 전달합니다. AI는 구체적인 티켓마다 1분 행동을 2~3개로 분해합니다(티켓당 최대 3개, 전체 최대 60개).
각 행동에는 실행 방법, 바로 복사해서 쓸 짧은 초안·검색어·예제, 단 하나의 완료 기준이 포함됩니다.
이름이나 LIFE 같은 모호한 티켓은 내용을 지어내지 않고 제외 목록으로 안내합니다.
최근 추천을 컨텍스트로 전달하여 같은 관리 작업을 매일 반복하지 않게 합니다.
검증된 행동 후보에서 중복 없이 무작위로 3개를 한 번 뽑아 저장합니다(후보가 3개 미만이면 가능한 수만 선택).
메일과 웹에서는 동일하게 선택된 행동만 티켓별로 묶어 보여주고, 예전 추천 링크는 그대로 열 수 있습니다. 수동 요청은 5분 간격이며 진행 중인 요청은 재사용합니다.

메일의 **AI에게 맡기기**는 로그인 및 작업 확인 화면을 엽니다. GET 요청만으로 AI가 실행되지
않습니다. 사용자가 화면에서 실행하면 최신 Jira 담당자·진행 상태를 다시 확인하고 컨텍스트를
가져옵니다. 추천은 2일 후 만료되며, 같은 추천은 한 번만 실행합니다. 결과는 화면·이메일·Jira
댓글로 남깁니다. 작업 내용을 완료할 정보가 부족하면 `needs_input`과 질문을 반환합니다.

현재 AI 실행 범위는 **제공된 Jira 정보에 대한 분석·문서·체크리스트·코드 초안 작성**입니다.
파일 수정, 실제 웹 조사, 테스트, PR 생성, 배포는 수행하지 않습니다. Codex를 읽기 전용으로 실행하고 셸·앱·플러그인·브라우저·사용자 설정을
비활성화하며 SMTP 비밀번호와 서버 비밀키를 자식 프로세스 환경에서 제외합니다.

### 호스트 워커

컨테이너는 DB 큐/API를 담당하고, 호스트의 `worker/service.py`가 기존 ChatGPT/Codex CLI 로그인과
Gmail SMTP를 사용합니다. 기존 서비스의 비밀키 파일을 복사하지 않고 원래 위치에서 읽습니다.

- Gmail: `~/.config/job-monitor/env`의 `GMAIL_APP_PASSWORD`
  (없으면 `~/.config/health-monitor/env`)
- 발신자: `ericfromkorea@gmail.com` (수신자는 각 사용자의 로그인 이메일)
- AI: `~/.local/bin/codex`의 기존 ChatGPT 로그인, 기본 모델은 CLI 기본값
- 백엔드 인증: `be/.env`의 `SECRET_KEY`에서 용도별 HMAC 토큰을 도출
- 공개 메일 링크: `https://utility.ericfromkorea.com/jira-manage`

```bash
python3 -m venv .venv
.venv/bin/pip install -r worker/requirements.txt
ln -s /home/son/prj/jira-manage/ops/jira-recommendations.service \
  ~/.config/systemd/user/jira-recommendations.service
systemctl --user daemon-reload
systemctl --user enable --now jira-recommendations.service
journalctl --user -u jira-recommendations.service -f
```

ChatGPT 로그인이 만료되면 `codex login`으로 복구합니다. 인증이 없으면 요청은 큐에
남겨두며 워커가 1분마다 인증 상태를 확인합니다. UI에 인증 필요 상태를 표시합니다.
`RECOMMENDATION_API_URL`, `RECOMMENDATION_PUBLIC_URL`, `RECOMMENDATION_SENDER`,
`RECOMMENDATION_CODEX_BIN`, `RECOMMENDATION_MODEL`로 워커 설정을 바꿀 수 있습니다.

추천·실행·메일 상태는 PostgreSQL에 저장됩니다. 워커 재시작 시 대기 작업을 이어서 처리하고,
실행 응답이 15분 동안 없으면 실패로 기록합니다. SMTP 전송 중 연결이 끊기면 Gmail의 수신
여부를 알 수 없으므로 `unknown`으로 표시하고 자동 재발송하지 않습니다. Jira 댓글 전송도
결과가 모호하면 재시도하지 않습니다. 발송 시간 이후 서버가 복구되면 그날의 메일을 한 번
발송합니다. 날짜가 지난 예약을 소급해서 여러 통 보내지는 않습니다.

### 검증

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_recommendation_*.py' -v
# API 통합 테스트: 테스트 전용 스키마를 생성/삭제하며 외부 호출은 모킹
# 앱 테스트 파일을 표준 입력으로 전달해 실행
# (app.py를 가져오므로 기존 DB 연결이 필요)
docker compose exec -T be python - < tests/test_recommendations_api.py
cd e2e && npx playwright test tests/recommendations.spec.js
```

## Google Keep → Jira 백로그

개인 Gmail용 비공식 `gkeepapi`를 사용합니다. 라벨과 관계없이 보관·휴지통·삭제 상태가 아닌
메모를 5분마다 조회하여 메모당 티켓 하나를 생성합니다. 제목 없는 메모는 본문 첫 줄을 제목으로
쓰고, 본문과 Keep 원문 링크를 Jira 설명에 넣습니다. 체크리스트는 메모 한 개 단위로 가져옵니다.
사용자별 기존 Jira 설정(작업/하위 작업)을 사용하고 프린트 보드의 백로그에도 추가합니다.
Keep 메모 수정·삭제와 이미 생성된 Jira 티켓 사이의 양방향 동기화는 하지 않습니다.
첫 실행에는 기존 메모도 모두 가져옵니다. `keep.env`의 `KEEP_LABEL`은 기본적으로 비어 있으며,
특정 라벨만 가져오려면 라벨 이름을 설정합니다.

인증 준비:

```bash
.venv/bin/pip install -r worker/keep-requirements.txt
.venv/bin/python worker/keep_setup.py
.venv/bin/python worker/keep_sync.py --dry-run
```

설정 도구가 안내하는 [gpsoauth 인증 절차](https://github.com/simon-weber/gpsoauth#alternative-flow)에
따라 본인 브라우저에서 로그인한 후 `oauth_token` 쿠키 값을 터미널의 숨김 입력에 붙여넣습니다.
토큰은 채팅이나 저장소에 넣지 않습니다. 교환한 master token은 Google 계정에 대한 넓은 권한을
갖습니다([gkeepapi 설명](https://gkeepapi.readthedocs.io/en/latest/#authenticating)).
`~/.config/jira-manage/keep.env`에 권한 600으로 저장되며 기존 앱 로그인이나 Gmail 앱 비밀번호와는 별개입니다.

백엔드에 `keep_import.py`가 포함되도록 빌드하고 타이머를 설치합니다:

```bash
docker compose up -d --build --no-deps be
mkdir -p ~/.config/systemd/user
ln -sfn /home/son/prj/jira-manage/ops/jira-keep-sync.service ~/.config/systemd/user/jira-keep-sync.service
ln -sfn /home/son/prj/jira-manage/ops/jira-keep-sync.timer ~/.config/systemd/user/jira-keep-sync.timer
systemctl --user daemon-reload
systemctl --user enable --now jira-keep-sync.timer
# 인증 후 즉시 가져오기
systemctl --user start jira-keep-sync.service
journalctl --user -u jira-keep-sync.service -n 20
```

인증 파일이 없으면 타이머 실행은 건너뜁니다. 메모 본문·토큰은 동기화 로그에 출력하지 않습니다.
DB의 `keep_imports`에 `(email,note_id)`를 먼저 예약하여 재실행·동시 요청 시 중복을 막습니다.
Jira 응답이 불확실한 `unknown` 또는 프로세스 중단 후 남은 `reserved` 항목은 자동 재생성하지 않습니다.
이 경우 Jira 설명의 Keep 원문 링크로 생성 여부를 확인한 다음 수동으로 정리해야 합니다.

## Google Tasks → Jira 백로그 (현재 사용)

실제 입력 소스는 Google Tasks입니다. 기존 Keep 타이머는 비활성화했습니다.
Tasks는 개인 Gmail에서도 공식 OAuth를 사용하며 `tasks.readonly` 권한만 요청합니다.

1. 기존 로그인 OAuth 프로젝트의 [Google Tasks API](https://console.cloud.google.com/apis/library/tasks.googleapis.com)를 사용 설정합니다.
2. 앱의 `/settings`에서 **Google Tasks 연결**을 누르고, 앱에 로그인한 계정으로 읽기 권한을 허용합니다.
3. 기존 `/auth/callback`을 재사용하므로 새 리디렉션 URI를 추가할 필요가 없습니다.

OAuth 동의 화면이 테스트 상태라면 해당 계정을 테스트 사용자로 등록해야 합니다.
테스트 앱의 refresh token은 만료될 수 있으므로 만료 시 설정 화면에서 다시 연결합니다.
Google이 검증한 이메일을 앱 로그인 이메일과 비교하여 다른 계정의 Tasks가 섞이지 않게 합니다.
인증 토큰은 서버 DB의 `google_tasks_connections`에만 저장하며 상태 API는 토큰을 반환하지 않습니다.
연결 해제는 저장된 refresh token을 삭제하고 앞으로의 가져오기를 중단합니다.

1시간마다 모든 목록과 페이지에서 미완료(`needsAction`) 작업을 가져옵니다. 완료·숨김·삭제 작업은 제외하고,
하위 작업도 각 티켓으로 생성합니다. 설명에는 목록 이름, 메모, 예정일, 원문 링크를 포함합니다.
현재 연동은 새 티켓 생성용이며, 원본 수정·완료·삭제를 기존 Jira 티켓에 반영하지 않습니다.
`google_tasks_imports`의 계정·목록·작업 ID 예약으로 재실행 시 중복 생성을 막습니다.
전송 결과가 불확실한 항목은 자동 재생성하지 않고 설정 화면에 확인 필요 상태를 표시합니다.

```bash
mkdir -p ~/.config/systemd/user
ln -sfn /home/son/prj/jira-manage/ops/jira-google-tasks-sync.service ~/.config/systemd/user/jira-google-tasks-sync.service
ln -sfn /home/son/prj/jira-manage/ops/jira-google-tasks-sync.timer ~/.config/systemd/user/jira-google-tasks-sync.timer
systemctl --user daemon-reload
systemctl --user enable --now jira-google-tasks-sync.timer
# 연결한 후 즉시 조회
systemctl --user start jira-google-tasks-sync.service
journalctl --user -u jira-google-tasks-sync.service -n 20
# Google/Jira 외부 요청을 모킹하고 별도 스키마에서 통합 테스트
 docker compose exec -T be python - < tests/test_google_tasks.py
```

[Google Tasks 권한](https://developers.google.com/workspace/tasks/auth),
[할 일 조회 API](https://developers.google.com/workspace/tasks/reference/rest/v1/tasks/list).
