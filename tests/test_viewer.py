import contextlib
import datetime
import hashlib
import http.client
import io
import json
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import board  # noqa: E402
import viewer  # noqa: E402

FIXTURE = ROOT / "tests/fixtures/viewer-workspace"
TODAY = datetime.date(2026, 12, 18)
METHODS = ["POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", "FOO"]
ROUTES = {"/": "text/html; charset=utf-8", "/app.js": "text/javascript; charset=utf-8",
          "/app.css": "text/css; charset=utf-8", "/data": "application/json"}


@contextlib.contextmanager
def serving(workspace):
    server = viewer.Server(workspace, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(10)


def fetch(port, method="GET", path="/", hosts=("127.0.0.1:{port}",)):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for host in hosts:
            conn.putheader("Host", host.format(port=port))
        conn.endheaders()
        response = conn.getresponse()
        return response.status, response.headers, response.read()
    finally:
        conn.close()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Data(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = viewer.data(FIXTURE, TODAY)
        cls.items = {i["id"]: i for i in cls.data["items"]}

    def test_only_skunkworks(self):
        raw_items, raw_problems = board.collect(FIXTURE, TODAY)
        raw_checks = board.log_checks(FIXTURE)
        self.assertIn("other", {i["project"] for i in raw_items})
        self.assertTrue(any(p.startswith("projects/other/") for p in raw_problems))
        self.assertIn("projects/skunkworks/project.md: invalid mode 'bogus' (supervised or autonomous)", raw_problems)
        self.assertTrue(any(r.startswith("other/") for r, _ in raw_checks))
        self.assertEqual({i["project"] for i in self.data["items"]}, {"skunkworks"})
        self.assertEqual(self.data["problems"], ["projects/skunkworks/items/099-broken/item.md: no frontmatter"])
        self.assertEqual(self.data["log_checks"],
                         [{"item": "skunkworks/002", "issue": '2026-12-10: task line not in the vocabulary: "task 1 finished"'}])
        self.assertEqual(json.loads(json.dumps(self.data)), self.data)

    def test_items_carry_board_fields(self):
        for item in self.data["items"]:
            for key in ("id", "title", "kind", "size", "phase", "status", "next", "waiting_on", "stale", "group",
                        "parent", "depends_on", "depth"):
                self.assertIn(key, item)
        self.assertEqual({i["waiting_on"] for i in self.data["items"]}, {"you", "claude", "items"})
        self.assertEqual(self.items["009"]["group"], "blocked")
        self.assertEqual([i for i, item in self.items.items() if item["stale"]], ["010"])
        self.assertEqual(self.items["010"]["title"], "<b>&x")
        self.assertNotIn("011", self.items)

    def test_waiting_matches_board(self):
        expected = board.waiting(self.data["items"])
        self.assertEqual(self.data["waiting"], expected)
        out = subprocess.run([sys.executable, "-I", str(ROOT / "scripts/board.py"), "--waiting", "--workspace", str(FIXTURE)],
                             capture_output=True, text=True, check=True).stdout
        section = out.split("## skunkworks", 1)[1].split("\n## ", 1)[0]
        rows = [[c.strip() for c in line.strip("|").split("|")] for line in section.splitlines() if line.startswith("| 0")]
        self.assertEqual([(i["id"], i["next"]) for i in self.data["waiting"]], [(r[0], r[-2]) for r in rows])
        self.assertEqual([r[0] for r in rows], ["009", "001", "006"])

    def test_fixture_fills_every_column(self):
        self.assertEqual({i["phase"] for i in self.data["items"]}, {"discover", "define", "develop", "deliver"})
        self.assertEqual({"blocked" if i["group"] == "blocked" else i["waiting_on"] for i in self.data["items"]},
                         {"blocked", "you", "claude", "items"})

    def test_empty_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = viewer.data(tmp, TODAY)
        self.assertEqual((d["items"], d["waiting"], d["problems"], d["log_checks"]), ([], [], [], []))
        self.assertEqual((d["graph"]["nodes"], d["graph"]["edges"]), ([], []))


class Layout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = viewer.data(FIXTURE, TODAY)["graph"]
        cls.nodes = {n["id"]: n for n in cls.graph["nodes"]}

    def at(self, layer, row):
        return {"layer": layer, "x": row * (viewer.NODE_W + viewer.GAP_X), "y": layer * (viewer.NODE_H + viewer.GAP_Y)}

    def test_parent_tree_and_chain(self):
        expected = {"009": (0, 0), "001": (0, 1), "002": (1, 0), "003": (1, 1), "006": (0, 2), "004": (2, 0),
                    "005": (1, 2), "012": (0, 3), "010": (0, 5)}
        for node_id, (layer, row) in expected.items():
            n = self.nodes[node_id]
            self.assertEqual({k: n[k] for k in ("layer", "x", "y")}, self.at(layer, row), node_id)
        self.assertEqual(self.nodes["010"]["title"], "<b>&x")
        self.assertEqual(self.graph["edges"][:4], [{"from": "001", "to": "002", "kind": "parent"},
                                                   {"from": "001", "to": "003", "kind": "parent"},
                                                   {"from": "005", "to": "004", "kind": "depends_on"},
                                                   {"from": "006", "to": "005", "kind": "depends_on"}])

    def test_cycle_returns_with_every_node(self):
        self.assertEqual(sorted(self.nodes), ["001", "002", "003", "004", "005", "006", "007", "008", "009", "010", "012"])
        self.assertEqual(self.graph["edges"][4:], [{"from": "008", "to": "007", "kind": "depends_on"},
                                                   {"from": "007", "to": "008", "kind": "depends_on"}])
        self.assertEqual({k: self.nodes["007"][k] for k in ("layer", "x", "y")}, self.at(0, 4))
        self.assertEqual({k: self.nodes["008"][k] for k in ("layer", "x", "y")}, self.at(1, 3))
        self.assertEqual(self.graph["height"], 2 * (viewer.NODE_H + viewer.GAP_Y) + viewer.NODE_H)
        cycle = viewer.layout([{"id": i, "title": i, "parent": None, "depends_on": [d]}
                               for i, d in (("001", "003"), ("002", "001"), ("003", "002"))])
        self.assertEqual([(n["id"], n["layer"]) for n in cycle["nodes"]], [("001", 0), ("002", 1), ("003", 2)])
        self.assertEqual(len(cycle["edges"]), 3)

    def test_longest_path_layers(self):
        diamond = viewer.layout([{"id": "A", "title": "A", "parent": None, "depends_on": []},
                                 {"id": "B", "title": "B", "parent": None, "depends_on": ["A"]},
                                 {"id": "C", "title": "C", "parent": None, "depends_on": ["A", "B"]}])
        self.assertEqual([(n["id"], n["layer"]) for n in diamond["nodes"]], [("A", 0), ("B", 1), ("C", 2)])

    def test_canvas_covers_nodes(self):
        self.assertEqual(self.graph["width"], max(n["x"] for n in self.graph["nodes"]) + viewer.NODE_W)
        self.assertEqual(self.graph["height"], max(n["y"] for n in self.graph["nodes"]) + viewer.NODE_H)
        self.assertEqual(viewer.layout([])["width"], 0)


class Serve(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.serving = serving(FIXTURE)
        cls.server = cls.serving.__enter__()
        cls.port = cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.serving.__exit__(None, None, None)

    def get(self, *args, **kwargs):
        status, headers, body = fetch(self.port, *args, **kwargs)
        for key, value in viewer.HEADERS.items():
            self.assertEqual(headers[key], value)
        return status, headers, body

    def test_binds_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_routes(self):
        for path, ctype in ROUTES.items():
            status, headers, body = self.get(path=path)
            self.assertEqual((status, headers["Content-Type"]), (200, ctype), path)
            self.assertEqual(headers["Content-Security-Policy"], "default-src 'self'; frame-ancestors 'none'")
            if path == "/data":
                self.assertEqual(json.loads(body), viewer.data(FIXTURE))
            else:
                self.assertEqual(body, (viewer.PAGES / viewer.ROUTES[path][0]).read_bytes())
        page = (viewer.PAGES / "index.html").read_text()
        self.assertNotRegex(page, r"<script(?![^>]*\bsrc=)")
        self.assertIn('src="/app.js"', page)
        self.assertIn('href="/app.css"', page)

    def test_unknown_path_404(self):
        self.assertEqual(self.get(path="/nope")[0], 404)

    def test_traversal_404(self):
        for path in ("/../scripts/board.py", "/scripts/viewer.py", "/app.js/../x", "/viewer/app.js",
                     "/%2e%2e/scripts/board.py", "/index.html", "/data/../app.js"):
            status, _, body = self.get(path=path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"import", body)

    def test_other_methods(self):
        for method in METHODS:
            status, headers, _ = self.get(method)
            self.assertEqual((status, headers["Allow"]), (405, "GET"), method)
            self.assertEqual(self.get(method, hosts=("evil.com:{port}",))[0], 403, method)

    def test_host_check(self):
        other = str(self.port + 1)
        for hosts in (("evil.com:{port}",), ("127.0.0.1",), ("localhost",), ("localhost:" + other,),
                      ("127.0.0.1:{port}.evil.com",), (), ("127.0.0.1:{port}", "127.0.0.1:{port}")):
            self.assertEqual(self.get(hosts=hosts)[0], 403, hosts)
            self.assertEqual(self.get(path="/nope", hosts=hosts)[0], 403, hosts)
        for host in ("127.0.0.1:{port}", "localhost:{port}"):
            self.assertEqual(self.get(hosts=(host,))[0], 200, host)

    def test_data_error_500_then_serves(self):
        with mock.patch.object(viewer, "data", side_effect=RuntimeError("boom")), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(self.get(path="/data")[0], 500)
        self.assertIn("RuntimeError: boom", err.getvalue())
        self.assertEqual(self.get(path="/data")[0], 200)


class ReadOnly(unittest.TestCase):
    def test_no_route_writes(self):
        def snapshot(root):
            return {p: (p.stat().st_mtime_ns, p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest())
                    for p in sorted(root.rglob("*"))}

        with tempfile.TemporaryDirectory() as tmp:
            workspace = pathlib.Path(tmp) / "workspace"
            shutil.copytree(FIXTURE, workspace)
            before = snapshot(pathlib.Path(tmp))
            with serving(workspace) as server:
                port = server.server_address[1]
                for path in [*ROUTES, "/nope"]:
                    for method in ["GET", *METHODS]:
                        fetch(port, method, path)
                self.assertEqual(fetch(port, path="/data")[0], 200)
            self.assertEqual(snapshot(pathlib.Path(tmp)), before)


class Page(unittest.TestCase):
    html = (viewer.PAGES / "index.html").read_text()
    js = (viewer.PAGES / "app.js").read_text()
    css = (viewer.PAGES / "app.css").read_text()

    def test_no_html_injection_sinks(self):
        for name, source in (("index.html", self.html), ("app.js", self.js)):
            for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
                self.assertNotIn(sink, source, f"{name}: {sink}")

    def test_loads_only_own_assets(self):
        self.assertEqual(re.findall(r'\b(?:src|href)="([^"]*)"', self.html), ["/app.css", "/app.js"])
        self.assertEqual(re.findall(r"<script\b[^>]*>([\s\S]*?)</script>", self.html), [""])
        self.assertEqual(re.findall(r"<link\b[^>]*>", self.html), ['<link rel="stylesheet" href="/app.css">'])
        self.assertNotRegex(self.html, r"<style\b|\sstyle\s*=|\son\w+\s*=")

    def test_polls_data_and_states(self):
        self.assertRegex(self.js, r'fetch\("/data"')
        self.assertRegex(self.js, r"POLL_MS = 5000;")
        self.assertIn("setInterval(poll, POLL_MS)", self.js)
        self.assertIn("not updating", self.js)
        self.assertIn("No open skunkworks items.", self.js)

    def test_board_columns_and_copy(self):
        self.assertIn('["discover", "define", "develop", "deliver"]', self.js)
        self.assertIn('[["blocked", "Blocked"], ["you", "You"], ["claude", "Claude"], ["items", "Other items"]]', self.js)
        for needle in ("localStorage.getItem", "localStorage.setItem", "navigator.clipboard.writeText",
                       '"/hq skunkworks "', '"readonly"', ".select()"):
            self.assertIn(needle, self.js)

    def test_graph_svg_with_full_labels(self):
        self.assertIn('SVG_NS = "http://www.w3.org/2000/svg"', self.js)
        self.assertIn("document.createElementNS(SVG_NS, tag)", self.js)
        self.assertIn('svg("title")', self.js)
        self.assertIn("tip.textContent = `${n.id} ${n.title}`", self.js)

    def test_graph_edge_kinds_distinct_with_legend(self):
        self.assertIn("graph-edge edge-${kind}", self.js)
        self.assertRegex(self.css, r"\.edge-depends_on \{[^}]*stroke-dasharray")
        self.assertNotIn("edge-parent", self.css)
        self.assertIn('svg("marker"', self.js)
        self.assertIn('[["parent", "Parent \u2192 child"], ["depends_on", "Dependency \u2192 dependent"]]', self.js)
        self.assertIn('"graph-legend"', self.js)

    def test_graph_scrolls_horizontally(self):
        self.assertIn('"graph-scroll"', self.js)
        self.assertRegex(self.css, r"\.graph-scroll \{[^}]*overflow-x: auto")


class Main(unittest.TestCase):
    def run_main(self, argv, during=None):
        def serve(server):
            self.server = server
            if during:
                during(server)
            raise KeyboardInterrupt

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(viewer.Server, "serve_forever", autospec=True, side_effect=serve), \
                mock.patch("webbrowser.open") as browser, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = viewer.main(argv)
        return code, out.getvalue(), err.getvalue(), browser

    def test_prints_url_and_opens_browser(self):
        port = free_port()
        code, out, err, browser = self.run_main(["--port", str(port)])
        url = f"http://127.0.0.1:{port}/"
        self.assertEqual((code, out, err), (0, url + "\n", ""))
        browser.assert_called_once_with(url)
        self.assertEqual(self.server.server_address, ("127.0.0.1", port))

    def test_no_browser(self):
        code, out, _, browser = self.run_main(["--port", "0", "--no-browser"])
        self.assertEqual((code, out), (0, f"http://127.0.0.1:{self.server.server_address[1]}/\n"))
        browser.assert_not_called()

    def test_ctrl_c_exits_clean(self):
        code, _, err, _ = self.run_main(["--port", "0", "--no-browser"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.server.socket.fileno(), -1)

    def test_workspace_reaches_data(self):
        got = {}

        def during(server):
            client = threading.Thread(target=lambda: got.update(r=fetch(server.server_address[1], path="/data")),
                                      daemon=True)
            client.start()
            server.timeout = 10
            server.handle_request()
            client.join(10)

        with mock.patch.object(viewer, "data", return_value={"ok": True}) as data:
            self.run_main(["--port", "0", "--no-browser", "--workspace", str(FIXTURE)], during)
        data.assert_called_once_with(FIXTURE.resolve())
        self.assertEqual((got["r"][0], json.loads(got["r"][2])), (200, {"ok": True}))

    def test_port_out_of_range(self):
        for value in ("-1", "65536"):
            with self.assertRaises(SystemExit) as exit_, contextlib.redirect_stderr(io.StringIO()) as err:
                viewer.main(["--port", value, "--no-browser"])
            self.assertEqual(exit_.exception.code, 2, value)
            self.assertIn(f"{value} is not in 0-65535", err.getvalue())

    def test_port_in_use(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            code, out, err, browser = self.run_main(["--port", str(port)])
        self.assertEqual((code, out, err), (1, "", f"port {port} is in use\n"))
        browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
