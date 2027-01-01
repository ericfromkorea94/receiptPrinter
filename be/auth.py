import os
import secrets
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from authlib.integrations.starlette_client import OAuth
from jose import jwt, JWTError

ALGORITHM = "HS256"
SECRET_KEY = os.environ["SECRET_KEY"]
REDIRECT_URI = os.environ.get("REDIRECT_URI")  # https://utility.ericfromkorea.com/jira-manage/auth/callback

oauth = OAuth()
oauth.register(
    name="google",
    client_id=os.environ["GOOGLE_CLIENT_ID"],
    client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)

_bearer = HTTPBearer()

router = APIRouter(prefix="/auth")


def require_auth(credentials: HTTPAuthorizationCredentials = Depends(_bearer)):
    try:
        return jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")


@router.get("/login")
async def login(request: Request):
    redirect_uri = REDIRECT_URI or str(request.url_for("auth_callback"))
    return await oauth.google.authorize_redirect(request, redirect_uri)


@router.post('/tasks/connect')
async def connect_tasks(request: Request, user=Depends(require_auth)):
    from app import get_user_jira_cfg
    from google_tasks import SCOPE
    if not get_user_jira_cfg(user['email']):
        raise HTTPException(400, '먼저 Jira 연동을 설정해주세요.')
    state = 'tasks_' + secrets.token_urlsafe(32)
    request.session['tasks_connect_' + state] = user['email']
    redirect_uri = REDIRECT_URI or str(request.url_for('auth_callback'))
    response = await oauth.google.authorize_redirect(
        request, redirect_uri, state=state,
        scope='openid email profile ' + SCOPE,
        access_type='offline', prompt='consent', login_hint=user['email'])
    return {'url': response.headers['location']}


@router.get("/callback", name="auth_callback")
async def auth_callback(request: Request):
    token = await oauth.google.authorize_access_token(request)
    user = token["userinfo"]
    state = request.query_params.get('state', '')
    if state.startswith('tasks_'):
        expected = request.session.pop('tasks_connect_' + state, None)
        if not expected or user.get('email_verified') is not True or user['email'].casefold() != expected.casefold():
            raise HTTPException(403, '앱에 로그인한 계정과 같은 Google 계정을 선택해주세요.')
        from app import get_db
        from google_tasks import save_connection
        save_connection(get_db, expected, token)
        # The public proxy prefixes root-relative redirects with /jira-manage.
        return RedirectResponse('/settings?google_tasks=connected')
    jwt_token = jwt.encode(
        {
            "email": user["email"],
            "name": user["name"],
            "picture": user.get("picture", ""),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    return RedirectResponse(f"/?token={jwt_token}")


@router.get("/me")
async def me(user=Depends(require_auth)):
    return user
