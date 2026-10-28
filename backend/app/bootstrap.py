"""Write the first-admin URL to a private local file; never print the token."""
import argparse
import os
from pathlib import Path

from app.identity import bootstrap_token


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    path = Path(args.output)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        token = bootstrap_token()
        origin = os.environ.get('ETL_AI_ORIGIN', 'http://192.168.88.150:18443')
        with os.fdopen(fd, 'w') as file:
            file.write(f'{origin}/#activate={token}\n')
            file.flush()
            os.fsync(file.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    print('First-admin activation URL saved to private local file.')


if __name__ == '__main__':
    main()
