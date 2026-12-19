"use strict";

const POLL_MS = 5000;
let lastGood = null;
let polling = false;
let failedSince = null;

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

function renderWaiting(container, waiting) {
  container.replaceChildren();
}

function renderBoard(container, items) {
  if (!items.length) {
    container.replaceChildren(el("p", "No open skunkworks items.", "empty"));
    return;
  }
  container.replaceChildren();
}

function renderGraph(container, graph) {
  container.replaceChildren();
}

function render(data) {
  renderWaiting(document.getElementById("waiting"), data.waiting);
  renderBoard(document.getElementById("board"), data.items);
  renderGraph(document.getElementById("graph"), data.graph);
}

async function poll() {
  if (polling) return;
  polling = true;
  try {
    const response = await fetch("/data", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    lastGood = { data, at: new Date() };
    failedSince = null;
    render(data);
  } catch {
    failedSince = failedSince || new Date();
  } finally {
    renderNotices();
    polling = false;
  }
}

poll();
setInterval(poll, POLL_MS);
