"""One-shot isolated JDBC proxy that forwards COMMIT and drops its ACK.

This test sidecar never receives credentials from the test host. It only
observes protocol bytes and prints event names, never packet contents.
"""
import json
import re
import select
import socket
import time


def event(name, **facts):
    print(json.dumps({'event': name, **facts}, sort_keys=True), flush=True)


def commit_command(payload):
    return re.search(rb'(?<![A-Za-z])COMMIT(?![A-Za-z])',
                     payload, re.IGNORECASE) is not None


def serve():
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(('0.0.0.0', 15433))
        listener.listen(1)
        listener.settimeout(20)
        event('ready')
        client, _ = listener.accept()
        with client, socket.create_connection(('vertica-lab', 5433), 10) as server:
            dropping = False
            deadline = time.monotonic() + 70
            while time.monotonic() < deadline:
                for source in select.select([client, server], [], [], 1)[0]:
                    payload = source.recv(65536)
                    if not payload:
                        event('closed_after_commit' if dropping else 'closed_before_commit')
                        return
                    if source is client:
                        if commit_command(payload) and not dropping:
                            dropping = True
                            event('client_commit_forwarded')
                        server.sendall(payload)
                    elif dropping:
                        marker = b'COMMIT' in payload
                        event('server_response_suppressed', contains_commit_marker=marker)
                        return
                    else:
                        client.sendall(payload)
            event('timeout_after_commit' if dropping else 'timeout_before_commit')


if __name__ == '__main__':
    serve()
