#!/usr/bin/env python3
"""Save Keep authentication locally without displaying or logging tokens."""
import getpass
import os
from pathlib import Path
import secrets
import tempfile


def main():
    import gpsoauth
    import gkeepapi
    email = input('Google account [ericfromkorea@gmail.com]: ').strip() or 'ericfromkorea@gmail.com'
    print('Follow https://github.com/simon-weber/gpsoauth#alternative-flow to obtain the oauth_token cookie.')
    cookie = getpass.getpass('oauth_token cookie (hidden): ').strip()
    if not cookie:
        raise ValueError('Empty token')
    response = gpsoauth.exchange_token(email, cookie, secrets.token_hex(8))
    token = response.get('Token')
    if not token:
        raise ValueError('Token exchange failed')
    keep = gkeepapi.Keep()
    keep.authenticate(email, token)
    config_dir = Path.home() / '.config' / 'jira-manage'
    config_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(c in email + token for c in "\n\r'\\"):
        raise ValueError('Invalid credential format')
    fd, name = tempfile.mkstemp(dir=config_dir, prefix='.keep-')
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(f"KEEP_EMAIL='{email}'\nKEEP_MASTER_TOKEN='{token}'\nKEEP_LABEL=''\n")
        os.replace(name, config_dir / 'keep.env')
    finally:
        if os.path.exists(name):
            os.unlink(name)
    print('Keep authentication saved. Run worker/keep_sync.py --dry-run to check eligible note count.')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        raise SystemExit('Keep setup failed (' + type(exc).__name__ + ')') from None
