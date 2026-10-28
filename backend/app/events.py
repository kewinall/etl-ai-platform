"""Transactional business audit/outbox; delivery can be retried independently."""
import argparse
import time
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from app.db import connect


def emit(conn, actor_id, project_id, kind, subject_id, payload, recipients=None):
    event_id = uuid4()
    if recipients is None:
        recipients = [actor_id]
    conn.execute('''INSERT INTO audit_events(id,project_id,actor_id,kind,subject_id,payload)
        VALUES (%s,%s,%s,%s,%s,%s)''', (event_id,project_id,actor_id,kind,subject_id,Jsonb(payload)))
    conn.execute('INSERT INTO outbox(event_id,project_id,recipient_ids) VALUES (%s,%s,%s)',
                 (event_id,project_id,list(set(recipients))))
    return event_id


def insert_notification(conn, event, recipient):
    # Recheck membership at delivery; endpoints also recheck on every read.
    valid = conn.execute('''SELECT 1 FROM memberships m JOIN users u ON u.id=m.user_id
        WHERE project_id=%s AND user_id=%s AND u.active AND m.roles && u.eligible_roles''',
        (event['project_id'],recipient)).fetchone()
    if valid:
        conn.execute('''INSERT INTO notifications(id,project_id,event_id,recipient_id,kind,payload)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(event_id,recipient_id,kind) DO NOTHING''',
            (uuid4(),event['project_id'],event['event_id'],recipient,event['kind'],Jsonb(event['payload'])))


def dispatch_once():
    event_id = None
    try:
        with connect() as conn:
            event = conn.execute('''SELECT o.*,a.kind,a.payload FROM outbox o JOIN audit_events a
                ON a.id=o.event_id WHERE o.status='pending' AND o.available_at<=now() ORDER BY a.created_at,o.event_id
                LIMIT 1 FOR UPDATE OF o SKIP LOCKED''').fetchone()
            if not event:
                return False
            event_id = event['event_id']
            for recipient in event['recipient_ids']:
                insert_notification(conn,event,recipient)
            conn.execute("UPDATE outbox SET status='delivered',delivered_at=now(),last_error=NULL,attempts=attempts+1 WHERE event_id=%s", (event_id,))
        return True
    except Exception:
        if event_id is not None:
            with connect() as conn:
                conn.execute("UPDATE outbox SET attempts=attempts+1,last_error='DELIVERY_FAILED',available_at=now()+interval '2 seconds' WHERE event_id=%s AND status='pending'", (event_id,))
        raise


def main():
    from app.todos import remind_once
    parser = argparse.ArgumentParser()
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    if args.once:
        remind_once()
        dispatch_once()
        return
    while True:
        try:
            remind_once()
            delivered = dispatch_once()
        except (psycopg.Error, OSError, RuntimeError):
            delivered = False
            print('outbox delivery failed; retained for retry', flush=True)
        if not delivered:
            time.sleep(2)


if __name__ == '__main__':
    main()
