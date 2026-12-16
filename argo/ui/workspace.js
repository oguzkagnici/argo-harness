"use strict";
const $ = id => document.getElementById(id);
const tabs = [...document.querySelectorAll("[data-tab]")];
let token = "", tab = "sessions", id = "", cursor = null, request, busy = false;
let lists = {sessions: [], goals: [], approvals: []};
const title = row => row.goal || row.tool || row.id;
const label = value => {
  if (value === "final") return "Completed";
  const words = String(value || "").replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
};
const date = ts => ts ? new Date(ts * 1000).toLocaleString() : "";
function add(parent, tag, value, cls = "") {
  const node = document.createElement(tag);
  node.textContent = value;
  node.className = cls;
  parent.append(node);
  return node;
}
function notice(message = "") {
  $("notice").hidden = !message;
  $("notice").textContent = message;
}
function reset() {
  cursor = null;
  $("more").hidden = true;
  for (const key of ["summary", "events", "inspector"]) $(key).replaceChildren();
}
function lock() {
  request?.abort();
  request = null;
  busy = false;
  token = id = $("key").value = $("search").value = "";
  lists = {sessions: [], goals: [], approvals: []};
  reset();
  drawList();
  $("lock").hidden = $("view").hidden = true;
  $("login").hidden = false;
  $("sync").textContent = "Locked";
  $("key").focus();
}
async function get(path, signal) {
  const response = await fetch("/v1/" + path, {
    headers: token ? {Authorization: "Bearer " + token} : {},
    signal, cache: "no-store", redirect: "error"
  });
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}
function drawList() {
  $("list-label").textContent = tab === "approvals" ? "Pending approvals" : "Recent " + tab;
  for (const button of tabs) {
    button.setAttribute("aria-current", String(button.dataset.tab === tab));
    button.querySelector("span").textContent = lists[button.dataset.tab].length;
  }
  $("section").textContent = tab[0].toUpperCase() + tab.slice(1);
  const query = $("search").value.toLowerCase();
  $("items").replaceChildren();
  for (const row of lists[tab]) {
    if (!(title(row) + row.id).toLowerCase().includes(query)) continue;
    const item = add($("items"), "button", "");
    add(item, "span", title(row));
    item.title = title(row);
    item.setAttribute("aria-current", String(id === row.id));
    add(item, "small", label(row.status || row.stop_reason || row.source || row.id));
    item.onclick = () => select(tab, row.id);
  }
  if (!$("items").children.length && query) add($("items"), "small", "No matches");
}
function select(next, key = "") {
  tab = next;
  id = key;
  $("search").value = "";
  reset();
  drawList();
  refresh();
}
function show(row, state, metadata) {
  reset();
  const mood = ["done", "final"].includes(state) ? "good" :
    ["failed", "error", "interrupted"].includes(state) ? "bad" :
    ["pending", "paused", "awaiting_approval"].includes(state) ? "warn" : "";
  const meta = add($("summary"), "div", "", "meta");
  add(meta, "span", label(state || "In progress or incomplete"), "status " + mood);
  add(meta, "small", row.id);
  add($("summary"), "h1", title(row));
  add($("summary"), "h3", tab === "approvals" ? "Request" : "Activity");
  add($("inspector"), "h2", "Run details");
  const list = add($("inspector"), "dl", "");
  for (const [key, value] of Object.entries(metadata)) {
    if (value === null || value === undefined || value === "") continue;
    add(list, "dt", key);
    add(list, "dd", value);
  }
}
function link(name, kind, key) {
  const button = add($("inspector"), "button", name);
  button.onclick = () => select(kind, key);
  return button;
}
function events(page) {
  for (const e of page.events) {
    const block = add($("events"), "div", "", "entry");
    block.dataset.kind = e.kind || e.role || e.type;
    add(block, "time", date(e.at || e.ts));
    add(block, "b", label(e.kind || e.role || e.type) + (e.name ? " · " + e.name : ""));
    if (e.type === "message" && e.role !== "system") add(block, "p", e.content);
    else if (e.result || e.details) {
      const details = add(block, "details", "");
      add(details, "summary", e.is_error ? "View error" : "View details");
      add(details, "pre", e.result || JSON.stringify(e.details, null, 2));
    } else {
      const description = e.reason || e.model || e.stop_reason || e.task || e.total || e.total_tokens;
      if (description) add(block, "p", e.type === "usage" ? Number(description).toLocaleString() + " tokens" :
        e.stop_reason ? label(e.stop_reason) : description);
    }
  }
  cursor = page.next_before;
  $("more").hidden = !cursor;
}
async function refresh(older = false) {
  request?.abort();
  const controller = request = new AbortController();
  const signal = controller.signal;
  const timer = setTimeout(() => controller.abort(), 15000);
  busy = true;
  $("sync").textContent = "Loading…";
  notice();
  try {
    if (!older) {
      const [sessions, goals, approvals] = await Promise.all([
        get("sessions?monitor=true", signal), get("goals?monitor=true", signal), get("approvals?monitor=true", signal)
      ]);
      signal.throwIfAborted();
      lists = {sessions: sessions.data, goals: goals.goals, approvals: approvals.approvals};
      $("login").hidden = true;
      $("view").hidden = false;
      $("lock").hidden = !token;
      if (!id || (tab === "approvals" && !lists.approvals.some(r => r.id === id))) {
        id = lists[tab][0]?.id || "";
      }
      drawList();
    }
    const row = lists[tab].find(r => r.id === id);
    if (!id) {
      reset();
      add($("summary"), "h1", "No " + tab + " yet");
      add($("summary"), "p", "This read-only view updates when new activity arrives.");
    } else if (tab === "approvals") {
      show(row, "awaiting_approval", {Source: row.source || "daemon", Requested: date(row.created_at)});
      add($("events"), "p", row.reason || "Operator approval required.");
      add($("events"), "p", "Read-only view. Review the full request in the approval client.");
      if (row.goal_id) link("Related goal", "goals", row.goal_id);
    } else {
      const path = tab + "/" + encodeURIComponent(id) + (tab === "goals" ? "/history" : "");
      const page = await get(path + "?limit=50&monitor=true" + (older ? "&before=" + cursor : ""), signal);
      signal.throwIfAborted();
      if (!older && page.session) {
        const s = page.session;
        show(s, s.stop_reason, {Tokens: s.tokens.toLocaleString(), Iterations: s.iterations, "Tool calls": s.tool_calls, Errors: s.tool_errors});
        if (Object.keys(s.tools).length) add($("inspector"), "h3", "Tools");
        for (const [name, data] of Object.entries(s.tools)) {
          const line = add($("inspector"), "div", "", "tool-count");
          add(line, "code", name);
          add(line, "span", "× " + data.calls);
        }
      } else if (!older) {
        const g = page.goal;
        show(row || g, g.status, {Specialist: g.specialist, Retries: g.attempts,
          "Pause waiting for": label(g.pause_waiting_for), Checkpoint: date(g.checkpoint_at),
          "Last tool": g.last_tool_result?.name});
        if (g.parent_id) link("Parent · " + g.parent_id, "goals", g.parent_id);
        if (g.session_id && !g.specialist) link("View session", "sessions", g.session_id);
        if (g.children?.length) add($("inspector"), "h3", "Child goals");
        for (const child of g.children || []) {
          const brief = lists.goals.find(item => item.id === child.id)?.goal;
          const button = link(brief || child.id, "goals", child.id);
          button.className = "child";
          button.dataset.state = child.status;
          add(button, "small", label(child.status) + (brief ? " · " + child.id : ""));
        }
      }
      if (page.session) page.events.reverse();
      events(page);
    }
    $("sync").textContent = "Updated " + new Date().toLocaleTimeString();
  } catch (error) {
    if (controller !== request) return;
    if (error.message === "401") {
      if (token) notice("Server key rejected.");
      lock();
    } else {
      if (error.message === "404") reset();
      $("sync").textContent = "Unavailable";
      notice(error.message === "404" ? "Record unavailable. Choose another item." :
        "Connection failed. Data may be stale. Refresh to retry.");
    }
  } finally {
    clearTimeout(timer);
    if (controller === request) busy = false;
  }
}
for (const button of document.querySelectorAll("[data-theme]")) {
  button.onclick = () => {
    document.documentElement.dataset.appearance = button.dataset.theme;
    for (const option of document.querySelectorAll("[data-theme]")) {
      option.setAttribute("aria-pressed", String(option === button));
    }
  };
}
$("panel").onclick = () => {
  const hidden = $("view").classList.toggle("compact");
  $("panel").setAttribute("aria-expanded", String(!hidden));
};
for (const button of tabs) button.onclick = () => select(button.dataset.tab);
$("search").oninput = drawList;
$("refresh").onclick = () => refresh();
$("more").onclick = () => refresh(true);
$("lock").onclick = lock;
$("login").onsubmit = event => {
  event.preventDefault();
  token = $("key").value;
  $("key").value = "";
  refresh();
};
setInterval(() => {
  if (!busy && $("login").hidden && !document.hidden && !document.querySelector("details[open]") &&
      $("events").childElementCount <= 50 && document.querySelector("main").scrollTop === 0 && !window.scrollY) refresh();
}, 15000);
refresh();
