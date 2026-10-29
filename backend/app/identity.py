"""Server-side opaque sessions and single-use identity tokens."""
import base64
import hashlib
import hmac
import os
import secrets
import unicodedata
from pathlib import Path
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from psycopg.types.json import Jsonb

from app.contracts import DomainError
from app.db import connect

HASHER = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
DUMMY_HASH = HASHER.hash(secrets.token_urlsafe(32))
ROLES = {'viewer', 'editor', 'reviewer', 'operator', 'project_admin', 'source_owner', 'data_reader'}


def token_digest(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def password_hash(password):
    if not 12 <= len(password) <= 128 or any(unicodedata.category(c) == 'Cc' for c in password):
        raise DomainError(422, 'PASSWORD_POLICY', '密碼需為12–128字元，不可含控制字元。')
    if password.lower() in {'password1234', 'password12345', '123456789012', 'qwerty12345678',
                            'administrator', 'changeme12345'} or len(set(password)) < 4:
        raise DomainError(422, 'PASSWORD_WEAK', '請使用較難猜測的密碼。')
    return HASHER.hash(password)


def audit(conn, actor_id, subject_id, action, detail=None):
    conn.execute('INSERT INTO identity_audit(id,actor_id,subject_id,action,detail) VALUES (%s,%s,%s,%s,%s)',
                 (uuid4(), actor_id, subject_id, action, Jsonb(detail or {})))


def origin_guard(request, media_type='application/json'):
    origin = os.environ.get('ETL_AI_ORIGIN', 'http://192.168.88.150:18443')
    mode = os.environ.get('ETL_AI_MODE', 'production')
    if mode != 'trial_http' and (not origin.startswith('https://') or
                               request.headers.get('x-forwarded-proto', request.url.scheme) != 'https'):
        raise DomainError(403, 'HTTPS_REQUIRED', '正式模式必須使用HTTPS。')
    if request.headers.get('origin') != origin:
        raise DomainError(403, 'ORIGIN_DENIED', '請由平台原始頁面送出。')
    if request.headers.get('content-type', '').split(';',1)[0].strip().lower()!=media_type:
        raise DomainError(415, 'JSON_REQUIRED' if media_type=='application/json' else 'BINARY_REQUIRED',
                          '請使用此端點指定的內容型別。')


def issue_token(conn, user_id, kind, raw=None):
    raw = raw or secrets.token_urlsafe(32)
    # Reissuing invalidates previous outstanding tokens of the same purpose.
    conn.execute('UPDATE identity_tokens SET consumed_at=now() WHERE user_id=%s AND consumed_at IS NULL',
                 (user_id,))
    conn.execute('INSERT INTO identity_tokens(digest,user_id,kind) VALUES (%s,%s,%s)',
                 (token_digest(raw), user_id, kind))
    return raw


def bootstrap_token():
    with connect() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(59004001)')
        if conn.execute('SELECT 1 FROM users WHERE is_admin LIMIT 1').fetchone():
            raise DomainError(409, 'ALREADY_INITIALIZED', '首位管理員已存在。')
        conn.execute("UPDATE identity_tokens SET consumed_at=now() WHERE kind='bootstrap' AND consumed_at IS NULL")
        return issue_token(conn, None, 'bootstrap')


def consume_identity_token(raw, username, password):
    encoded = password_hash(password)
    with connect() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(59004001)')
        token = conn.execute('''SELECT *,expires_at>now() valid FROM identity_tokens
            WHERE digest=%s FOR UPDATE''', (token_digest(raw),)).fetchone()
        if not token or token['consumed_at'] or not token['valid']:
            raise DomainError(400, 'TOKEN_INVALID', '啟用或重設連結無效或已使用。')
        if token['kind'] == 'bootstrap':
            if conn.execute('SELECT 1 FROM users WHERE is_admin LIMIT 1').fetchone():
                raise DomainError(409, 'ALREADY_INITIALIZED', '首位管理員已存在。')
            user_id = uuid4()
            conn.execute('''INSERT INTO users(id,person_id,username,password_hash,is_admin,eligible_roles)
                VALUES (%s,%s,%s,%s,true,%s)''', (user_id, uuid4(), username, encoded, sorted(ROLES)))
        else:
            user = conn.execute('SELECT * FROM users WHERE id=%s FOR UPDATE',
                                (token['user_id'],)).fetchone()
            if not user['active'] or username != user['username']:
                raise DomainError(400, 'TOKEN_INVALID', '啟用或重設連結無效或已使用。')
            user_id = user['id']
            conn.execute('UPDATE users SET password_hash=%s,auth_version=auth_version+1 WHERE id=%s',
                         (encoded, user_id))
            conn.execute('UPDATE sessions SET revoked_at=now() WHERE user_id=%s', (user_id,))
        conn.execute('UPDATE identity_tokens SET consumed_at=now() WHERE digest=%s', (token['digest'],))
        conn.execute('DELETE FROM login_limits WHERE username=%s', (username,))
        audit(conn, user_id, user_id, token['kind'] + '_completed')
        return {'status': 'ready', 'username': username}


def login(username, password):
    error = None
    result = None
    with connect() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1))', (username,))
        conn.execute('INSERT INTO login_limits(username) VALUES (%s) ON CONFLICT DO NOTHING', (username,))
        limit = conn.execute('''SELECT *,locked_until>now() locked,
            window_start < now()-interval '15 minutes' expired FROM login_limits
            WHERE username=%s FOR UPDATE''', (username,)).fetchone()
        if limit['locked']:
            error = DomainError(429, 'LOGIN_LOCKED', '登入嘗試過多，請15分鐘後再試。')
        else:
            user = conn.execute('SELECT * FROM users WHERE username=%s FOR UPDATE', (username,)).fetchone()
            try:
                valid = HASHER.verify(user['password_hash'] if user and user['password_hash'] else DUMMY_HASH,
                                      password)
            except (VerificationError, InvalidHashError):
                valid = False
            if not valid or not user or not user['active']:
                failures = 1 if limit['expired'] else limit['failures'] + 1
                conn.execute('''UPDATE login_limits SET failures=%s,
                    window_start=CASE WHEN %s THEN now() ELSE window_start END,
                    locked_until=CASE WHEN %s>=5 THEN now()+interval '15 minutes' ELSE NULL END
                    WHERE username=%s''', (failures, limit['expired'], failures, username))
                audit(conn, None, user['id'] if user else None, 'login_failed')
                error = DomainError(401, 'LOGIN_FAILED', '帳號或密碼不正確，或帳號已停用。')
            else:
                conn.execute('DELETE FROM login_limits WHERE username=%s', (username,))
                if HASHER.check_needs_rehash(user['password_hash']):
                    conn.execute('UPDATE users SET password_hash=%s WHERE id=%s', (HASHER.hash(password),user['id']))
                raw, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                conn.execute('INSERT INTO sessions(token_digest,user_id,auth_version,csrf_digest,mode) VALUES (%s,%s,%s,%s,%s)',
                             (token_digest(raw),user['id'],user['auth_version'],token_digest(csrf),os.environ.get('ETL_AI_MODE','production')))
                audit(conn, user['id'], user['id'], 'login_success')
                result = (raw, csrf, {'id': str(user['id']), 'username': username, 'is_admin': user['is_admin']})
    # Raising outside the transaction preserves failed-attempt accounting.
    if error:
        raise error
    return result


def derived_token(nonce):
    key = Path(os.environ.get('ETL_AI_IDENTITY_KEY_FILE', '/run/secrets/identity_key')).read_bytes()
    if len(key) < 32:
        raise RuntimeError('identity key must have at least 32 random bytes')
    return base64.urlsafe_b64encode(hmac.digest(key, nonce.encode(), 'sha256')).decode().rstrip('=')
