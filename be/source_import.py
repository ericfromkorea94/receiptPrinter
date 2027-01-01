"""Durable import reservations shared by Google Tasks and legacy Keep."""
from psycopg2.extras import RealDictCursor


def import_items(email, notes, get_db, get_cfg, create_issue, source):
    table = {'keep': 'keep_imports', 'google_tasks': 'google_tasks_imports'}[source]
    cfg = get_cfg(email)
    if not cfg:
        raise ValueError('Jira is not configured for this account')
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(f'''CREATE TABLE IF NOT EXISTS {table} (
                email TEXT NOT NULL, note_id TEXT NOT NULL, state TEXT NOT NULL,
                jira_key TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (email,note_id))''')
    results = []
    for note in notes:
        note_id = note['id']
        title = (note.get('title') or note.get('text', '').split('\n')[0]).strip()[:255]
        if not title:
            continue
        with get_db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(f"INSERT INTO {table}(email,note_id,state) VALUES (%s,%s,'reserved') ON CONFLICT DO NOTHING RETURNING note_id", (email, note_id))
                if not cur.fetchone():
                    results.append({'id': note_id, 'status': 'already_seen'})
                    continue
        # Reservation is committed before Jira: a timeout or crash must never
        # automatically create a second ticket. Reconcile reserved/unknown manually.
        description = note.get('text', '')[:25000]
        try:
            key = create_issue(title, cfg, add_to_board=False, assignee_email=email, description=description)
        except Exception:
            key = None
        if not key:
            with get_db() as conn:
                with conn.cursor() as cur:
                    cur.execute(f"UPDATE {table} SET state='unknown' WHERE email=%s AND note_id=%s", (email, note_id))
            results.append({'id': note_id, 'status': 'unknown'})
            continue
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO print_jobs(title,printed_by,status,sort_order,jira_key,jira_type) VALUES (%s,%s,'backlog',COALESCE((SELECT MIN(sort_order)-1 FROM print_jobs WHERE printed_by=%s AND status='backlog'),0),%s,%s)", (title, email, email, key, 'subtask' if cfg.ticket_mode == 'SUBTASK' else 'task'))
                cur.execute(f"UPDATE {table} SET state='created',jira_key=%s WHERE email=%s AND note_id=%s", (key, email, note_id))
        results.append({'id': note_id, 'status': 'created', 'jira_key': key})
    return results
