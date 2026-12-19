"""Read-only local viewer of the skunkworks board, served on 127.0.0.1.

data() is board.collect and board.log_checks narrowed to the skunkworks project, plus a layered graph
of the open items' parent and depends_on links. The server answers GET on /, /app.js, /app.css and /data only.

Usage:
    python3 -I scripts/viewer.py [--port N] [--workspace PATH] [--no-browser]
"""
import argparse
import errno
import http.server
import json
import pathlib
import sys
import traceback
import webbrowser

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402

PROJECT = "skunkworks"
NODE_W, NODE_H, GAP_X, GAP_Y = 220, 64, 60, 24
PAGES = pathlib.Path(__file__).resolve().parent / "viewer"
ROUTES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8")}
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
           "Content-Security-Policy": "default-src 'self'"}


def layout(items):
    ids = [i["id"] for i in items]
    edges = [{"from": i["parent"], "to": i["id"], "kind": "parent"} for i in items if i["parent"] in ids]
    edges += [{"from": d, "to": i["id"], "kind": "depends_on"} for i in items for d in i["depends_on"] if d in ids]
    out, state, forward = {i: [] for i in ids}, {}, []
    for e in edges:
        out[e["from"]].append(e)

    def visit(node):
        state[node] = "open"
        for e in out[node]:
            if state.get(e["to"]) != "open":
                forward.append(e)
                if e["to"] not in state:
                    visit(e["to"])
        state[node] = "done"

    for i in ids:
        if i not in state:
            visit(i)
    layer = dict.fromkeys(ids, 0)
    for _ in ids:
        changed = False
        for e in forward:
            if layer[e["to"]] < layer[e["from"]] + 1:
                layer[e["to"]], changed = layer[e["from"]] + 1, True
        if not changed:
            break
    rows, nodes = {}, []
    for i in items:
        n = layer[i["id"]]
        row = rows[n] = rows.get(n, -1) + 1
        nodes.append({"id": i["id"], "title": i["title"], "layer": n,
                      "x": n * (NODE_W + GAP_X), "y": row * (NODE_H + GAP_Y)})
    return {"nodes": nodes, "edges": edges, "node_width": NODE_W, "node_height": NODE_H,
            "width": max((n["x"] + NODE_W for n in nodes), default=0),
            "height": max((n["y"] + NODE_H for n in nodes), default=0)}


def data(workspace, today=None):
    items, problems = board.collect(pathlib.Path(workspace), today)
    items = [i for i in items if i["project"] == PROJECT]
    return {"items": items, "waiting": board.waiting(items),
            "problems": [p for p in problems if p.startswith(f"projects/{PROJECT}/items/")],
            "log_checks": [{"item": r, "issue": i} for r, i in board.log_checks(pathlib.Path(workspace))
                           if r.startswith(f"{PROJECT}/")],
            "graph": layout(items)}


class Server(http.server.ThreadingHTTPServer):
    def __init__(self, workspace, port):
        self.workspace = workspace
        self.pages = {route: ((PAGES / name).read_bytes(), ctype) for route, (name, ctype) in ROUTES.items()}
        super().__init__(("127.0.0.1", port), Handler)


class Handler(http.server.BaseHTTPRequestHandler):
    def __getattr__(self, name):
        if name.startswith("do_"):
            return self.not_allowed
        raise AttributeError(name)

    def log_message(self, *args):
        pass

    def end_headers(self):
        for key, value in HEADERS.items():
            self.send_header(key, value)
        super().end_headers()

    def reply(self, code, body=None, ctype="text/plain; charset=utf-8", extra=()):
        body = http.HTTPStatus(code).phrase.encode() if body is None else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def host_ok(self):
        port = self.server.server_address[1]
        hosts = self.headers.get_all("Host") or []
        if len(hosts) == 1 and hosts[0] in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return True
        self.reply(403)
        return False

    def not_allowed(self):
        if self.host_ok():
            self.reply(405, extra=[("Allow", "GET")])

    def do_GET(self):
        if not self.host_ok():
            return
        if self.path == "/data":
            try:
                body = json.dumps(data(self.server.workspace)).encode()
            except Exception:
                sys.stderr.write(traceback.format_exc())
                return self.reply(500)
            return self.reply(200, body, "application/json")
        if self.path not in self.server.pages:
            return self.reply(404)
        self.reply(200, *self.server.pages[self.path])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--workspace", type=pathlib.Path, default=board.find_workspace())
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        server = Server(args.workspace.resolve(), args.port)
    except OSError as e:
        if e.errno != errno.EADDRINUSE:
            raise
        print(f"port {args.port} is in use", file=sys.stderr)
        return 1
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        print(url, flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
