"""Reject changed or redirected private restore manifests before Docker runs."""
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import p4_vertica_restore_check as restore
from p4_vertica_backup import digest
from test_p4_vertica_backup import archive


def refused(path):
    try:
        restore.source_backup(path)
    except RuntimeError:
        return
    raise AssertionError('unsafe P4 restore source accepted')


def run():
    for tables, expected in (
        (set(restore.P4_TABLES), restore.EXPECTED),
        (set(restore.P4_TABLES) | {restore.CUSTOMER_TABLE},
         restore.CUSTOMER_EXPECTED),
    ):
        with patch.object(restore, 'query', return_value='\n'.join(sorted(tables))):
            assert restore.baseline_tables('isolated-clone')[1] == expected
    with patch.object(restore, 'query', return_value='etl_ai_p4_customer.other'):
        try:
            restore.baseline_tables('isolated-clone')
        except RuntimeError:
            pass
        else:
            raise AssertionError('unknown P4 restore table accepted')
    with tempfile.TemporaryDirectory(prefix='p4-restore-source-') as folder:
        root = Path(folder)
        state = root / '.state'
        state.mkdir(mode=0o700)
        backups = state / 'vertica-backups'
        backups.mkdir(mode=0o700)
        saved = backups / ('a' * 32)
        saved.mkdir(mode=0o700)
        archives = {}
        for source in restore.SOURCES:
            path = saved / (source + '.tar')
            archive(path, [(source, b'', 'directory'),
                           (source + '/sample', b'fixed', 'file')])
            archives[source] = {'file': path.name, 'sha256': digest(path),
                                'bytes': path.stat().st_size, 'files': 1}
        manifest = {'id': saved.name, 'state': 'OFFLINE_ARCHIVE_EXTRACT_VERIFIED',
                    'container_id': restore.LAB_ID, 'image_id': restore.LAB_IMAGE,
                    'raw_p0_role_secret_directory': 'EXCLUDED', 'archives': archives}
        path = saved / 'manifest.json'
        path.write_text(json.dumps(manifest))
        path.chmod(0o600)
        previous = restore.ROOT, restore.BACKUPS
        restore.ROOT, restore.BACKUPS = root, backups
        try:
            assert restore.source_backup(path)[0] == manifest
            (saved / 'AIServer.tar').write_bytes(b'changed')
            refused(path)
            (saved / 'AIServer.tar').unlink()
            archive(saved / 'AIServer.tar', [('AIServer', b'', 'directory'),
                                             ('AIServer/sample', b'fixed', 'file')])
            redirection = saved / 'redirect.json'
            redirection.symlink_to(path)
            refused(redirection)
            manifest['raw_p0_role_secret_directory'] = 'INCLUDED'
            path.write_text(json.dumps(manifest))
            refused(path)
        finally:
            restore.ROOT, restore.BACKUPS = previous
    print('P4 Vertica restore source validation PASS')


if __name__ == '__main__':
    run()
