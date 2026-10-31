"""Private host-only credentials for dedicated P4 trial Vertica identities.

These are generated once and never returned by an API, printed, or copied to
the repository. Provisioning and recovery must not consume the P0 test roles.
"""
import os
import re
import secrets
import stat
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / '.secrets' / 'p4-runtime'
ROLES = {
    'runner': 'etl_ai_trial_runner',
    'verifier': 'etl_ai_trial_verifier',
    'fencer': 'etl_ai_trial_fencer',
}


def _directory(path):
    item = path.lstat()
    if (not stat.S_ISDIR(item.st_mode) or item.st_uid != os.getuid()
            or stat.S_IMODE(item.st_mode) != 0o700):
        raise RuntimeError('P4 credential directory ownership or mode invalid')


def _private_file(path):
    item = path.lstat()
    if (not stat.S_ISREG(item.st_mode) or item.st_uid != os.getuid()
            or stat.S_IMODE(item.st_mode) != 0o600
            or not 1 <= item.st_size <= 128):
        raise RuntimeError('P4 credential file ownership or mode invalid')


def provision_once(store=STORE):
    """Atomically publish three random credentials or validate an existing set."""
    parent = store.parent
    _directory(parent)
    if store.exists() or store.is_symlink():
        _directory(store)
        if {item.name for item in store.iterdir()} != set(ROLES):
            raise RuntimeError('P4 credential set incomplete or unexpected')
        for role in ROLES:
            read(role, store)
        return False
    temporary = parent / (store.name + '.next-' + secrets.token_hex(8))
    temporary.mkdir(mode=0o700)
    try:
        for role in ROLES:
            value = secrets.token_urlsafe(48).encode('ascii')
            if not re.fullmatch(rb'[A-Za-z0-9_-]{64}', value):
                raise RuntimeError('P4 generated credential invalid')
            descriptor = os.open(temporary / role,
                                 os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600)
            with os.fdopen(descriptor, 'wb') as output:
                output.write(value)
                output.flush()
                os.fsync(output.fileno())
        directory = os.open(temporary, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        os.rename(temporary, store)
        directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return True
    except BaseException:
        if temporary.exists():
            for item in temporary.iterdir():
                item.unlink()
            temporary.rmdir()
        raise


def read(role, store=STORE):
    if role not in ROLES:
        raise RuntimeError('P4 credential role invalid')
    _directory(store.parent)
    _directory(store)
    target = store / role
    _private_file(target)
    descriptor = os.open(target, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, 'rb') as source:
        opened = os.fstat(source.fileno())
        if (not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.getuid()
                or stat.S_IMODE(opened.st_mode) != 0o600
                or not 1 <= opened.st_size <= 128):
            raise RuntimeError('P4 credential file changed while reading')
        value = source.read(129)
    if not re.fullmatch(rb'[A-Za-z0-9_-]{64}', value):
        raise RuntimeError('P4 credential content invalid')
    return value
