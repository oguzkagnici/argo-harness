"use strict";
const $ = id => document.getElementById(id);
const tabs = [...document.querySelectorAll("[data-tab]")];
let token = "", tab = "sessions", id = "", cursor = null, request, busy = false;
let watch, run, reviewing = false, composing = false;
const input = $("composer").querySelector("textarea");
let lists = {sessions: [], goals: [], approvals: []};
const title = row => row.question || row.goal || row.tool || row.id;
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
  watch?.abort();
  reviewing = false;
  cursor = null;
  delete $("events").dataset.older;
  $("more").hidden = true;
  $("events").closest("article").classList.toggle("conversation", tab === "sessions");
  if (tab === "sessions") $("events").before($("more"));
  else $("events").after($("more"));
  for (const key of ["summary", "events", "inspector"]) $(key).replaceChildren();
}
function lock() {
  closeSchedules();
  $("schedules-open").hidden = true;
  closeRecall();
  $("jump").hidden = true;
  closePalette();
  $("interactive").checked = false;
  preferences.close();
  $("attention").close();
  $("inbox").hidden = true;
  countEnabled = false;
  clearInbox();
  inboxCount(0);
  $("quota").textContent = "";
  $("fallback").replaceChildren();
  resetConnections();
  creating?.abort();
  project = "";
  $("projects").hidden = $("settings").hidden = true;
  for (const key of ["project", "model", "protocol", "connectors"]) $(key).replaceChildren();
  request?.abort();
  request = null;
  busy = false;
  run?.abort();
  run = null;
  $("new").disabled = false;
  composing = false;
  input.value = $("live").querySelector("p").textContent = "";
  $("live").querySelector("strong").textContent = "Running…";
  $("return-run").hidden = $("live").hidden = $("new").hidden = $("composer").hidden = true;
  token = id = $("key").value = $("search").value = "";
  lists = {sessions: [], goals: [], approvals: []};
  reset();
  drawList();
  $("lock").hidden = $("view").hidden = true;
  $("login").hidden = false;
  $("sync").textContent = "Locked";
  $("key").focus();
}
async function api(path, signal, body) {
  const response = await fetch("/v1/" + path, {
    method: body ? "POST" : "GET", body: body && JSON.stringify(body),
    headers: {...(token ? {Authorization: "Bearer " + token} : {}), ...(body ? {"Content-Type": "application/json"} : {})},
    signal, cache: "no-store", redirect: "error"
  });
  if (!response.ok) throw new Error(String(response.status));
  return response;
}
async function get(path, signal) {
  return (await api(path, signal)).json();
}
const progressRows = $("progress-rows");
try { progressRows.checked = localStorage.getItem("argo.progressRows") === "on"; } catch {}
progressRows.onchange = () => {
  try {
    if (progressRows.checked) localStorage.setItem("argo.progressRows", "on");
    else localStorage.removeItem("argo.progressRows");
  } catch {}
  drawList();
};

function latestActivity(progress) {
  const actions = {
    read_file:"File read", write_file:"File write", edit_file:"File edit",
    grep_files:"Text search", glob_files:"File search", bash:"Command",
    run_code:"Code run", web_search:"Web search", fetch_url:"Page fetch", tool:"Tool call"
  };
  const action = actions[progress.action];
  const outcome = {final:"Done", error:"Failed", interrupted:"Interrupted",
    max_iterations:"Step limit", no_progress:"Stalled"}[progress.stop] || label(progress.stop);
  const last = action && (progress.error ? action + " failed" : action);
  return [outcome || "Last seen", last].filter(Boolean).join(" · ");
}

