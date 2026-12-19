"use strict";

const POLL_MS = 5000;
let lastGood = null;
let lastText = null;
let polling = false;
let failedSince = null;
const PHASES = ["discover", "define", "develop", "deliver"];
const WAITING = [["blocked", "Blocked"], ["you", "You"], ["claude", "Claude"], ["items", "Other items"]];
const VIEWS = {
  phase: { label: "By phase", columns: PHASES.map(p => [p, p]), key: i => i.phase },
  waiting: { label: "By waiting on", columns: WAITING, key: i => (i.group === "blocked" ? "blocked" : i.waiting_on) },
};
const VIEW_KEY = "skunkworks-board-view";
const COMMAND = "/hq skunkworks ";
let boardView = loadView();
const SVG_NS = "http://www.w3.org/2000/svg";
const ARROW_ID = "skunkworks-graph-arrow";
const EDGE_KINDS = [["parent", "Parent → child"], ["depends_on", "Dependency → dependent"]];
const GRAPH_MARGIN = 24;
const BACK_REACH = 30;
const SCROLLERS = [".graph-scroll", ".columns"];

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function renderNotices() {
  const data = lastGood && lastGood.data;
  const notices = [];
  if (failedSince) {
    const since = lastGood ? `last update ${lastGood.at.toLocaleTimeString()}` : "no data loaded yet";
    notices.push(el("p", `Board not updating since ${failedSince.toLocaleTimeString()} (${since}).`, "notice stale"));
  }
  const problems = data ? [...data.problems, ...data.log_checks.map(c => `${c.item}: ${c.issue}`)] : [];
  if (problems.length) {
    const box = el("div", undefined, "notice problems");
    const list = el("ul");
    list.replaceChildren(...problems.map(p => el("li", p)));
    box.replaceChildren(el("p", "Workspace problems:"), list);
    notices.push(box);
  }
  document.getElementById("notices").replaceChildren(...notices);
}

function loadView() {
  try {
    const view = localStorage.getItem(VIEW_KEY);
    return Object.hasOwn(VIEWS, view) ? view : "phase";
  } catch {
    return "phase";
  }
}

function saveView(view) {
  boardView = view;
  try {
    localStorage.setItem(VIEW_KEY, view);
  } catch {}
}

function copyControl(id) {
  const text = COMMAND + id;
  const box = el("span", undefined, "copy");
  const button = el("button", "Copy");
  button.type = "button";
  button.title = text;
  button.setAttribute("aria-label", `Copy ${text}`);
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = "Copied";
      setTimeout(() => { button.textContent = "Copy"; }, 1500);
    } catch {
      const field = el("input", undefined, "copy-field");
      field.setAttribute("readonly", "");
      field.value = text;
      box.replaceChildren(button, field);
      field.select();
    }
  });
  box.append(button);
  return box;
}

function renderWaiting(container, waiting) {
  if (!waiting.length) {
    container.replaceChildren(el("p", "Nothing is waiting on you.", "empty"));
    return;
  }
  const list = el("ul", undefined, "waiting-list");
  list.replaceChildren(...waiting.map(item => {
    const entry = el("li");
    entry.append(el("span", item.id, "id"), el("span", item.title, "title"), el("span", item.next, "next"),
      copyControl(item.id));
    return entry;
  }));
  container.replaceChildren(list);
}

function card(item) {
  const node = el("article", undefined, item.stale ? "card is-stale" : "card");
  const head = el("p", undefined, "card-head");
  head.append(el("span", item.id, "id"), el("span", item.title, "title"));
  if (item.stale) head.append(el("span", "Stale", "stale-mark"));
  node.append(head, el("p", `${item.kind} · ${item.size} · ${item.phase}`, "meta"), el("p", item.next, "next"),
    el("p", `Waiting on: ${item.waiting_on}`, "meta"), copyControl(item.id));
  return node;
}

function columns(items) {
  const view = VIEWS[boardView];
  const known = new Map(view.columns.map(([key, label]) => [key, { label, items: [] }]));
  const other = { label: "Other", items: [] };
  for (const item of items) (known.get(view.key(item)) || other).items.push(item);
  return [...known.values(), ...(other.items.length ? [other] : [])];
}

function renderBoard(container, items) {
  if (!items.length) {
    container.replaceChildren(el("p", "No open skunkworks items.", "empty"));
    return;
  }
  const toggle = el("div", undefined, "view-toggle");
  toggle.setAttribute("role", "group");
  toggle.setAttribute("aria-label", "Board columns");
  for (const [view, { label }] of Object.entries(VIEWS)) {
    const button = el("button", label);
    button.type = "button";
    button.setAttribute("aria-pressed", String(view === boardView));
    button.addEventListener("click", () => {
      saveView(view);
      renderBoard(container, items);
    });
    toggle.append(button);
  }
  const board = el("div", undefined, "columns");
  board.replaceChildren(...columns(items).map(column => {
    const node = el("section", undefined, "column");
    node.append(el("h3", `${column.label} (${column.items.length})`), ...column.items.map(card));
    return node;
  }));
  container.replaceChildren(toggle, board);
}

