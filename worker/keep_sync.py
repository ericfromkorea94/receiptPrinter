#!/usr/bin/env python3
"""Read active Keep notes and hand them to the local backend container."""
import argparse
import fcntl
import json
from pathlib import Path
import stat
import subprocess

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
CONFIG = Path.home() / '.config' / 'jira-manage' / 'keep.env'


def collect_notes(keep, label_name=''):
    filters = {'archived': False, 'trashed': False}
    if label_name:
        label = keep.findLabel(label_name)
        if label is None:
            return []
        filters['labels'] = [label]
    return [{'id': note.id, 'title': note.title, 'text': note.text}
            for note in keep.find(**filters)
            if not note.deleted and (note.title.strip() or note.text.strip())]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true', help='Read Keep and report count without creating tickets')
    args = parser.parse_args()
    if not CONFIG.exists():
        parser.exit(1, 'Keep authentication required: configure ~/.config/jira-manage/keep.env (see README).\n')
    if CONFIG.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        parser.exit(1, 'Keep credentials file must have mode 600.\n')
    config = dotenv_values(CONFIG)
    email = config.get('KEEP_EMAIL', '')
    token = config.get('KEEP_MASTER_TOKEN', '')
    if not email or not token:
        parser.exit(1, 'KEEP_EMAIL and KEEP_MASTER_TOKEN are required.\n')
    import gkeepapi
    (ROOT / 'tmp').mkdir(exist_ok=True)
    with (ROOT / 'tmp' / 'keep-sync.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        keep = gkeepapi.Keep()
        keep.authenticate(email, token)
        notes = collect_notes(keep, config.get('KEEP_LABEL', '').strip())
        if args.dry_run:
            print(json.dumps({'eligible_notes': len(notes), 'dry_run': True}))
            return
        if not notes:
            print(json.dumps({'eligible_notes': 0}))
            return
        result = subprocess.run(
            ['docker', 'compose', 'exec', '-T', 'be', 'python', 'keep_import.py'],
            input=json.dumps({'email': email, 'notes': notes}), text=True,
            capture_output=True, cwd=ROOT, timeout=1800)
        if result.returncode:
            # Do not print subprocess output, which can contain note text.
            raise RuntimeError('Backend Keep import failed; inspect reserved imports before retrying')
        print(result.stdout.strip())


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # Authentication exceptions can contain credentials; expose type only.
        raise SystemExit('Keep sync failed (' + type(exc).__name__ + ')') from None