function drawList() {
  const preview = tab === "sessions" && progressRows.checked;
  $("items").classList.toggle("progress-rows", preview);
  $("list-label").textContent = tab === "approvals" ? "Pending requests" : "Recent " + tab;
  for (const button of tabs) {
    button.hidden = !!project && button.dataset.tab === "goals";
    button.setAttribute("aria-current", String(button.dataset.tab === tab));
    button.querySelector("span").textContent = lists[button.dataset.tab].length;
  }
  $("section").textContent = tab === "approvals" ? "Requests" : tab[0].toUpperCase() + tab.slice(1);
  const current = tab === "sessions" && !composing && lists.sessions.find(row => row.id === id);
  if (current) {
    $("section").replaceChildren();
    add($("section"), "span", "Sessions");
    $("section").append(title(current));
  }
  const query = $("search").value.toLowerCase();
  const focus = document.activeElement.closest("#items button")?.dataset.sessionFocus;
  let restoreFocus;
  $("items").replaceChildren();
  for (const row of lists[tab]) {
    if (!(title(row) + row.id).toLowerCase().includes(query)) continue;
    const item = add($("items"), "button", "");
    if (tab === "sessions") {
      item.dataset.sessionFocus = JSON.stringify([project, row.id]);
      if (focus === item.dataset.sessionFocus) restoreFocus = item;
    }
    add(item, "span", title(row));
    item.title = title(row);
    item.setAttribute("aria-current", String(id === row.id));
    const decision = tab === "sessions" && lists.approvals.find(a => a.session_id === row.id);
    if (decision) {
      item.classList.add("needs-input");
      const prompt = decision.question ? "Needs answer" : "Needs input · " + decision.tool;
      add(item, "small", preview ? (decision.question ? "Answer · " + decision.question : "Review · " + label(decision.tool)) : prompt);
      add(item, "span", decision.question || "Review " + decision.tool + (decision.reason ? " · " + decision.reason.slice(0, 140) : ""), "peek");
      item.title = decision.question || "Open approval request";
      item.onclick = () => select("approvals", decision.id);
      continue;
    }
    const running = tab === "sessions" && run?.project === project && run.session === row.id;
    const status = running ? "Running" : row.review ? row.review.state + " · " + date(row.review.checked_at) :
      label(row.displayStatus || row.status || row.stop_reason || row.source || row.id);
    item.dataset.state = running ? "running" : row.status || row.stop_reason || "";
    // A running local turn may still have the previous turn's server snapshot.
    if (preview && row.progress && !running) {
      item.dataset.state = row.progress.stop;
      const activity = latestActivity(row.progress);
      item.title = [title(row), activity, row.review && status].filter(Boolean).join("\n");
      add(item, "small", row.review ? row.review.state + " · " + activity : activity);
    } else add(item, "small", status);
    if (row.latest_task && row.latest_task !== row.goal) add(item, "span", row.latest_task, "peek");
    item.onclick = () => select(tab, row.id);
  }
  restoreFocus?.focus({preventScroll:true});
  if (!$("items").children.length && query) add($("items"), "small", "No matches");
}
function select(next, key = "") {
  composing = false;
  input.value = "";
  $("composer").hidden = true;
  tab = next;
  id = key;
  $("search").value = "";
  reset();
  drawList();
  refresh();
}
function show(row, state, metadata, update = false) {
  if (!update) reset();
  $("summary").replaceChildren();
  $("inspector").replaceChildren();
  const mood = ["done", "final"].includes(state) ? "good" :
    ["failed", "error", "interrupted"].includes(state) ? "bad" :
    ["pending", "blocked", "paused", "awaiting_approval", "awaiting_answer", "waiting_for_answer"].includes(state) ? "warn" : "";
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
function events(page, prepend = false) {
  const fragment = document.createDocumentFragment();
  let group, caption, count;
  for (const e of page.events) {
    const tool = e.type === "tool" || e.role === "tool";
    const internal = e.type === "usage" || (e.role === "assistant" && !e.content);
    if (page.session && !e.is_error && (tool || (internal && group))) {
      if (!group) {
        group = add(fragment, "details", "", "activity");
        caption = add(group, "summary", "");
        count = 0;
      }
      if (tool) {
        count++;
        caption.textContent = count === 1 ? "Tool activity · " + (e.name || "1 result") : "Tool activity · " + count + " results";
      }
    } else group = null;
    const block = add(group || fragment, "div", "", "entry");
    if (e.is_error) block.classList.add("tool-error");
    block.dataset.kind = e.kind || e.role || e.type;
    const at = e.at || e.ts;
    const stamp = add(block, "time", date(at));
    if (page.session && at) {
      stamp.title = date(at);
      stamp.textContent = new Date(at * 1000).toLocaleTimeString([], {hour:"numeric", minute:"2-digit"});
    }
    add(block, "b", label(e.kind || e.role || e.type) + (e.name ? " · " + e.name : ""));
    if (e.type === "message" && e.role !== "system" && e.content) add(block, "p", e.content);
    else if (e.result || e.details) {
      const details = add(block, "details", "");
      add(details, "summary", e.is_error ? "View error" : "View details");
      add(details, "pre", e.result || JSON.stringify(e.details, null, 2));
    } else {
      const description = e.type === "usage" ? e.total ?? e.total_tokens :
        e.reason || e.model || e.stop_reason || e.task;
      if (description != null) add(block, "p", e.type === "usage" ? Number(description).toLocaleString() + " tokens" :
        e.stop_reason ? label(e.stop_reason) : description);
    }
  }
  if (prepend) {
    $("events").prepend(fragment);
    if (!page.session) return;
    $("events").dataset.older = "true";
  } else $("events").append(fragment);
  cursor = page.next_before;
  $("more").hidden = !cursor;
}
function elapsed(node) {
  if (!node.started_at) return "";
  const end = node.finished_at || (node.status === "running" ? Date.now() / 1000 : node.updated_at);
  if (!end || end < node.started_at) return "";
  const seconds = Math.floor(end - node.started_at);
  if (seconds < 60) return seconds + "s";
  if (seconds < 3600) return Math.floor(seconds / 60) + "m " + seconds % 60 + "s";
  return Math.floor(seconds / 3600) + "h " + Math.floor(seconds / 60) % 60 + "m";
}

// Walk unfinished dependencies breadth first. One shortest path per cause.
function renderBlockers(graph, nodes, current) {
  const byId = new Map(nodes.map(node => [node.id, node]));
  const target = byId.get(current);
  if (target?.status !== "pending") return;
  const next = new Map([[current, null]]);
  const queue = [target], causes = [];
  for (const node of queue) {
    const needs = node.needs.map(id => byId.get(id));
    const pending = needs.filter(parent => parent && parent.status !== "done");
    if (node.status !== "pending" || !pending.length) {
      if (node !== target && (node.status !== "pending" || needs.every(Boolean))) causes.push(node);
      continue;
    }
    for (const parent of pending) {
      if (next.has(parent.id)) continue;
      next.set(parent.id, node);
      queue.push(parent);
    }
  }
  if (!causes.some(node => next.get(node.id) !== target)) return;
  const section = add(graph, "section", "", "causes");
  section.setAttribute("aria-label", "Upstream blockers");
  add(section, "strong", "Upstream blockers");
  for (const cause of causes) {
    const route = [];
    for (let node = next.get(cause.id); node; node = next.get(node.id)) {
      route.push(node.title || node.id);
    }
    const button = add(section, "button", "", "cause");
    button.dataset.cause = cause.id;
    const title = cause.title || cause.id;
    button.setAttribute("aria-label", "Open " + title + " · " + label(cause.status) + " · " + route.join(" → "));
    add(button, "span", title);
    const failed = ["failed","cancelled","interrupted"].includes(cause.status);
    add(button, "span", label(cause.status), "status " + (failed ? "bad" : cause.status === "running" ? "" : "warn"));
    add(button, "small", "→ " + route.join(" → "));
    button.onclick = () => select("goals", cause.id);
    function trace(active) {
      for (const card of graph.querySelectorAll(".worker")) card.classList.remove("on-path");
      if (!active) return;
      const ids = new Set();
      for (let node = cause; node; node = next.get(node.id)) ids.add(node.id);
      for (const card of graph.querySelectorAll(".worker")) {
        if (ids.has(card.dataset.goal)) card.classList.add("on-path");
      }
    }
    for (const event of ["focus","pointerenter"]) button.addEventListener(event, () => trace(true));
    for (const event of ["blur","pointerleave"]) button.addEventListener(event, () => trace(false));
  }
}

// Only declared prerequisites or parent-child assignments belong on this map.
function workerMap(graph, nodes, team, current) {
  if (nodes.length < 2) return;
  const byId = new Map(nodes.map((node, i) => [node.id, {
    node, number:i+1, parents:team ? (i ? [nodes[0].id] : []) : node.needs
  }]));
  if (byId.size !== nodes.length) return;
  const panel = add(graph, "details", "", "worker-map");
  const toggle = add(panel, "summary", team ? "Delegation map" : "Dependency map");
  toggle.title = "Open a task from the map";
  function build() {
    if (panel.childElementCount > 1) return;
    const lanes = [], pending = new Set(byId.values());
    while (pending.size) {
      const ready = [...pending].filter(r => r.parents.every(k => byId.get(k)?.column != null));
      if (!ready.length) {
        add(panel, "small", "Map unavailable · incomplete or circular dependencies");
        return;
      }
      for (const r of ready) {
        r.column = lanes.length;
        pending.delete(r);
      }
      lanes.push(ready);
    }
    const height = 72, pitch = height + 12;
    const longLinks = [...byId.values()].some(r => r.parents.some(k => r.column - byId.get(k).column > 1));
    const top = longLinks ? 30 : 10;
    const rows = Math.max(...lanes.map(lane => lane.length));
    const viewport = add(panel, "div", "", "map-scroll");
    const scene = add(viewport, "div", "", "map-scene");
    scene.style.height = rows*pitch + top - 2 + "px";
    const ns = "http://www.w3.org/2000/svg";
    const links = document.createElementNS(ns, "svg");
    links.setAttribute("aria-hidden", "true");
    scene.append(links);
    const edges = [];
    for (const lane of lanes) {
      for (const [i, r] of lane.entries()) {
        const {node, parents} = r;
        r.y = top + (i + (rows-lane.length)/2)*pitch;
        const blocked = !team && node.status === "pending" && parents.some(k => byId.get(k).node.status !== "done");
        const state = blocked ? "Blocked" : label(node.status);
        const button = add(scene, "button", "", "map-node");
        button.dataset.node = node.id;
        button.dataset.state = blocked ? "blocked" : node.status;
        r.button = button;
        button.style.top = r.y + "px";
        button.style.width = "max-content";
        button.style.height = height + "px";
        button.setAttribute("aria-current", String(node.id === current));
        const title = node.title || node.id;
        const role = team ? (parents.length ? "Child" : "Parent") : "#" + r.number;
        add(button, "small", role + " · " + state, "map-phase");
        add(button, "span", title);
        const costs = (node.usage || []).map(item => item.estimated_usd);
        const priced = costs.filter(n => Number.isFinite(n) && n >= 0);
        const total = priced.reduce((a,b) => a+b, 0);
        const amount = total > 0 && total < 0.00001 ? "< $0.00001" : "$" + total.toFixed(5);
        const cost = !costs.length ? "No usage data" : !priced.length ? "Price unknown" :
          (priced.length === costs.length ? "Est. " : "Partial ") + amount;
        add(button, "small", cost);
        const relation = parents.length ? (team ? "Delegated by " : "After ") +
          parents.map(k => byId.get(k).node.title || k).join(", ") : "";
        button.title = [title, state, relation, cost].filter(Boolean).join("\n");
        button.setAttribute("aria-label", button.title);
        button.onclick = () => select("goals", node.id);
      }
    }
    // Measure all intrinsic widths in one layout pass. Long titles remain available on focus.
    const cards = [...byId.values()];
    const width = Math.min(240, Math.max(164, ...cards.map(r => r.button.offsetWidth + 2)));
    const step = width + 34;
    scene.style.width = (lanes.length-1)*step + width + 20 + "px";
    for (const r of cards) {
      r.x = 10 + r.column*step;
      r.button.style.width = width + "px";
      r.button.style.left = r.x + "px";
    }
    for (const r of cards) {
      for (const key of r.parents) {
        const from = byId.get(key);
        const edge = document.createElementNS(ns, "path");
        const x = from.x + width, y = from.y + height/2, end = r.y + height/2;
        // Route skipped stages above their cards instead of drawing through a task.
        const route = r.column - from.column > 1 ?
          `C${x+17} ${y} ${x+17} ${y} ${x+17} ${y-14} V24 Q${x+17} 10 ${x+31} 10 H${r.x-31} Q${r.x-17} 10 ${r.x-17} 24 V${end-14} Q${r.x-17} ${end} ${r.x} ${end}` :
          `C${x+25} ${y} ${r.x-25} ${end} ${r.x} ${end}`;
        edge.setAttribute("d", `M${x} ${y} ${route}`);
        edge.dataset.from = key;
        edge.dataset.to = r.node.id;
        links.append(edge);
        edges.push(edge);
      }
    }
    function highlight() {
      const selected = scene.querySelector("button:focus-visible") || scene.querySelector("button:hover");
      for (const edge of edges) edge.classList.toggle("lit", !!selected &&
        [edge.dataset.from, edge.dataset.to].includes(selected.dataset.node));
    }
    for (const event of ["pointerover","pointerleave","focusin","focusout"]) scene.addEventListener(event, highlight);
    add(panel, "small", team ? "Parent → delegated work" : "Prerequisite → dependent task");
  }
  panel.ontoggle = () => { if (panel.open) build(); };
  return {panel, build, toggle};
}

function renderMission(mission, current) {
  const graph = add($("summary"), "section", "");
  graph.id = "mission";
  const team = mission.kind === "delegation";
  graph.setAttribute("aria-label", team ? "Delegated goals" : "Captain task graph");
  const nodes = mission.nodes;
  const complete = nodes.filter(n => n.status === "done").length;
  const heading = add(graph, "div", "", "mission-heading");
  add(heading, "strong", team ? "Delegated work" : "Captain · " + mission.name);
  add(heading, "small", complete + " of " + nodes.length + " complete");
  const progress = add(graph, "progress", "");
  progress.max = nodes.length;
  progress.value = complete;
  progress.setAttribute("aria-label", "Completed tasks");
  const map = workerMap(graph, nodes, team, current);
  if (!team) renderBlockers(graph, nodes, current);
  const index = new Map(), lanes = [];
  for (const [i, node] of nodes.entries()) {
    const parents = node.needs.map(key => index.get(key)).filter(Boolean);
    const depth = team ? Number(i > 0) : Math.max(0, ...parents.map(p => p.depth + 1));
    index.set(node.id, {id:node.id, title:node.title || node.id, number: i + 1, depth, status: node.status});
    if (!lanes[depth]) {
      if (depth) add(graph, "span", team ? "Child goals" : "Stage " + (depth + 1), "flow");
      lanes[depth] = add(graph, "div", "", "lane");
    }
    const blockers = parents.filter(p => p.status !== "done");
    const failures = blockers.filter(p => ["failed","interrupted","cancelled"].includes(p.status));
    const waiting = node.status === "pending" && blockers.length;
    const shell = add(lanes[depth], "div", "", "worker");
    shell.dataset.state = failures.length && waiting ? "failed" : node.status;
    shell.dataset.goal = node.id;
    if (waiting) shell.dataset.blocked = "true";
    function highlight(active) {
      for (const other of graph.querySelectorAll(".worker")) {
        other.classList.toggle("prerequisite", active && node.needs.includes(other.dataset.goal));
      }
    }
    for (const event of ["pointerenter", "focusin"]) shell.addEventListener(event, () => highlight(true));
    for (const event of ["pointerleave", "focusout"]) shell.addEventListener(event, () => highlight(false));
    const card = add(shell, "button", "", "task");
    card.onclick = () => select("goals", node.id);
    card.setAttribute("aria-current", String(current === node.id));
    const role = team && !i ? "Parent" : "#" + (i + 1);
    const state = waiting ? "Blocked" : label(node.status);
    add(card, "small", role + " · " + state, "phase");
    add(card, "span", node.title || node.id, "task-name");
    if (parents.length) {
      const prefix = waiting ? "Blocked by " : "After ";
      add(card, "small", prefix + (waiting ? blockers : parents).map(p =>
        "#" + p.number + (failures.includes(p) ? " (" + label(p.status) + ")" : "")).join(", "));
    }
    for (const item of node.usage || []) {
      const cost = item.estimated_usd;
      const amount = !Number.isFinite(cost) || cost < 0 ? "Price unknown" :
        cost > 0 && cost < 0.00001 ? "Est. < $0.00001" : "Est. $" + cost.toFixed(5);
      const usage = add(card, "small", item.model + " · " + item.tokens.toLocaleString() + " tokens", "usage");
      add(usage, "span", amount, "estimate");
    }
    const duration = elapsed(node);
    if (duration) {
      const time = add(card, "small", duration, "elapsed");
      time.title = "Elapsed since latest worker claim";
      if (node.status === "running") time.dataset.start = node.started_at;
    }
    const jump = (text, tab, id) => {
      const actions = shell.querySelector(".jumps") || add(shell, "div", "", "jumps");
      const button = add(actions, "button", text, "jump");
      button.setAttribute("aria-label", text + " · " + (node.title || node.id));
      button.onclick = () => select(tab, id);
    };
    if (waiting) {
      for (const parent of blockers) {
        const button = add(shell, "button", parent.title, "blocker");
        button.setAttribute("aria-label", "Open blocker · " + parent.title);
        button.onclick = () => select("goals", parent.id);
      }
    }
    if (node.session_id) jump("Session", "sessions", node.session_id);
    if (node.status === "awaiting_approval" && node.approval_id)
      jump("Review", "approvals", node.approval_id);
  }
  if (graph.querySelector("[data-blocked]")) {
    const next = add(heading, "button", "Next blocked", "next-blocked");
    next.title = "Focus next blocked task (Alt + Shift + B)";
    next.setAttribute("aria-keyshortcuts", "Alt+Shift+B");
    next.onclick = () => focusBlocked(next.dataset.lastGoal);
  }
  renderTiming(graph, nodes);
  $("summary").querySelector("h3").before(graph);
  return map;
}
setInterval(() => {
  if ($("timeline")?.open) updateTiming($("timeline"));
  for (const clock of document.querySelectorAll("#mission [data-start]")) {
    clock.textContent = elapsed({status:"running", started_at:Number(clock.dataset.start)});
  }
}, 1000);

function waitReason(g) {
  if (g.status === "awaiting_answer") return "Waiting for your answer in Requests";
  if (g.status === "awaiting_approval") return "Waiting for approval";
  if (g.status === "paused") return "Paused by operator";
  if (g.status === "waiting_children") {
    const active = (g.children || []).filter(c => !["done", "failed", "cancelled"].includes(c.status));
    if (active.length) return "Waiting for child goals · " + active.map(c => c.id).join(", ");
  }
  if (g.status === "pending" && g.mission) {
    const nodes = g.mission.nodes;
    const needs = nodes.find(n => n.id === g.id)?.needs || [];
    const blockers = nodes.flatMap((n, i) => needs.includes(n.id) && n.status !== "done" ? ["#" + (i + 1)] : []);
    if (blockers.length) return "Waiting for " + (blockers.length === 1 ? "task " : "tasks ") + blockers.join(", ");
  }
  return "";
}

function renderGoal(page, row) {
  const g = page.goal;
  const reason = waitReason(g);
  const state = g.status === "pending" && reason ? "blocked" : g.status;
  const focus = document.activeElement;
  const timeline = $("timeline");
  const oldMap = document.querySelector("#mission .worker-map");
  const viewport = oldMap?.querySelector(".map-scroll");
  const offset = viewport && [viewport.scrollLeft, viewport.scrollTop];
  const activeGoal = focus.closest("#mission [data-goal]")?.dataset.goal;
  show(row || g, state, {Specialist: g.specialist, Retries: g.attempts,
    "Pause waiting for": label(g.pause_waiting_for), Checkpoint: date(g.checkpoint_at),
    "Last tool": g.last_tool_result?.name}, true);
  if (reason) add($("summary"), "p", reason, "wait-reason");
  const question = lists.approvals.find(item => item.question && item.goal_id === g.id);
  if (question && g.status === "awaiting_answer") action($("summary"), "Answer question", () => select("approvals", question.id));
  const mission = g.mission || g.team;
  if (mission) {
    // A dependency can change without a new event on the selected goal.
    const states = new Map(mission.nodes.map(n => [n.id, n.status]));
    for (const node of mission.nodes) {
      const item = lists.goals.find(r => r.id === node.id);
      if (!item) continue;
      item.status = node.status;
      item.displayStatus = node.status === "pending" && node.needs.some(key => states.get(key) !== "done")
        ? "blocked" : node.status;
    }
    drawList();
    const map = renderMission(mission, g.id);
    if (map && oldMap?.open) {
      map.panel.open = true;
      map.build();
      const scroll = map.panel.querySelector(".map-scroll");
      if (scroll && offset) scroll.scrollTo(...offset);
    }
    if (map && oldMap?.contains(focus)) {
      const same = [...map.panel.querySelectorAll(".map-node")].find(b => b.dataset.node === focus.dataset.node);
      (same || map.toggle).focus({preventScroll:true});
    }
    if (focus.dataset.cause) {
      const same = [...document.querySelectorAll("#mission .cause")].find(b => b.dataset.cause === focus.dataset.cause);
      (same || document.querySelector('#mission .task[aria-current="true"]'))?.focus({preventScroll:true});
    }
    if (timeline?.open && $("timeline")) $("timeline").open = true;
    if (timeline?.contains(focus)) $("timeline")?.querySelector("summary").focus({preventScroll:true});
    const attention = mission.nodes.filter(n => ["failed", "interrupted", "awaiting_approval"].includes(n.status));
    if (attention.length) add($("inspector"), "h3", "Needs attention");
    for (const worker of attention) {
      const button = link(worker.title, "goals", worker.id);
      add(button, "small", label(worker.status), "worker-alert");
    }
    if (activeGoal) {
      const card = [...document.querySelectorAll("#mission .worker")].find(n => n.dataset.goal === activeGoal);
      const buttons = card?.querySelectorAll("button") || [];
      const same = [...buttons].find(b => b.getAttribute("aria-label") === focus.getAttribute("aria-label"));
      (same || buttons[0])?.focus({preventScroll:true});
    }
  }
  if (g.status === "interrupted") {
    add($("summary"), "p", "A tool may have already run. Check its effect before retrying.", "warn");
  }
  if (g.parent_id) link("Parent · " + g.parent_id, "goals", g.parent_id);
  const selected = mission?.nodes.find(n => n.id === g.id);
  const session = mission ? selected?.session_id : g.session_id;
  if (session && !g.specialist) link("View session", "sessions", session);
  if (g.children?.length) add($("inspector"), "h3", "Child goals");
  const priority = child => child.status === "awaiting_approval" ? 0 : child.status === "done" ? 2 : 1;
  for (const child of [...(g.children || [])].sort((a,b) => priority(a) - priority(b))) {
    const brief = lists.goals.find(item => item.id === child.id)?.goal;
    const button = link(brief || child.id, "goals", child.id);
    button.className = "child";
    button.dataset.state = child.status;
    add(button, "small", label(child.status) + (brief ? " · " + child.id : ""));
  }
  if (g.status === "paused" || (["waiting_children","awaiting_answer"].includes(g.status) && g.pause_requested)) control("resume");
  else if (["running","pending","waiting_children","awaiting_answer"].includes(g.status) && !g.pause_requested) control("pause");
  if (g.status === "awaiting_approval") {
    const decision = mission ? selected?.approval_id : lists.approvals.find(r => r.goal_id === g.id)?.id;
    if (decision) link("Review approvals", "approvals", decision);
    else add($("inspector"), "p", "No matching approval loaded. Refresh to check again.");
  }
  function control(verb) {
    action($("inspector"), label(verb), () => submit("goals/" + encodeURIComponent(g.id) + "/" + verb, {}));
  }
}

const requests = data => [...(data.questions || []), ...data.approvals];

function renderQuestion(row) {
  show(row, "waiting_for_answer", {Session: row.session_id, Requested: date(row.created_at),
    Expires: date(row.expires_at)});
  const panel = $("events");
  add(panel, "p", "Reply to this session. Your answer does not approve any tool.");
  if (row.goal_id) action(panel, "View goal", () => select("goals", row.goal_id));
  const answer = add(panel, "textarea", "");
  answer.id = "answer";
  answer.rows = 3;
  answer.maxLength = 2000;
  answer.placeholder = "Your answer…";
  answer.setAttribute("aria-label", "Your answer");
  const send = action(panel, "Send answer", () => {
    if (send.disabled || !answer.value.trim() || id !== row.id) return;
    send.disabled = true;
    answer.readOnly = true;
    submit(scoped("questions/" + encodeURIComponent(row.id)), {
      answer: answer.value.trim(), session_id: row.session_id
    });
  });
  if (row.source === "daemon") action(panel, "Cancel goal", () => {
    if (send.disabled || id !== row.id || !confirm("Cancel this goal permanently?")) return;
    send.disabled = true;
    answer.readOnly = true;
    submit(scoped("questions/" + encodeURIComponent(row.id) + "/cancel"), {session_id: row.session_id});
  });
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
      watch?.abort();
      const [sessions, goals, approvals, catalog] = await Promise.all([
        get(scoped("sessions?monitor=true"), signal),
        project ? {goals: []} : get("goals?monitor=true", signal),
        get(scoped("approvals?monitor=true&include_questions=true"), signal), get(scoped("projects"), signal)
      ]);
      signal.throwIfAborted();
      loadProjects(catalog);
      lists = {sessions: sessions.data, goals: goals.goals, approvals: requests(approvals)};
      $("login").hidden = true;
      $("jump").hidden = false;
      $("view").hidden = $("new").hidden = false;
      $("composer").hidden = tab !== "sessions" || !!run;
      $("lock").hidden = !token;
      if (!id) {
        id = lists[tab][0]?.id || "";
      }
      drawList();
    }
    const row = lists[tab].find(r => r.id === id);
    if (!id) {
      reset();
      add($("summary"), "h1", "No " + (tab === "approvals" ? "requests" : tab) + " yet");
      if (tab === "sessions") input.placeholder = "Ask Argo…";
      add($("summary"), "p", tab === "sessions" ? "Send a message to start a chat." : "New activity will appear here.");
    } else if (tab === "approvals" && !row) {
      // Keep the stale selection across polling. Never substitute another decision.
      reset();
      add($("summary"), "h1", "Request no longer pending");
      add($("summary"), "p", "Choose another request to review it.");
    } else if (tab === "approvals" && row.question) {
      renderQuestion(row);
    } else if (tab === "approvals") {
      show(row, "awaiting_approval", {Source: row.source || "daemon", Requested: date(row.created_at)});
      add($("events"), "p", row.reason || "Operator approval required.");
      action($("events"), "Review request", () => review(row));
      if (row.goal_id) link("Related goal", "goals", row.goal_id);
    } else {
      const path = tab + "/" + encodeURIComponent(id) + (tab === "goals" ? "/history" : "");
      const url = path + "?limit=50&monitor=true" + (older ? "&before=" + cursor : "");
      const page = await get(tab === "sessions" ? scoped(url) : url, signal);
      signal.throwIfAborted();
      if (!older && page.session) {
        const s = page.session;
        input.placeholder = "Follow up in this session…";
        show(s, s.stop_reason, {Tokens: s.tokens.toLocaleString(), Iterations: s.iterations, "Tool calls": s.tool_calls, Errors: s.tool_errors});
        if (management) reviewLink(s);
        if (Object.keys(s.usage_by_model).length) add($("inspector"), "h3", "Model usage");
        for (const [model, usage] of Object.entries(s.usage_by_model)) {
          add($("inspector"), "div", model);
          const price = usage.estimated_usd === null ? "Price unknown" : "Est. $" + usage.estimated_usd.toFixed(5);
          add($("inspector"), "small", usage.tokens.toLocaleString() + " tokens · " + price);
        }
        if (Object.keys(s.tools).length) add($("inspector"), "h3", "Tools");
        for (const [name, data] of Object.entries(s.tools)) {
          const line = add($("inspector"), "div", "", "tool-count");
          add(line, "code", name);
          add(line, "span", "× " + data.calls);
        }
      } else if (!older) {
        reset();
        renderGoal(page, row);
        follow(page.events[0]?.seq || 0);
      }
      events(page, older && !!page.session);
      if (!older && page.session && !run) {
        $("events").style.scrollMarginBottom = ($("composer").offsetHeight + 24) + "px";
        $("events").scrollIntoView({block:"end", behavior:"instant"});
      }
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
let project = "", creating;
const scoped = path => path + (path.includes("?") ? "&" : "?") + "project_id=" + project;

// Cache choices per tab. Only an explicit save persists a named project preference.
const choices = new Map();
function reviewLink(session) {
  const container = add($("inspector"), "details", "");
  const saved = session.review;
  add(container, "summary", saved ? saved.forge + " · " + saved.state : "Link PR or MR");
  if (saved) add(container, "p", saved.head.slice(0, 10) + " · Last checked " + date(saved.checked_at));
  const link = add(container, "input", "");
  link.setAttribute("aria-label", "Public review URL");
  link.placeholder = "Public GitHub or GitLab URL";
  link.value = saved?.url || "";
  const current = request;
  async function check(url) {
    try {
      await api(scoped("review-status"), current.signal, {session: session.id, url});
      if (request === current) refresh();
    } catch (error) {
      if (current !== request) return;
      if (error.message === "401") return lock();
      notice("Review unavailable. Any previous status is stale.");
    }
  }
  action(container, "Check status", () => link.value.trim() && check(link.value.trim()));
  if (saved) action(container, "Unlink", () => check(""));
}
let inboxRequest, countEnabled = false;
function inboxCount(count) {
  $("inbox-count").hidden = !count;
  $("inbox-count").textContent = count ? String(count) : "";
}
function clearInbox() {
  inboxRequest?.abort();
  inboxRequest = null;
  $("decisions").replaceChildren();
  $("inbox-message").textContent = "";
}
function openInboxItem(next, tab, key) {
  if (input.value || $("answer")?.value) {
    $("inbox-message").textContent = "Finish your draft before switching.";
    return;
  }
  $("attention").close();
  switchProject(next, tab, key);
}
function displayInbox(items, failures) {
  const panel = $("decisions");
  panel.replaceChildren();
  if (items.length) add(panel, "h3", "Requests");
  for (const row of items) {
    const button = add(panel, "button", row.name + " · " + (row.question || row.tool) + " · " + row.id);
    button.onclick = () => openInboxItem(row.project, "approvals", row.id);
  }
  if (failures.length) add(panel, "h3", "Automation runs");
  for (const run of failures) {
    const row = add(panel, "div", "", "run-alert");
    const jump = add(row, "button", run.name);
    add(jump, "small", label(run.status) + " · " + date(run.updated_at));
    jump.onclick = () => openInboxItem("", "goals", run.id);
    const dismiss = add(row, "button", "Dismiss");
    dismiss.setAttribute("aria-label", "Dismiss " + run.name);
    dismiss.onclick = () => refreshInbox(false, run);
  }
  $("inbox-message").textContent = items.length || failures.length ? "" : "All caught up";
}
function jumpBlocked() {
  return $("inbox").hidden || document.hidden || input.value || $("answer")?.value ||
    document.querySelector("dialog[open]") || document.activeElement?.isContentEditable ||
    document.activeElement?.closest("input,textarea,select");
}
document.addEventListener("keydown", event => {
  if (!event.altKey || !event.shiftKey || event.ctrlKey || event.metaKey || event.code !== "KeyJ" ||
      event.repeat || event.isComposing || jumpBlocked()) return;
  event.preventDefault();
  refreshInbox(false, null, true);
});
async function refreshInbox(countOnly = false, dismiss = null, jump = false) {
  const origin = request;
  if (countOnly && (!countEnabled || inboxRequest || document.hidden || $("attention").open)) return;
  inboxRequest?.abort();
  const current = inboxRequest = new AbortController();
  const timer = setTimeout(() => current.abort(), 10000);
  try {
    if (!countOnly && !jump) $("inbox-message").textContent = dismiss ? "Dismissing…" : "Loading…";
    if (dismiss) await api("inbox/" + encodeURIComponent(dismiss.id) + "/dismiss", current.signal,
      {updated_at:dismiss.updated_at});
    const data = await get(countOnly ? "inbox?count_only=true" : "inbox", current.signal);
    if (current !== inboxRequest) return;
    inboxCount(data.count);
    if (jump) {
      if (origin !== request || jumpBlocked()) return;
      const items = data.items;
      if (!items.length) return notice("No pending requests.");
      const index = items.findIndex(r => tab === "approvals" && r.project === project && r.id === id);
      const next = items[(index + 1) % items.length];
      if (next.id && typeof next.project === "string") {
        switchProject(next.project, "approvals", next.id);
        $("summary").tabIndex = -1;
        $("summary").focus();
      }
      return;
    }
    if (!countOnly && $("attention").open) displayInbox(data.items, data.failures || []);
  } catch (error) {
    if (current !== inboxRequest) return;
    if (error.message === "401") return lock();
    inboxCount(0);
    if (jump) return notice("Could not check pending requests.");
    if (!countOnly) $("inbox-message").textContent = "Refresh to check the latest inbox state.";
  } finally {
    clearTimeout(timer);
    if (current === inboxRequest) inboxRequest = null;
  }
}
$("dismiss").onclick = () => $("attention").close();
$("attention").onclose = () => { if (!$("attention").open) clearInbox(); };
$("inbox").onclick = () => {
  $("attention").showModal();
  refreshInbox();
};
$("refresh-inbox").onclick = () => refreshInbox();
setInterval(() => refreshInbox(true), 15000);
document.addEventListener("visibilitychange", () => refreshInbox(true));
let lookup, catalogRows = [];
function clearDiscovery() {
  lookup?.abort();
  catalogRows = [];
  $("catalog").replaceChildren();
  $("metadata").textContent = "";
  $("discover").disabled = false;
}
$("discover").onclick = async () => {
  clearDiscovery();
  const controller = lookup = new AbortController();
  const name = $("provider").value;
  $("discover").disabled = true;
  $("metadata").textContent = "Reading provider catalog…";
  try {
    const response = await api("discover", controller.signal, {name});
    const result = await response.json();
    if (controller.signal.aborted) return;
    catalogRows = result.models;
    for (const row of catalogRows) $("catalog").append(new Option(row.id, row.id));
    limits();
    if (!catalogRows.length) $("metadata").textContent = "Connected · no compatible IDs returned.";
  } catch (error) {
    if (controller.signal.aborted) return;
    if (error.message === "401") return lock();
    $("metadata").textContent = "Catalog unavailable. Check credentials or enter an ID manually.";
  } finally {
    if (!controller.signal.aborted) $("discover").disabled = false;
  }
};
function limits() {
  const model = $("route-model").value.trim();
  const name = $("provider").value;
  const entry = catalogRows.find(row => row.id === model);
  const capability = flag => flag == null ? "unknown" : flag ? "listed" : "unlisted";
  if (catalogRows.length) $("metadata").textContent = catalogRows.length + (catalogRows.length === 1 ? " model · " : " models · ") +
    (entry ? "tools " + capability(entry.tools) + " · images " + capability(entry.images) : "Select a listed ID to inspect capabilities.");
  const rates = management?.rates?.find(r => r.name === name && r.model === model);
  const price = Object.entries(management?.prices || {}).filter(([key]) =>
    model.toLowerCase().includes(key.toLowerCase())).sort((a,b) => b[0].length - a[0].length)[0]?.[1];
  const age = rates ? Date.now()/1000 - rates.observed_at : Infinity;
  const fresh = age >= 0 && age < 60;
  const health = rates?.probing ? "Checking recovery" : rates?.open_until > Date.now()/1000 ?
    "Circuit open until " + date(rates.open_until) : rates?.open_until ? "Ready to probe" :
    rates?.failures ? "Transient failures · " + rates.failures : rates?.success_at ? "Last success " + date(rates.success_at) : "Untested";
  const status = !rates?.observed_at ? "Rate limits unknown" : !fresh ? "Rate limits stale" :
    "Remaining · requests " + (rates.requests ?? "unknown") + " · tokens " + (rates.tokens ?? "unknown");
  $("quota").textContent = !name ? "" : health + " · " + status + (rates?.observed_at ? " · provider headers " + date(rates.observed_at) : "") +
    (price ? " · $/M input " + (price.input ?? "?") + " / output " + (price.output ?? "?") : " · Price unknown");
}
$("route-model").oninput = limits;
setInterval(() => { if (preferences.open && !$("connections").hidden) limits(); }, 5000);
$("reserve").onchange = () => {
  $("last-model").hidden = !$("reserve").value;
  $("last-model").required = !!$("reserve").value;
};
$("fallback").onchange = () => {
  if (!$("fallback").value) $("prefer").value = $("reserve").value = "";
  $("reserve").onchange();
  $("backup-model").hidden = $("payer").hidden = !$("fallback").value;
  $("backup-model").required = !!$("fallback").value;
};
let management, renaming, connecting;
function showRoute() {
  const choice = choices.get(project);
  $("billing").hidden = !management && !choice;
  $("billing").textContent = choice ? [choice, choice.fallback, choice.reserve].filter(Boolean)
    .map(row => row.name + " · " + row.model).join(" → ") + (choice.prefer_for ? " · alternate first for " + choice.prefer_for : "")
    : "Server default · " + $("model").textContent;
}
function resetConnections() {
  clearDiscovery();
  $("registry").replaceChildren();
  $("reserve").replaceChildren();
  choices.clear();
  management = null;
  connecting?.abort();
  connecting = null;
  $("connect-form").querySelector("button").disabled = false;
  renaming?.abort();
  renaming = null;
  for (const name of ["accounts", "registration", "provider", "billing", "connect-status", "rename-status", "snippet"]) $(name).replaceChildren();
  for (const name of ["custom-form", "connect-form", "rename-form", "route-form"]) $(name).reset();
  $("operator").hidden = $("billing").hidden = true;
}
function showConnections() {
  $("operator").hidden = !management;
  $("operator-note").hidden = !!management;
  if (!management) return;
  clearDiscovery();
  $("registry").replaceChildren();
  for (const account of management.accounts) {
    const card = add($("registry"), "div", "");
    add(card, "strong", account.name);
    add(card, "small", account.kind === "endpoint" ?
      (account.ready ? account.protocol + " · configured" : "Key missing") :
      account.kind + (account.kind === "external CLI" ? (account.installed ? " · installed" : " · absent") :
        (account.enabled ? " · enabled" : " · disabled")));
    if (account.capabilities) add(card, "small", account.capabilities.join(" · "));
  }
  const provider = $("provider");
  const choice = choices.get(project);
  provider.replaceChildren(new Option("Server default", ""));
  for (const row of management.providers) {
    const option = new Option(row.name + (row.ready ? "" : " · key missing"), row.name);
    option.disabled = !row.ready;
    provider.add(option);
  }
  $("persist").hidden = !project;
  $("remember").checked = false;
  $("fallback").replaceChildren(new Option("Stop without switching", ""));
  for (const option of [...provider.options].slice(1)) $("fallback").add(option.cloneNode(true));
  $("reserve").replaceChildren(new Option("No third provider", ""));
  for (const option of [...provider.options].slice(1)) $("reserve").add(option.cloneNode(true));
  $("reserve").value = choice?.reserve?.name || "";
  $("last-model").value = choice?.reserve?.model || "";
  $("prefer").value = choice?.prefer_for || "";
  $("fallback").value = choice?.fallback?.name || "";
  $("backup-model").value = choice?.fallback?.model || "";
  provider.value = choice?.name || "";
  $("route-model").value = choice?.model || "";
  updateRoute();
  $("accounts").replaceChildren();
  $("registration").replaceChildren();
  for (const row of management.profiles) {
    add($("accounts"), "li", row.profile + (row.enabled ? " · previously granted" : " · consent needed"));
    $("registration").add(new Option(row.profile, row.profile));
  }
  $("rename-form").hidden = !management.profiles.length;
  if (!management.profiles.length) add($("accounts"), "li", "No registrations");
}
function updateRoute() {
  const route = management.providers.find(r => r.name === $("provider").value);
  $("discover").hidden = $("alternate").hidden = !route;
  if (!route) $("fallback").value = "";
  $("fallback").onchange();
  limits();
  $("route-model").hidden = !route;
  $("route-model").required = !!route;
  $("route-hint").textContent = route ?
    (route.protocol === "responses" ? "Responses" : "Chat Completions") +
    " · This provider receives chat context and tool results. Uses its own billing. Unsaved changes reset on lock or reload." :
    "Use the server’s configured models and routing policy.";
}
$("provider").onchange = () => {
  clearDiscovery();
  $("route-model").value = $("fallback").value = $("backup-model").value = "";
  updateRoute();
};
$("route-form").onsubmit = async event => {
  event.preventDefault();
  const name = $("provider").value, model = $("route-model").value.trim();
  const valid = value => /^[a-zA-Z0-9][a-zA-Z0-9_./:+@-]{0,199}$/.test(value) && !value.includes("://");
  if (name && !valid(model)) {
    $("route-hint").textContent = "Enter a model ID without a provider URL.";
    return;
  }
  const choice = name ? {name, model} : null;
  if (choice && $("fallback").value) {
    choice.fallback = {name: $("fallback").value, model: $("backup-model").value.trim()};
    if ($("prefer").value) choice.prefer_for = $("prefer").value;
    if ($("reserve").value) {
      choice.reserve = {name: $("reserve").value, model: $("last-model").value.trim()};
      if (!valid(choice.reserve.model) || [choice, choice.fallback].some(r =>
        r.name === choice.reserve.name && r.model === choice.reserve.model)) {
        $("route-hint").textContent = "Choose a distinct third model.";
        return;
      }
    }
    if (!valid(choice.fallback.model) || (choice.fallback.name === name && choice.fallback.model === model)) {
      $("route-hint").textContent = "Choose a different fallback model.";
      return;
    }
  }
  if (project && $("remember").checked) {
    const current = request;
    try {
      await api(scoped("project-route"), AbortSignal.timeout(10000), {connection: choice});
      if (current !== request) return;
    } catch (error) {
      if (current !== request) return;
      if (error.message === "401") return lock();
      $("route-hint").textContent = "Save unconfirmed. Check your configuration and reload.";
      return;
    }
  }
  choices.set(project, choice);
  showRoute();
  preferences.close();
};
$("billing").onclick = () => pane("connections");
$("custom-form").oninput = () => $("snippet").textContent = "";
$("custom-form").onsubmit = event => {
  event.preventDefault();
  const url = new URL($("endpoint").value);
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if ((url.protocol !== "https:" && !(local && url.protocol === "http:")) ||
      url.username || url.password || url.search || url.hash) {
    $("snippet").textContent = "Use HTTPS or local HTTP without credentials, query or fragment.";
    return;
  }
  const key = $("variable").value;
  $("snippet").textContent = "[providers." + $("alias").value + "]\nbase_url = " + JSON.stringify(url.href) +
    "\nwire_api = " + JSON.stringify($("wire").value) + (key ? "\nenv_key = " + JSON.stringify(key) : "");
};
$("connect-form").onsubmit = async event => {
  event.preventDefault();
  if (connecting || renaming) return;
  const current = connecting = new AbortController();
  const button = $("connect-form").querySelector("button");
  button.disabled = true;
  $("connect-status").textContent = "Finish sign-in on this computer. This may take up to three minutes.";
  try {
    const signal = AbortSignal.any([current.signal, AbortSignal.timeout(300000)]);
    const profile = $("connect-label").value;
    const result = await (await api("subscriptions/connect", signal, {profile})).json();
    const catalog = await get(scoped("projects"), signal);
    if (current !== connecting) return;
    management = catalog.management;
    $("connect-status").textContent = "ChatGPT plan checked · " + result.models +
      " models listed. To chat, run argo subscription chat --profile " + profile + " in your terminal.";
    showConnections();
  } catch (error) {
    if (current !== connecting) return;
    if (error.message === "401") return lock();
    $("connect-status").textContent = "Registration unconfirmed. Check ChatGPT access and usage settings before retrying.";
  } finally {
    if (current === connecting) {
      button.disabled = false;
      connecting = null;
    }
  }
};
$("rename-form").onsubmit = async event => {
  event.preventDefault();
  if (renaming || connecting) return;
  const current = renaming = new AbortController();
  try {
    const signal = AbortSignal.any([current.signal, AbortSignal.timeout(10000)]);
    await api("subscriptions/rename", signal, {old: $("registration").value, new: $("rename").value});
    const catalog = await get(scoped("projects"), signal);
    if (current !== renaming) return;
    management = catalog.management;
    $("rename").value = "";
    $("rename-status").textContent = "Registration renamed.";
    showConnections();
  } catch (error) {
    if (current !== renaming) return;
    if (error.message === "401") return lock();
    $("rename-status").textContent = "Rename unconfirmed. Refresh and check both labels.";
  } finally {
    if (renaming === current) renaming = null;
  }
};

function switchProject(key, next = "sessions", record = "") {
  closeSchedules();
  $("schedules-open").hidden = true;
  closeRecall();
  project = key;
  showRoute();
  $("project").value = key;
  lists = {sessions: [], goals: [], approvals: []};
  $("return-run").hidden = !run || run.project === project;
  $("live").hidden = !run || run.project !== project;
  $("live").querySelector("p").textContent = $("live").hidden ? "" : run.text;
  $("live").querySelector("strong").textContent = "Running…";
  input.placeholder = "Ask Argo…";
  select(next, record);
}
function loadProjects(data) {
  $("schedules-open").hidden = !!project || !data.automations;
  const picker = $("project");
  picker.replaceChildren(new Option("Standalone", ""));
  for (const row of data.projects) picker.add(new Option(row.name, row.id));
  picker.value = project;
  $("settings").hidden = $("projects").hidden = false;
  $("model").textContent = data.model;
  $("protocol").textContent = data.protocol === "responses" ? "Responses API" : "Chat Completions API";
  management = data.management;
  $("inbox").hidden = false;
  countEnabled = !!data.inbox_count;
  refreshInbox(true);
  if (!choices.has(project) && management) choices.set(project, management.saved || null);
  showRoute();
  $("connectors").replaceChildren();
  for (const name of data.connectors) add($("connectors"), "li", name);
  if (!data.connectors.length) add($("connectors"), "li", "None configured");
}
$("project").onchange = event => switchProject(event.target.value);

const preferences = $("preferences");
function pane(name) {
  if (name === "connections") showConnections();
  for (const button of preferences.querySelectorAll("[data-pane]")) {
    const selected = button.dataset.pane === name;
    button.setAttribute("aria-pressed", String(selected));
    $(button.dataset.pane).hidden = !selected;
  }
  if (!preferences.open) preferences.showModal();
  if (name === "project-form") $("project-name").focus();
}
$("settings").onclick = () => pane("appearance");
$("add-project").onclick = () => pane("project-form");
$("close-settings").onclick = () => preferences.close();
for (const button of preferences.querySelectorAll("[data-pane]")) button.onclick = () => pane(button.dataset.pane);
preferences.onclose = () => {
  creating?.abort();
  creating = null;
  $("project-form").reset();
  $("project-form").querySelector("button").disabled = false;
  $("project-error").textContent = "";
};
$("project-form").onsubmit = async event => {
  event.preventDefault();
  if (creating) return;
  const current = creating = new AbortController();
  const button = $("project-form").querySelector("button");
  button.disabled = true;
  try {
    const response = await api("projects", AbortSignal.any([current.signal, AbortSignal.timeout(15000)]),
      {name: $("project-name").value.trim()});
    const row = await response.json();
    if (creating !== current) return;
    preferences.close();
    $("project").add(new Option(row.name, row.id));
    $("project").value = row.id;
    switchProject(row.id);
  } catch (error) {
    if (creating !== current) return;
    if (error.message === "401") return lock();
    $("project-error").textContent = error.message === "409" ? "Try another name or check project storage." :
      error.message === "400" ? "Enter a valid project name." : "Creation unconfirmed. Refresh before retrying.";
  } finally {
    if (creating === current) {
      button.disabled = false;
      creating = null;
    }
  }
};

function appearance(theme, reduce) {
  document.documentElement.dataset.appearance = theme;
  document.documentElement.toggleAttribute("data-reduce", reduce);
  $("reduce").checked = reduce;
  for (const option of document.querySelectorAll("[data-theme]")) {
    option.setAttribute("aria-pressed", String(option.dataset.theme === theme));
  }
  try {
    if (theme === "system" && !reduce) localStorage.removeItem("argo.appearance");
    else localStorage.setItem("argo.appearance", JSON.stringify({theme, reduce}));
  } catch { /* Private browsing can disable storage. */ }
}
for (const button of document.querySelectorAll("[data-theme]")) {
  button.append(label(button.dataset.theme));
  button.onclick = () => appearance(button.dataset.theme, $("reduce").checked);
}
$("reduce").onchange = () => appearance(document.documentElement.dataset.appearance || "system", $("reduce").checked);
try {
  const saved = JSON.parse(localStorage.getItem("argo.appearance"));
  if (saved && ["light", "dark", "system"].includes(saved.theme)) appearance(saved.theme, saved.reduce === true);
} catch { /* Use system defaults. */ }
$("navigation").onclick = () => {
  window.scrollTo(0, 0);
  $("search").focus({preventScroll:true});
};
$("panel").onclick = () => {
  const hidden = $("view").classList.toggle("compact");
  $("panel").setAttribute("aria-expanded", String(!hidden));
};
for (const button of tabs) button.onclick = () => select(button.dataset.tab);
$("search").oninput = drawList;
$("refresh").onclick = () => {
  composing = false;
  refresh();
};
$("more").onclick = () => refresh(true);
$("lock").onclick = lock;
$("login").onsubmit = event => {
  event.preventDefault();
  token = $("key").value;
  $("key").value = "";
  refresh();
};
setInterval(() => {
  if (!$("answer") && !busy && !reviewing && !composing && !input.value && !run && (tab !== "goals" || !id) && $("login").hidden && !$("attention").open && !preferences.open && !$("palette").open && !$("recall").open && !$("automations").open && !document.hidden && !document.querySelector("details[open]") &&
      !$("events").dataset.older && $("events").childElementCount <= 50) {
    const main = document.querySelector("main");
    const atLatest = tab === "sessions" && id && $("composer").getBoundingClientRect().bottom <= innerHeight &&
      $("events").getBoundingClientRect().bottom <= $("composer").getBoundingClientRect().top + 2;
    if (tab === "sessions" && id ? atLatest : !main.scrollTop && !window.scrollY) refresh();
  }
}, 15000);

// Both Argo streams use one JSON data line per event. Decode across TCP chunks.
async function consume(response, handle) {
  let buffer = "";
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (done) return;
      buffer += value;
      let end;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        const [event, data] = buffer.slice(0, end).split("\n");
        buffer = buffer.slice(end + 2);
        if (event.startsWith("event: ") && data?.startsWith("data: ")) {
          handle(event.slice(7), data.slice(6));
        }
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}

async function follow(head) {
  const controller = watch = new AbortController();
  const {signal} = controller;
  const goal = id;
  while (!signal.aborted) {
    try {
      const response = await api("goals/" + encodeURIComponent(goal) + "/updates?after=" + head, signal);
      await consume(response, (kind, data) => {
        if (signal.aborted || kind !== "goal") return;
        const frame = JSON.parse(data);
        if (frame.head < head) return;
        if (frame.goal.id !== goal || (frame.after !== null && frame.after !== head)) {
          head = 0;
          throw new Error("Gap");
        }
        head = frame.head;
        const row = lists.goals.find(r => r.id === goal);
        if (row) row.status = frame.goal.status;
        if (!frame.goal.mission && !frame.goal.team) drawList();
        renderGoal(frame, row);
        if (frame.after === null) $("events").replaceChildren();
        events(frame, frame.after !== null);
        $("sync").textContent = "Live";
      });
    } catch (error) {
      if (signal.aborted) return;
      if (error.message === "401") return lock();
      if (error.message === "404") return refresh();
    }
    if (!signal.aborted) {
      $("sync").textContent = "Reconnecting…";
      await new Promise(resolve => setTimeout(resolve, 2000));
    }
  }
}

function action(parent, title, callback) {
  const button = add(parent, "button", title, "action");
  button.onclick = callback;
  return button;
}
function failedAction(error) {
  if (error.message === "401") return lock();
  notice(error.message === "409" ? "Expired or already changed. Refresh to check the current state." :
    "Connection lost. Check the current state before trying again.");
}
// A decision can commit even when the response never arrives. Only retry the read.
async function reconcile(path, current) {
  if (current !== request) return;
  const content = $("events");
  content.replaceChildren();
  notice("Checking decision…");
  try {
    const receipt = await get(path + "/status", AbortSignal.any([current.signal, AbortSignal.timeout(8000)]));
    if (current !== request || receipt.id !== id) return;
    notice();
    if (receipt.status === "decided" && ["approve", "deny"].includes(receipt.decision)) {
      const approved = receipt.decision === "approve";
      const status = $("summary").querySelector(".status");
      status.className = "status";
      status.textContent = approved ? "Approved" : "Denied";
      add(content, "p", "Recorded " + date(receipt.decided_at) + ". Check goal history for execution status.");
      lists.approvals = lists.approvals.filter(item => item.id !== id);
      drawList();
      return;
    }
    notice("Still pending. Refresh to review the request again.");
  } catch (error) {
    if (current !== request) return;
    if (error.message === "401") return lock();
    notice("Decision unconfirmed. No automatic resubmission.");
    action(content, "Check status", () => reconcile(path, current));
  }
}

async function submit(path, body, durable = false) {
  const current = request;
  for (const button of document.querySelectorAll(".action")) button.disabled = true;
  try {
    await api(path, AbortSignal.any([current.signal, AbortSignal.timeout(15000)]), body);
    if (durable) return reconcile(path, current);
    if (current === request) {
      const updated = refresh();
      const next = request;
      await updated;
      if (body.answer && request === next && !$("view").hidden) notice("Answer sent.");
    }
  } catch (error) {
    if (durable && error.message !== "401") return reconcile(path, current);
    if (current === request) failedAction(error);
  }
}
async function review(row) {
  reviewing = true;
  const current = request;
  const path = "approvals/" + encodeURIComponent(row.id);
  try {
    const detail = await get(path, current.signal);
    if (current !== request || detail.id !== id) return;
    const content = $("events");
    content.replaceChildren();
    add(content, "p", detail.reason);
    add(content, "pre", detail.args);
    if (detail.expires_at) add(content, "p", "Expires " + date(detail.expires_at));
    add(content, "p", "Approving allows this tool call to run with the arguments above.");
    const durable = detail.source !== "serve";
    action(content, "Approve once", () => submit(path, {approve: true}, durable));
    action(content, "Deny", () => submit(path, {approve: false}, durable));
  } catch (error) {
    if (current === request) failedAction(error);
  }
}

$("new").onclick = () => {
  request?.abort();
  request = null;
  busy = false;
  composing = true;
  tab = "sessions";
  id = input.value = $("search").value = "";
  reset();
  drawList();
  notice();
  $("composer").hidden = false;
  add($("summary"), "h1", "New chat");
  input.placeholder = "Ask Argo…";
  input.focus();
};
$("return-run").onclick = () => {
  if (run) switchProject(run.project);
};
$("stop").onclick = () => run?.abort();
$("composer").onsubmit = async event => {
  event.preventDefault();
  const task = input.value.trim();
  if (run || !task || tab !== "sessions" || busy) return;
  const controller = run = new AbortController();
  controller.project = project;
  controller.text = "";
  const output = $("live").querySelector("p");
  const session = id;
  controller.session = session;
  $("composer").hidden = $("new").disabled = true;
  $("live").hidden = false;
  $("live").scrollIntoView({block:"center"});
  output.textContent = input.value = "";
  notice();
  const approvalPath = scoped("approvals?monitor=true&include_questions=true");
  const sessionPath = scoped("sessions?monitor=true");
  let previous = "";
  const monitor = setInterval(async () => {
    try {
      const data = await get(approvalPath, controller.signal);
      if (controller !== run || controller.project !== project) return;
      const pending = requests(data);
      const signature = pending.map(a => a.id).join(",");
      if (signature !== previous && tab === "sessions") {
        const rows = await get(sessionPath, controller.signal);
        if (controller !== run || controller.project !== project || tab !== "sessions") return;
        lists.sessions = rows.data;
      }
      lists.approvals = pending;
      if (signature !== previous) {
        previous = signature;
        drawList();
      }
      tabs.find(b => b.dataset.tab === "approvals").querySelector("span").textContent = pending.length;
      $("live").querySelector("strong").textContent = pending.length ?
        "Needs input · Open Requests" : "Running…";
    } catch (error) {
      if (controller === run && error.message === "401") lock();
    }
  }, 3000);
  let result;
  try {
    const response = await api(scoped("agent"), controller.signal, {task, stream: true, interactive: $("interactive").checked, session_id: session || undefined, connection: choices.get(project) || undefined});
    await consume(response, (kind, data) => {
      if (controller !== run) return;
      if (kind === "delta") {
        const text = JSON.parse(data).text;
        controller.text += text;
        if (controller.project === project) output.append(document.createTextNode(text));
      }
      if (kind === "result") result = JSON.parse(data);
      if (kind === "error") throw new Error("Run failed");
    });
    if (!result) throw new Error("Incomplete");
    if (controller !== run || controller.project !== project) return;
    if (tab === "sessions" && id === session) select("sessions", result.session_id);
    else notice("Run finished. Open Sessions to view the result.");
  } catch (error) {
    if (controller !== run) return;
    if (error.message === "401") return lock();
    if (controller.project !== project) return;
    if (choices.get(project) && ["400", "403", "409"].includes(error.message)) {
      return notice("Connection rejected. Check the model, server key, pricing and provider settings. No fallback.");
    }
    notice("Run stopped or disconnected. Check Sessions before retrying. No automatic retry.");
  } finally {
    clearInterval(monitor);
    $("live").querySelector("strong").textContent = "Running…";
    if (controller === run) {
      run = null;
      $("new").disabled = false;
      $("return-run").hidden = $("live").hidden = true;
      $("composer").hidden = tab !== "sessions";
      output.textContent = "";
    }
  }
};
refresh();

function focusBlocked(previous) {
  const cards = [...document.querySelectorAll("#mission [data-blocked] .task")];
  if (!cards.length) return;
  const current = previous ?? document.activeElement.closest(".worker")?.dataset.goal;
  const index = cards.findIndex(card => card.closest(".worker").dataset.goal === current);
  const target = cards[(index + 1) % cards.length];
  $("mission").querySelector(".next-blocked").dataset.lastGoal = target.closest(".worker").dataset.goal;
  target.focus({preventScroll:true});
  target.scrollIntoView({block:"nearest"});
}
document.addEventListener("keydown", event => {
  if (!event.altKey || !event.shiftKey || event.ctrlKey || event.metaKey || event.code !== "KeyB" ||
      event.repeat || event.isComposing || document.querySelector("dialog[open]") ||
      event.target.isContentEditable || event.target.closest("input,textarea,select") ||
      !$("mission") || $("view").hidden) return;
  event.preventDefault();
  focusBlocked();
});

function installSplitter(id, min, max, ratio, defaultMax, direction) {
  const handle = $(id + "-split");
  const key = "argo.width." + id;
  let saved = null, width, limit, drag;
  try {
    const value = Number(localStorage.getItem(key));
    if (Number.isFinite(value) && value >= min && value <= max) saved = value;
  } catch { /* Storage is optional. */ }

  function render(value) {
    limit = Math.min(max, Math.floor(innerWidth * 0.28));
    limit = Math.max(min, limit);
    const automatic = Math.min(defaultMax, Math.max(min, innerWidth * ratio));
    width = Math.round(Math.min(limit, Math.max(min, value ?? automatic)));
    document.documentElement.style.setProperty("--" + id + "-width", width + "px");
    handle.setAttribute("aria-valuemin", min);
    handle.setAttribute("aria-valuemax", limit);
    handle.setAttribute("aria-valuenow", width);
    handle.setAttribute("aria-valuetext", width + " pixels");
  }
  function commit(value) {
    render(value);
    saved = value == null ? null : width;
    try {
      if (saved == null) localStorage.removeItem(key);
      else localStorage.setItem(key, String(saved));
    } catch { /* Keep in memory. */ }
  }
  handle.onkeydown = event => {
    const step = (event.shiftKey ? 32 : 8) * direction;
    const actions = {ArrowLeft: width - step, ArrowRight: width + step, Home: min, End: limit, Enter: null};
    if (!Object.hasOwn(actions, event.key)) return;
    event.preventDefault();
    commit(actions[event.key]);
  };
  handle.ondblclick = () => commit(null);
  handle.onpointerdown = event => {
    if (event.button !== 0 || drag) return;
    handle.setPointerCapture(event.pointerId);
    drag = {id:event.pointerId, start:event.clientX, width};
  };
  handle.onpointermove = event => {
    if (drag?.id === event.pointerId) render(drag.width + direction * (event.clientX - drag.start));
  };
  handle.onpointerup = event => {
    if (drag?.id !== event.pointerId) return;
    drag = null;
    commit(width);
  };
  handle.onlostpointercapture = () => {
    if (drag) render(saved);
    drag = null;
  };
  window.addEventListener("resize", () => render(saved));
  render(saved);
}
installSplitter("sidebar", 245, 380, 0.20, 310, 1);
installSplitter("inspector", 235, 380, 0.21, 305, -1);

// The switcher searches the same project-scoped snapshot as the sidebar.
const palette = $("palette"), query = $("query"), matches = $("matches");
function closePalette() {
  palette.close();
  matches.replaceChildren();
  query.value = "";
  query.removeAttribute("aria-activedescendant");
}
function protectedWork() {
  return busy || reviewing || run || input.value || $("answer")?.value;
}
function highlight(index) {
  const options = matches.children;
  if (!options.length) return;
  const chosen = options[(index + options.length) % options.length];
  for (const option of options) option.setAttribute("aria-selected", String(option === chosen));
  query.setAttribute("aria-activedescendant", chosen.id);
  chosen.scrollIntoView({block:"nearest"});
}
function destinations() {
  matches.replaceChildren();
  query.removeAttribute("aria-activedescendant");
  if (protectedWork()) {
    $("hint").textContent = "Finish the current draft or action before switching.";
    return;
  }
  const needle = query.value.trim().toLowerCase();
  function option(name, kind, open, key = "", duplicate = false) {
    if (!(name + " " + key + " " + kind).toLowerCase().includes(needle)) return;
    const row = add(matches, "div", "");
    row.id = "match-" + matches.children.length;
    row.setAttribute("role", "option");
    add(row, "span", name);
    add(row, "small", duplicate ? kind + " · " + key : kind);
    row.title = key ? name + " · " + key : name;
    row.onclick = () => {
      if (protectedWork()) return destinations();
      closePalette();
      open();
    };
  }
  option("Models and connections", "Settings", () => pane("connections"));
  option("Appearance", "Settings", () => pane("appearance"));
  if (!$("schedules-open").hidden) option("Automations", "Workspace", openSchedules);
  for (const [group, kind] of [["approvals","Request"], ["goals","Goal"], ["sessions","Chat"]]) {
    const counts = new Map();
    for (const row of lists[group]) counts.set(title(row), (counts.get(title(row)) || 0) + 1);
    for (const row of lists[group]) {
      option(title(row), kind, () => select(group, row.id), row.id, counts.get(title(row)) > 1);
    }
  }
  $("hint").textContent = matches.children.length ? "↑ ↓   Navigate     ↵   Open" : "No matching destinations";
  highlight(0);
}
function openPalette() {
  if ($("jump").hidden || document.querySelector("dialog[open]")) return;
  palette.showModal();
  destinations();
}
$("jump").onclick = openPalette;
$("escape").onclick = closePalette;
palette.oncancel = closePalette;
query.oninput = destinations;
query.onkeydown = event => {
  if (event.isComposing) return;
  const current = $(query.getAttribute("aria-activedescendant"));
  if (event.key === "Enter") {
    event.preventDefault();
    current?.click();
  } else if (["ArrowUp","ArrowDown"].includes(event.key)) {
    event.preventDefault();
    highlight([...matches.children].indexOf(current) + (event.key === "ArrowDown" ? 1 : -1));
  }
};
document.addEventListener("keydown", event => {
  if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey &&
      !event.isComposing && event.key.toLowerCase() === "k" && !$("jump").hidden &&
      !document.querySelector("dialog[open]")) {
    event.preventDefault();
    openPalette();
  }
});

function renderTiming(graph, nodes) {
  const now = Date.now() / 1000;
  const timed = nodes.filter(n => Number.isFinite(n.started_at) && n.started_at > 0 &&
    (Number.isFinite(n.finished_at) ? n.finished_at >= n.started_at :
      n.finished_at == null && n.status === "running" && n.started_at <= now));
  if (!timed.length) return;
  const panel = add(graph, "details", "");
  panel.id = "timeline";
  add(panel, "summary", "Execution timeline · " + timed.length + " of " + nodes.length + " timed");
  for (const node of timed.sort((a,b) => a.started_at - b.started_at)) {
    const row = add(panel, "div", "", "timing");
    row.dataset.begin = node.started_at;
    if (node.finished_at != null) row.dataset.end = node.finished_at;
    const name = add(row, "span", node.title || node.id);
    name.title = name.textContent;
    add(add(row, "div", "", "track"), "i", "");
    add(row, "small", "");
  }
  panel.ontoggle = () => { if (panel.open) updateTiming(panel); };
  updateTiming(panel);
}
function updateTiming(panel) {
  const rows = [...panel.querySelectorAll(".timing")];
  const now = Date.now() / 1000;
  const start = Math.min(...rows.map(row => Number(row.dataset.begin)));
  const end = Math.max(...rows.map(row => Number(row.dataset.end || now)));
  const span = end - start || 1;
  for (const row of rows) {
    const begin = Number(row.dataset.begin), finish = Number(row.dataset.end || now);
    const bar = row.querySelector("i");
    bar.style.left = (begin - start) / span * 100 + "%";
    bar.style.width = Math.max(0, finish - begin) / span * 100 + "%";
    const offset = Math.floor(begin - start);
    const duration = elapsed({started_at:begin, finished_at:finish});
    row.querySelector("small").textContent = "+" + offset + "s · " + duration;
    row.title = date(begin) + " → " + (row.dataset.end ? date(finish) : "Running");
  }
}

let recallRequest, notes = [];
function clearRecords() {
  $("usage-totals").hidden = $("usage-groups").hidden = true;
  $("usage-totals").replaceChildren();
  for (const button of $("usage-groups").children) button.onclick = null;
  recallRequest?.abort();
  recallRequest = null;
  notes = [];
  $("records").replaceChildren();
  $("recall-status").textContent = "";
}
function closeRecall() {
  clearUndo();
  delete $("recall").dataset.saving;
  clearRecords();
  $("recall").close();
  $("archive").checked = false;
  $("scope-label").textContent = $("phrase").value = "";
}
function openRecall(memory) {
  const phrase = query.value.trim().slice(0, 100);
  closePalette();
  clearRecords();
  $("recall-title").textContent = memory ? "Memory" : "Search transcripts";
  $("scope-label").textContent = project ? "Project · " + $("project").selectedOptions[0].text :
    memory ? "Standalone · Shared operator memory" : "Standalone · Operator sessions";
  $("find-history").hidden = memory;
  $("archive-option").hidden = memory;
  $("note-filters").hidden = !memory;
  $("phrase").value = memory ? "" : phrase;
  $("recall").showModal();
  if (memory) {
    loadRecall(true);
  } else {
    $("phrase").focus();
    if (phrase.length >= 2) loadRecall(false);
    else $("recall-status").textContent = "Search recent conversations with at least two characters.";
  }
}
function showNotes(status) {
  $("records").replaceChildren();
  for (const button of $("note-filters").children) {
    button.setAttribute("aria-pressed", String(button.dataset.status === status));
  }
  for (const note of notes) {
    if (status !== "all" && note.status !== status) continue;
    const item = add($("records"), "details", "");
    const heading = add(item, "summary", "");
    add(heading, "strong", note.title || note.id);
    add(heading, "small", label(note.status), note.status === "active" ? "good" : "warn");
    add(item, "div", note.text, "excerpt");
    add(item, "small", [note.layer, note.kind, note.id, "Generation " + note.generation].join(" · "));
    add(item, "small", "Updated " + (date(note.updated_at) || "unknown"));
    add(item, "small", "Source · " + ([note.source, note.source_ref].filter(Boolean).join(" · ") || "Unknown"));
    noteControls(item, note);
    if (note.status === "superseded") {
      add(item, "small", "Replaced by · " + (note.replacement ?
        [note.replacement_title, note.replacement].filter(Boolean).join(" · ") : "Unavailable"));
    }
  }
  if (!$("records").children.length) add($("records"), "p", "No matching notes.");
}
async function loadRecall(memory) {
  clearRecords();
  const phrase = $("phrase").value.trim();
  const status = $("recall-status");
  if (!memory && phrase.length < 2) {
    status.textContent = "Enter at least two characters.";
    return;
  }
  const current = recallRequest = new AbortController();
  const timer = setTimeout(() => current.abort(), 15000);
  status.textContent = memory ? "Reading notes…" : "Searching…";
  try {
    const response = await api(scoped(memory ? "memory/inspect" : "history/search"),
      current.signal, memory ? undefined : {query:phrase, archive:$("archive").checked});
    const data = await response.json();
    if (current !== recallRequest) return;
    if (memory) {
      notes = data.items;
      $("archived-filter").hidden = !data.writable;
      status.textContent = (data.partial ? "Latest 100 notes" : quantity(notes.length, "note")) + " · Current generation" + (data.writable ? "" : " · Read only");
      showNotes("all");
    } else {
      status.textContent = data.items.length + (data.items.length === 1 ? " match · " : " matches · ") + data.scanned + " sessions scanned" +
        (data.engine === "fts5" ? " · Indexed" : data.engine === "scan" ? " · Direct scan" : "") +
        (data.partial ? " · Partial results" : "");
      for (const hit of data.items) {
        const row = add($("records"), "button", "");
        add(row, "strong", hit.title);
        add(row, "div", hit.excerpt, "excerpt");
        add(row, "small", label(hit.kind) + " · " + hit.id);
        row.onclick = () => {
          if (protectedWork()) {
            status.textContent = "Finish the current draft or action before switching.";
            return;
          }
          closeRecall();
          select("sessions", hit.id);
        };
      }
    }
  } catch (error) {
    if (current !== recallRequest) return;
    if (error.message === "401") return lock();
    status.textContent = "Unable to load records. Close and retry.";
  } finally {
    clearTimeout(timer);
  }
}
$("recall").oncancel = closeRecall;
$("recall-close").onclick = closeRecall;
$("notes-open").onclick = () => openRecall(true);
$("history-open").onclick = () => openRecall(false);
$("phrase").oninput = clearRecords;
$("archive").onchange = () => loadRecall(false);
$("find-history").onsubmit = event => {
  event.preventDefault();
  loadRecall(false);
};
for (const button of $("note-filters").children) button.onclick = () => showNotes(button.dataset.status);
// Search inputs otherwise consume the first Escape to erase their text.
for (const [field, close] of [[query, closePalette], [$("phrase"), closeRecall]]) {
  field.addEventListener("keydown", event => {
    if (event.key === "Escape" && !event.isComposing) {
      event.preventDefault();
      close();
    }
  });
}

function quantity(count, name) {
  return count.toLocaleString() + " " + name + (count === 1 ? "" : "s");
}
function openUsage() {
  closePalette();
  clearRecords();
  $("recall-title").textContent = "Usage";
  $("scope-label").textContent = project ? "Project · " + $("project").selectedOptions[0].text : "Standalone · Operator sessions";
  for (const key of ["find-history", "archive-option", "note-filters"]) $(key).hidden = true;
  $("recall").showModal();
  loadUsage();
}
function costLabel(row) {
  if (!row.calls || row.calls === row.unpriced) return "Cost unknown";
  const amount = row.priced_usd > 0 && row.priced_usd < 0.00001 ? "< $0.00001" : "$" + row.priced_usd.toFixed(5);
  return (row.unpriced ? "Priced only · " : "Est. ") + amount;
}
async function loadUsage() {
  const current = recallRequest = new AbortController();
  const timer = setTimeout(() => current.abort(), 15000);
  const status = $("recall-status");
  status.textContent = "Reading recent sessions…";
  try {
    const data = await get(scoped("usage/dashboard"), current.signal);
    if (current !== recallRequest) return;
    const total = data.total;
    const panel = $("usage-totals");
    panel.hidden = $("usage-groups").hidden = false;
    for (const [key, value] of [["Tokens", total.tokens.toLocaleString()], ["Responses", total.calls],
        ["Estimated cost", costLabel(total)]]) {
      const cell = add(panel, "div", "");
      add(cell, "small", key);
      add(cell, "strong", value);
    }
    status.textContent = quantity(data.sessions.length, "recent session") + " · " + quantity(total.unpriced, "unpriced response") +
      " · Duplicates counted once" + (data.partial ? " · Partial coverage" : "");
    const showGroup = name => {
      $("records").replaceChildren();
      for (const button of $("usage-groups").children) {
        button.setAttribute("aria-pressed", String(button.dataset.group === name));
      }
      for (const row of data[name]) {
        const card = add($("records"), "div", "", "ledger");
        add(card, "strong", row.label);
        add(card, "span", row.tokens.toLocaleString() + " tokens");
        const bar = add(card, "progress", "");
        bar.setAttribute("aria-label", row.label + " token share");
        bar.max = total.tokens || 1;
        bar.value = row.tokens;
        add(card, "small", quantity(row.calls, "response") + " · " + costLabel(row));
      }
      if (!data[name].length) add($("records"), "p", "No recorded usage.");
    };
    for (const button of $("usage-groups").children) button.onclick = () => showGroup(button.dataset.group);
    showGroup("models");
  } catch (error) {
    if (current !== recallRequest) return;
    if (error.message === "401") return lock();
    status.textContent = "Unable to load usage. Close and retry.";
  } finally {
    clearTimeout(timer);
  }
}
$("usage-open").onclick = openUsage;

function clearUndo() {
  $("note-undo").hidden = true;
  $("note-undo").querySelector("button").onclick = null;
}
async function changeNote(note, action, values = {}, undo = false) {
  const current = recallRequest;
  if (!current || $("recall").hasAttribute("data-saving")) return;
  const status = $("recall-status");
  $("recall").dataset.saving = "true";
  status.textContent = "Saving…";
  const timer = setTimeout(() => current.abort(), 15000);
  try {
    const response = await api(scoped("memory/change"), current.signal,
      {id:note.id, revision:note.revision, action, ...values});
    const result = await response.json();
    if (current !== recallRequest) return;
    clearUndo();
    if (!undo) {
      const inverse = {edit:"edit", archive:"restore", restore:"archive"}[action];
      const previous = action === "edit" ? {title:note.title, text:note.text} : {};
      $("note-undo").hidden = false;
      $("note-undo").querySelector("span").textContent =
        {edit:"Changes saved", archive:"Note archived", restore:"Note restored"}[action];
      $("note-undo").querySelector("button").onclick = () =>
        changeNote({id:note.id, revision:result.revision}, inverse, previous, true);
    }
    delete $("recall").dataset.saving;
    await loadRecall(true);
  } catch (error) {
    if (current !== recallRequest) return;
    if (error.message === "401") return lock();
    status.textContent = error.message === "409" ?
      "Change rejected. Reopen memory to check for newer changes, duplicate notes or sensitive text." :
      "Save unconfirmed. Reopen memory to check the current note.";
  } finally {
    clearTimeout(timer);
    if (current === recallRequest) delete $("recall").dataset.saving;
  }
}
function noteControls(item, note) {
  if (!note.revision) return;
  const controls = add(item, "div", "", "note-actions");
  function button(name, click) {
    const button = add(controls, "button", name);
    button.onclick = click;
  }
  if (note.status === "archived") {
    button("Restore", () => changeNote(note, "restore"));
    return;
  }
  button("Edit", () => {
    controls.replaceChildren();
    controls.classList.add("editing");
    const title = add(controls, "input", "");
    title.placeholder = "Note title";
    title.setAttribute("aria-label", "Note title");
    title.maxLength = 240;
    title.value = note.title;
    const text = add(controls, "textarea", "");
    text.setAttribute("aria-label", "Note text");
    text.value = note.text;
    text.maxLength = 2000;
    button("Save", () => {
      if (!text.value.trim()) return text.focus();
      changeNote(note, "edit", {title:title.value, text:text.value});
    });
    button("Cancel", () => {
      controls.remove();
      noteControls(item, note);
    });
    text.focus();
  });
  button("Archive", () => changeNote(note, "archive"));
}

let scheduleRequest;
function closeSchedules() {
  scheduleRequest?.abort();
  scheduleRequest = null;
  $("automations").close();
  $("worker-health").replaceChildren();
  $("automations").inert = false;
  $("schedule-form").reset();
  $("schedule-list").replaceChildren();
  $("schedule-status").textContent = "";
}
function scheduleMode(creating) {
  $("schedule-form").hidden = !creating;
  $("schedule-list").hidden = creating;
  $("add-schedule").parentElement.hidden = creating;
  $("schedule-status").textContent = "";
  if (creating) {
    $("schedule-form").reset();
    $("schedule-kind").onchange();
    $("schedule-name").focus();
  }
}
function openSchedules() {
  if (project || $("schedules-open").hidden) return;
  closePalette();
  scheduleMode(false);
  $("automations").showModal();
  schedules();
}
function workerHealth(health) {
  const panel = $("worker-health");
  panel.replaceChildren();
  if (!health) return;
  const labels = {online:"Online", busy:"Busy", unknown:"No heartbeat yet",
    stale:"Heartbeat overdue", stopped:"Stopped", error:"Poll error"};
  const warning = ["stale","error","stopped"].includes(health.state);
  add(panel, "strong", "Daemon · " + labels[health.state], warning ? "warn" : "");
  if (health.workers) add(panel, "span", quantity(health.workers, "worker") + " · " + health.busy + " busy");
  if (health.seen) add(panel, "small", "Last heartbeat " + date(health.seen));
  if (health.overdue_s != null) add(panel, "small", "Oldest schedule due " + health.overdue_s + "s ago", "warn");
}
function renderSchedules(rows) {
  const list = $("schedule-list");
  list.replaceChildren();
  let attention = 0;
  for (const row of rows) {
    const card = add(list, "section", "", "schedule");
    const heading = add(card, "div", "", "schedule-toolbar");
    add(heading, "strong", row.name);
    const state = !row.next_run ? "Completed schedule" : row.enabled ? "Active" : "Paused";
    add(heading, "span", state, row.enabled ? "status good" : "status");
    add(card, "p", row.goal);
    const frequency = {daily:"Daily at " + row.spec.at + " (daemon time)", weekly:"Every 7 days",
      interval:"Every " + quantity(row.spec.seconds / 60, "minute"), once:"Once"}[row.kind];
    add(card, "small", frequency + (row.enabled ? " · Next due " + date(row.next_run) : ""));
    const controls = add(card, "div", "", "schedule-toolbar");
    const change = action => schedules({action, id:row.id, enabled:row.enabled, next_run:row.next_run});
    if (row.next_run) {
      const toggle = add(controls, "button", row.enabled ? "Pause" : "Resume");
      toggle.onclick = () => change(row.enabled ? "pause" : "resume");
    }
    const remove = add(controls, "button", "Remove");
    remove.onclick = () => {
      controls.replaceChildren();
      add(controls, "small", "Remove schedule? Queued runs stay.");
      add(controls, "button", "Confirm removal").onclick = () => change("remove");
      add(controls, "button", "Cancel").onclick = () => renderSchedules(rows);
    };
    if (!row.runs.length) continue;
    add(card, "small", "Recent runs");
    for (const run of row.runs) {
      const failed = ["failed","interrupted"].includes(run.status);
      if (failed || run.status === "awaiting_approval") attention++;
      const jump = add(card, "button", "", "scheduled-run");
      add(jump, "span", label(run.status), failed ? "bad" : run.status === "done" ? "good" : "");
      add(jump, "small", date(run.created_at) +
        (Number.isFinite(run.delay_s) ? " · Started +" + run.delay_s + "s" : "") + "  →");
      jump.onclick = () => {
        if (protectedWork()) {
          $("schedule-status").textContent = "Finish the current draft or action before switching.";
          return;
        }
        closeSchedules();
        select("goals", run.id);
      };
    }
  }
  $("schedule-status").textContent = rows.length ?
    quantity(rows.length, "schedule") + (attention ? " · Needs attention · " + attention : "") :
    "No desktop schedules yet.";
}
async function schedules(change) {
  if (scheduleRequest) return;
  const current = scheduleRequest = new AbortController();
  const timer = setTimeout(() => current.abort(), 15000);
  const status = $("schedule-status");
  status.textContent = change ? "Saving…" : "Loading…";
  $("automations").inert = true;
  try {
    if (change) await api("automations", current.signal, change);
    const data = await get("automations", current.signal);
    if (current !== scheduleRequest) return;
    scheduleMode(false);
    workerHealth(data.health);
    renderSchedules(data.schedules);
  } catch (error) {
    if (current !== scheduleRequest) return;
    if (error.message === "401") return lock();
    status.textContent = error.message === "409" ? "Name in use or schedule changed. Refresh and check." :
      error.message === "400" ? "Check the schedule fields and remove any credentials." :
      "Could not confirm schedules. Refresh before retrying.";
  } finally {
    clearTimeout(timer);
    if (current === scheduleRequest) {
      scheduleRequest = null;
      $("automations").inert = false;
    }
  }
}
$("schedules-open").onclick = openSchedules;
$("automations").oncancel = closeSchedules;
$("close-automations").onclick = closeSchedules;
$("add-schedule").onclick = () => scheduleMode(true);
$("reload-schedules").onclick = () => schedules();
$("cancel-schedule").onclick = () => { scheduleMode(false); schedules(); };
$("schedule-kind").onchange = () => {
  const kind = $("schedule-kind").value;
  $("delay-label").hidden = $("schedule-minutes").disabled = !["once","interval"].includes(kind);
  $("time-label").hidden = $("schedule-time").disabled = kind !== "daily";
};
$("schedule-form").onsubmit = event => {
  event.preventDefault();
  schedules({action:"create", name:$("schedule-name").value, goal:$("schedule-goal").value,
    kind:$("schedule-kind").value, minutes:Number($("schedule-minutes").value), at:$("schedule-time").value});
};
