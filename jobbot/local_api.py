"""Loopback Python API used by the dashboard launcher."""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .dashboard import snapshot
from .settings import load_settings, save_settings, settings_path


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_json(200, {"ready": True})
        elif self.path == "/snapshot":
            try:
                self.send_json(200, snapshot())
            except Exception as error:
                print(f"Dashboard snapshot failed: {error}", file=sys.stderr)
                self.send_json(500, {"error": "Could not read the workspace."})
        else:
            self.send_json(404, {"error": "Unknown endpoint."})

    def send_json(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


def main():
    if not settings_path().exists():
        save_settings(load_settings())
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        Path(sys.argv[1]).write_text(str(server.server_port))
        server.serve_forever()


if __name__ == "__main__":
    main()
