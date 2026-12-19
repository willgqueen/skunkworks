"""Read-only local viewer of the skunkworks board: its data and graph layout.

data() is board.collect and board.log_checks narrowed to the skunkworks project, plus a layered graph
of the open items' parent and depends_on links.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402

PROJECT = "skunkworks"
NODE_W, NODE_H, GAP_X, GAP_Y = 220, 64, 60, 24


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
