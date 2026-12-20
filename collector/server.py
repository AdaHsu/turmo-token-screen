"""只提供 latest.json 的極薄 server。部署在 VM，經 Cloudflare Tunnel + Access
service token 對外；VM 不開公網 port。本機再驗一次 token（雙層）。"""
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

LATEST = Path(__file__).parent / "data" / "latest.json"
TOKEN = os.environ.get("RELAY_TOKEN", "")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/latest.json":
            return self.send_error(404)
        if TOKEN and self.headers.get("X-Relay-Token") != TOKEN:
            return self.send_error(401)
        body = LATEST.read_bytes() if LATEST.exists() else b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
