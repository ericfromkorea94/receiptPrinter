"""Local host-worker entry point. Reserve Keep IDs before external Jira writes."""


def import_notes(email, notes, get_db, get_cfg, create_issue):
    from source_import import import_items
    items = [dict(note, text=note.get('text', '')[:25000] + '\n\nGoogle Keep: https://keep.google.com/#NOTE/' + note['id']) for note in notes]
    return import_items(email, items, get_db, get_cfg, create_issue, 'keep')


if __name__ == '__main__':
    import json
    import sys
    from app import get_db, get_user_jira_cfg
    from jira import create_issue
    payload = json.load(sys.stdin)
    print(json.dumps(import_notes(payload['email'], payload['notes'], get_db, get_user_jira_cfg, create_issue)))
