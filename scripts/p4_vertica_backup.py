"""Offline, private P4 lab backup without copying P0 raw role credentials."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import uuid
from pathlib import Path

from p4_verifier_probe import LAB, inspect

ROOT = Path(__file__).resolve().parents[1]
BACKUPS = ROOT / '.state' / 'vertica-backups'
LAB_ID = '4d2487fbdc31a3087de1bc94c5f9acc34b10bd00e6c0de69891c84878ff19e85'
LAB_IMAGE = 'sha256:333cfd060b480e17d3ed0b4b2aa481b59a88cd7587fe8ac6a7947ab64ff18c83'
SOURCES = ('AIServer', 'config')


def private_directory(path, *, create=False):
    if create and not path.exists():
        path.mkdir(mode=0o700)
    item = path.lstat()
    if (not stat.S_ISDIR(item.st_mode) or item.st_uid != os.getuid()
            or stat.S_IMODE(item.st_mode) != 0o700):
        raise RuntimeError('P4 backup directory ownership or mode invalid')


def private_file(path):
    item = path.lstat()
    if (not stat.S_ISREG(item.st_mode) or item.st_uid != os.getuid()
            or stat.S_IMODE(item.st_mode) != 0o600):
        raise RuntimeError('P4 backup file ownership or mode invalid')


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(8 * 1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def validate_archive(path, root):
    """Check all paths and file types before any extraction."""
    private_file(path)
    files = {}
    root_directory = False
    with tarfile.open(path, 'r:') as archive:
        for entry in archive:
            parts = Path(entry.name).parts
            if (not parts or parts[0] != root or len(parts) > 64
                    or entry.name.startswith('/') or '..' in parts
                    or not (entry.isdir() or entry.isfile())):
                raise RuntimeError('P4 backup archive contains unsafe entry')
            if entry.isdir() and parts == (root,):
                root_directory = True
            if entry.isfile():
                if len(parts) < 2 or entry.name in files or entry.size < 0:
                    raise RuntimeError('P4 backup archive file invalid')
                files[entry.name] = entry.size
    if not root_directory or not files:
        raise RuntimeError('P4 backup archive empty')
    return files


def verify_extraction(archives):
    """Extract to a disposable private directory and hash every file twice."""
    with tempfile.TemporaryDirectory(prefix='p4-restore-check-', dir=BACKUPS) as temporary:
        restored = Path(temporary)
        restored.chmod(0o700)
        checked_files = 0
        checked_bytes = 0
        for source, path in archives.items():
            files = validate_archive(path, source)
            with tarfile.open(path, 'r:') as archive:
                archive.extractall(restored, filter='data')
            with tarfile.open(path, 'r:') as archive:
                for entry in archive:
                    if not entry.isfile():
                        continue
                    target = restored / entry.name
                    if not target.is_file() or target.is_symlink() or target.stat().st_size != entry.size:
                        raise RuntimeError('P4 backup extracted file mismatch')
                    source_hash = hashlib.sha256()
                    with archive.extractfile(entry) as stream:
                        for block in iter(lambda: stream.read(8 * 1024 * 1024), b''):
                            source_hash.update(block)
                    if source_hash.hexdigest() != digest(target):
                        raise RuntimeError('P4 backup extracted bytes mismatch')
                    checked_files += 1
                    checked_bytes += files[entry.name]
        return {'files': checked_files, 'bytes': checked_bytes}


def stopped_lab():
    state = inspect()
    if (state['Id'] != LAB_ID or state['Image'] != LAB_IMAGE
            or state['State']['Running']
            or state['HostConfig']['Memory'] != 8 * 1024**3
            or state['HostConfig']['MemorySwap'] != 16 * 1024**3):
        raise RuntimeError('P4 lab is not stopped at its fixed baseline')
    mounts = {item['Destination'] for item in state['Mounts']}
    if mounts != {'/data', '/run/secrets/vertica_password'}:
        raise RuntimeError('P4 lab mount set changed')
    return state


def copy_directory(source, destination):
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600)
    with os.fdopen(descriptor, 'wb') as output:
        result = subprocess.run(['docker', 'cp', LAB + ':/data/' + source, '-'],
                                stdout=output, stderr=subprocess.PIPE,
                                timeout=900, check=False)
        output.flush()
        os.fsync(output.fileno())
    if result.returncode:
        raise RuntimeError('P4 offline database archive copy failed')
    stopped_lab()
    return validate_archive(destination, source)


def run():
    if ROOT != Path('/home/homeadmin/projects/etl-ai-platform'):
        raise RuntimeError('P4 backup requires deployment checkout')
    state = stopped_lab()
    if shutil.disk_usage('/home').free < 30 * 1024**3:
        raise RuntimeError('P4 backup host disk reserve failed')
    private_directory(ROOT / '.state')
    private_directory(BACKUPS, create=True)
    backup_id = uuid.uuid4().hex
    folder = BACKUPS / backup_id
    folder.mkdir(mode=0o700)
    archives = {}
    counts = {}
    for source in SOURCES:
        destination = folder / (source + '.tar')
        counts[source] = copy_directory(source, destination)
        archives[source] = destination
    verified = verify_extraction(archives)
    stopped_lab()
    if shutil.disk_usage('/home').free < 20 * 1024**3:
        raise RuntimeError('P4 backup consumed host disk reserve')
    manifest = {
        'id': backup_id,
        'created_at_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'container_id': state['Id'], 'image_id': state['Image'],
        'state': 'OFFLINE_ARCHIVE_EXTRACT_VERIFIED',
        'raw_p0_role_secret_directory': 'EXCLUDED',
        'archives': {source: {'file': path.name, 'sha256': digest(path),
                              'bytes': path.stat().st_size, 'files': len(counts[source])}
                     for source, path in archives.items()},
        'restored_files_verified': verified,
        'database_boot_restore': 'NOT_YET_TESTED',
    }
    record = folder / 'manifest.json'
    descriptor = os.open(record, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600)
    with os.fdopen(descriptor, 'w') as output:
        json.dump(manifest, output, sort_keys=True, indent=2)
        output.write('\n')
        output.flush()
        os.fsync(output.fileno())
    private_file(record)
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return {'status': manifest['state'], 'manifest': str(record),
            'manifest_sha256': digest(record),
            'archives': {source: item['sha256'] for source, item in
                         manifest['archives'].items()},
            'restored_files_verified': verified,
            'database_boot_restore': manifest['database_boot_restore']}


if __name__ == '__main__':
    try:
        print(json.dumps(run(), sort_keys=True))
    except (RuntimeError, OSError, subprocess.SubprocessError, tarfile.TarError) as error:
        print('P4 Vertica offline backup refused: ' + str(error), file=__import__('sys').stderr)
        raise SystemExit(1) from None
