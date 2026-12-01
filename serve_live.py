import argparse
from http.server import HTTPServer

from delivery.http import LiveRequestHandler
from delivery.runtime import open_runtime


class ReadyHandler(LiveRequestHandler):
    def do_GET(self):
        if self.path == '/healthz':
            self._reply(200, {'ready': True})
        else:
            self._reply(404, {'error': 'UNKNOWN_ROUTE', 'message': 'unknown live operation'})


def main():
    parser = argparse.ArgumentParser(description='Run the read-aloud live audio API')
    parser.add_argument('--host', choices=('127.0.0.1', 'localhost'), default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--db', default='live.sqlite3')
    args = parser.parse_args()
    runtime = open_runtime(args.db)
    try:
        with HTTPServer(('127.0.0.1', args.port), ReadyHandler) as server:
            server.runtime = runtime
            print(f'Listening on http://127.0.0.1:{server.server_port}', flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        runtime.close()


if __name__ == '__main__':
    main()