function svg(tag, attrs, className) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, String(value));
  if (className) node.setAttribute("class", className);
  return node;
}

function truncate(text, max) {
  const chars = [...text];
  return chars.length > max ? chars.slice(0, max - 1).join("") + "…" : text;
}

function edgeClass(kind) {
  return `graph-edge edge-${kind}`;
}

function edgePath(from, to, w, h) {
  if (to.y > from.y) {
    const [x1, y1, x2, y2] = [from.x + w / 2, from.y + h, to.x + w / 2, to.y];
    const mid = (y1 + y2) / 2;
    return `M${x1},${y1} C${x1},${mid} ${x2},${mid} ${x2},${y2}`;
  }
  const r = BACK_REACH;
  const [x1, y1, x2, y2] = [from.x + w - r, from.y + h, to.x + w - r, to.y];
  const [side, mid] = [Math.max(from.x, to.x) + w + r, (y1 + y2) / 2];
  return `M${x1},${y1} C${x1},${y1 + r} ${side},${y1 + r} ${side},${mid} S${x2},${y2 - r} ${x2},${y2}`;
}

function legend() {
  const list = el("ul", undefined, "graph-legend");
  list.replaceChildren(...EDGE_KINDS.map(([kind, label]) => {
    const sample = svg("svg", { width: 40, height: 10, viewBox: "0 0 40 10", "aria-hidden": "true" });
    sample.append(svg("line", { x1: 0, y1: 5, x2: 36, y2: 5, "marker-end": `url(#${ARROW_ID})` }, edgeClass(kind)));
    const entry = el("li");
    entry.append(sample, el("span", label));
    return entry;
  }));
  return list;
}

function renderGraph(container, graph) {
  if (!graph.nodes.length) {
    container.replaceChildren(el("p", "No items to graph.", "empty"));
    return;
  }
  const { node_width: w, node_height: h } = graph;
  const [width, height] = [graph.width + 2 * GRAPH_MARGIN, graph.height + 2 * GRAPH_MARGIN];
  const canvas = svg("svg", { width, height, viewBox: `${-GRAPH_MARGIN} ${-GRAPH_MARGIN} ${width} ${height}` },
    "graph-canvas");
  canvas.setAttribute("aria-label", "Item graph");
  const marker = svg("marker", { id: ARROW_ID, viewBox: "0 0 10 10", refX: 10, refY: 5, markerWidth: 6,
    markerHeight: 6, orient: "auto" });
  marker.append(svg("path", { d: "M0,0 L10,5 L0,10 z" }, "graph-arrow"));
  const defs = svg("defs");
  defs.append(marker);
  const byId = new Map(graph.nodes.map(n => [n.id, n]));
  const edges = graph.edges.filter(e => byId.has(e.from) && byId.has(e.to)).map(e =>
    svg("path", { d: edgePath(byId.get(e.from), byId.get(e.to), w, h), "marker-end": `url(#${ARROW_ID})` },
      edgeClass(e.kind)));
  const nodes = graph.nodes.map(n => {
    const group = svg("g", { transform: `translate(${n.x},${n.y})` }, "graph-node");
    const tip = svg("title");
    tip.textContent = `${n.id} ${n.title}`;
    const id = svg("text", { x: 10, y: 24 }, "graph-id");
    id.textContent = n.id;
    const title = svg("text", { x: 10, y: 46 }, "graph-title");
    title.textContent = truncate(n.title, Math.floor((w - 20) / 7));
    group.append(tip, svg("rect", { width: w, height: h, rx: 8 }), id, title);
    return group;
  });
  canvas.append(defs, ...edges, ...nodes);
  const scroll = el("div", undefined, "graph-scroll");
  scroll.append(canvas);
  container.replaceChildren(legend(), scroll);
}

function render(data) {
  const left = SCROLLERS.map(s => document.querySelector(s)?.scrollLeft);
  renderWaiting(document.getElementById("waiting"), data.waiting);
  renderBoard(document.getElementById("board"), data.items);
  renderGraph(document.getElementById("graph"), data.graph);
  SCROLLERS.forEach((s, i) => {
    const node = document.querySelector(s);
    if (node && left[i]) node.scrollLeft = left[i];
  });
}

async function poll() {
  if (polling) return;
  polling = true;
  const [text0, failed0] = [lastText, failedSince];
  try {
    const response = await fetch("/data", { cache: "no-store", signal: AbortSignal.timeout(POLL_MS) });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const text = await response.text();
    const data = JSON.parse(text);
    lastGood = { data, at: new Date() };
    failedSince = null;
    if (text !== lastText) {
      render(data);
      lastText = text;
    }
  } catch {
    failedSince = failedSince || new Date();
  } finally {
    if (lastText !== text0 || failedSince !== failed0) renderNotices();
    polling = false;
  }
}

poll();
setInterval(poll, POLL_MS);
