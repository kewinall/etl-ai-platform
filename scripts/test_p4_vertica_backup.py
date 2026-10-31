"""Local archive verification cases without starting Vertica or Docker."""
import io
import tarfile
import tempfile
from pathlib import Path

import p4_vertica_backup as backup


def archive(path, entries):
    with tarfile.open(path, 'w') as output:
        for name, data, kind in entries:
            item = tarfile.TarInfo(name)
            if kind == 'directory':
                item.type = tarfile.DIRTYPE
                item.mode = 0o700
                output.addfile(item)
            elif kind == 'symlink':
                item.type = tarfile.SYMTYPE
                item.linkname = data.decode()
                output.addfile(item)
            else:
                item.size = len(data)
                item.mode = 0o600
                output.addfile(item, io.BytesIO(data))
    path.chmod(0o600)


def rejected(path, root):
    try:
        backup.validate_archive(path, root)
    except RuntimeError:
        return
    raise AssertionError('unsafe Vertica backup archive accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='p4-backup-unit-') as folder:
        temporary = Path(folder)
        previous = backup.BACKUPS
        backup.BACKUPS = temporary
        try:
            good = temporary / 'AIServer.tar'
            config = temporary / 'config.tar'
            archive(good, [('AIServer', b'', 'directory'),
                           ('AIServer/catalog.bin', b'catalog\x00bytes', 'file')])
            archive(config, [('config', b'', 'directory'),
                             ('config/database.conf', b'fixed\n', 'file')])
            assert backup.validate_archive(good, 'AIServer') == {
                'AIServer/catalog.bin': 13}
            assert backup.verify_extraction({'AIServer': good, 'config': config}) == {
                'files': 2, 'bytes': 19}
            unsafe = temporary / 'unsafe.tar'
            archive(unsafe, [('AIServer', b'', 'directory'),
                             ('AIServer/../etl-ai-p0-secrets/runner', b'x', 'file')])
            rejected(unsafe, 'AIServer')
            archive(unsafe, [('AIServer', b'', 'directory'),
                             ('AIServer/link', b'../etl-ai-p0-secrets/runner', 'symlink')])
            rejected(unsafe, 'AIServer')
            unsafe.chmod(0o644)
            rejected(unsafe, 'AIServer')
        finally:
            backup.BACKUPS = previous
    print('P4 Vertica backup archive verification PASS')


if __name__ == '__main__':
    run()
