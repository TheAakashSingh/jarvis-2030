"use strict";
// JARVIS dashboard. Auth is an HttpOnly session cookie; the CSRF token lives only in memory.
// All dynamic text goes through textContent, so server data can never become markup.
const $ = (selector) => document.querySelector(selector);
const state = { csrf: null, principal: "", isAdmin: false, conversation: null, taskStream: null, timer: null };

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== false && value != null) node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child == null) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}
const setText = (selector, value) => { $(selector).textContent = value ?? ""; };

class AuthRequired extends Error {}

async function api(path, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = { ...(options.headers || {}) };
  if (options.body !== undefined && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  if (method !== "GET" && state.csrf) headers["X-CSRF-Token"] = state.csrf;
  const response = await fetch(path, { ...options, method, headers, credentials: "same-origin" });
  if (response.status === 401) {
    showLogin();
    throw new AuthRequired("Session expired");
  }
  if (options.raw) return response;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? "");
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return body;
}
const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body ?? {}) });
const del = (path, body) => api(path, { method: "DELETE", ...(body ? { body: JSON.stringify(body) } : {}) });

function listOf(selector, items, render, empty = "Nothing here yet.") {
  const list = $(selector);
  list.replaceChildren();
  if (!items.length) list.append(h("li", { class: "item" }, h("small", { class: "muted" }, empty)));
  items.forEach((item) => list.append(render(item)));
}
const row = (title, detail, pill, actions = []) => h("li", { class: "item" },
  h("div", {}, h("strong", {}, title), h("small", {}, detail || "")),
  h("div", { class: "row" }, pill ? h("span", { class: "pill" }, pill) : null, ...actions));
const button = (label, onclick, cls = "secondary small", testid) =>
  h("button", { type: "button", class: cls, onclick, "data-testid": testid }, label);
const guard = (output, fn) => async (...args) => {
  try { await fn(...args); } catch (error) { if (!(error instanceof AuthRequired)) setText(output, error.message); }
};

// ---------------------------------------------------------------- session
function showLogin() {
  state.csrf = null;
  $("#app-view").hidden = true;
  $("#login-view").hidden = false;
  stopTaskStream();
  clearInterval(state.timer);
}
async function enterApp(session) {
  state.csrf = session.csrf_token;
  state.principal = session.principal;
  state.isAdmin = session.is_admin;
  $("#login-view").hidden = true;
  $("#app-view").hidden = false;
  setText("#who", `${session.principal}${session.is_admin ? " (admin)" : ""}`);
  document.body.dataset.admin = String(session.is_admin);
  route();
  document.dispatchEvent(new Event("jarvis:ready"));
  await refreshHealth();
  clearInterval(state.timer);
  state.timer = setInterval(refreshHealth, 15000);
}
$("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const token = $("#login-token").value;
  try {
    const response = await fetch("/v1/session/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token }), credentials: "same-origin",
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `Sign-in failed (${response.status})`);
    $("#login-token").value = "";
    setText("#login-message", "");
    await enterApp(body);
  } catch (error) { setText("#login-message", error.message); }
});
$("#logout").addEventListener("click", async () => {
  try { await post("/v1/session/logout"); } catch (_) { /* already signed out */ }
  showLogin();
});

async function refreshHealth() {
  try {
    const [, settings] = await Promise.all([api("/health"), api("/v1/settings")]);
    $("#health-dot").className = "dot ok";
    setText("#health-label", "Core online");
    $("#estop-badge").hidden = !settings.emergency_stop_active;
    await refreshDesktop();
    await notifyOnChanges(settings);
  } catch (error) {
    if (error instanceof AuthRequired) return;
    $("#health-dot").className = "dot bad";
    setText("#health-label", "Core unavailable");
  }
}

// ---------------------------------------------------------------- desktop control indicator
const desktop = { grants: [], enabled: false, lastPending: null, lastStop: null };

function renderBanner() {
  const now = Date.now() / 1000;
  const live = desktop.grants.filter((g) => g.expires_at > now);
  $("#desktop-banner").hidden = live.length === 0;
  if (window.jarvisIndicator) window.jarvisIndicator(live.length > 0);
  if (!live.length) return;
  const scopes = [...new Set(live.flatMap((g) => g.scopes))].sort().join(" + ");
  const until = new Date(Math.max(...live.map((g) => g.expires_at)) * 1000).toLocaleTimeString();
  setText("#desktop-banner-detail", `${scopes} until ${until}`);
}
setInterval(renderBanner, 1000);

async function refreshDesktop() {
  const status = await api("/v1/desktop/status");
  desktop.enabled = status.enabled;
  desktop.grants = status.grants;
  desktop.backend = status.backend;
  renderBanner();
}

async function notifyOnChanges(settings) {
  if (!window.jarvisNotify) return;
  if (desktop.lastStop === false && settings.emergency_stop_active) {
    window.jarvisNotify("JARVIS emergency stop", "Emergency stop is active.");
  }
  desktop.lastStop = !!settings.emergency_stop_active;
  const { items } = await api("/v1/tasks?status=awaiting_approval&limit=50");
  if (desktop.lastPending !== null && items.length > desktop.lastPending) {
    window.jarvisNotify("JARVIS needs approval", `${items.length} action(s) are waiting for you.`);
  }
  desktop.lastPending = items.length;
}

async function loadDesktopPanel() {
  await refreshDesktop();
  const adminOnly = ["#desktop-grant", "#desktop-revoke-all", "#desktop-reason", "#desktop-minutes",
    "#desktop-scope-screen", "#desktop-scope-input"];
  adminOnly.forEach((id) => { $(id).disabled = !state.isAdmin || !desktop.enabled; });
  setText("#desktop-state", desktop.enabled ? (desktop.grants.length ? "ACTIVE" : "enabled, idle") : "disabled");
  $("#desktop-state").classList.toggle("danger", desktop.grants.length > 0);
  setText("#desktop-message", !desktop.enabled ? "Desktop control is disabled (JARVIS_DESKTOP_ENABLED=false)."
    : state.isAdmin ? "" : "Sign in with the admin token to grant or revoke access.");
  const b = desktop.backend || {};
  setText("#desktop-backend", desktop.enabled
    ? `Capture: ${b.screenshot || "unavailable"} · input: ${b.input || "unavailable"}${b.input_note ? ` (${b.input_note})` : ""}` : "");
  listOf("#desktop-grants", desktop.grants, (g) => h("li", { class: "item", "data-testid": "desktop-grant-item" },
    h("div", {}, h("strong", {}, g.scopes.join(" + ")),
      h("small", {}, `${g.reason} · granted by ${g.granted_by} · ${g.seconds_remaining}s left`)),
    h("button", { class: "secondary small", disabled: !state.isAdmin, type: "button",
      onclick: guard("#desktop-message", async () => { await del(`/v1/desktop/grants/${g.id}`); await loadDesktopPanel(); }) }, "Revoke")),
    "No active grants.");
}
$("#desktop-grant").addEventListener("click", guard("#desktop-message", async () => {
  const scopes = [];
  if ($("#desktop-scope-screen").checked) scopes.push("screen");
  if ($("#desktop-scope-input").checked) scopes.push("input");
  await post("/v1/desktop/grants", { scopes, minutes: Number($("#desktop-minutes").value),
    reason: $("#desktop-reason").value.trim() });
  setText("#desktop-message", "Access granted.");
  await loadDesktopPanel();
}));
$("#desktop-revoke-all").addEventListener("click", guard("#desktop-message", async () => {
  await del("/v1/desktop/grants");
  setText("#desktop-message", "All grants revoked.");
  await loadDesktopPanel();
}));

// ---------------------------------------------------------------- routing
const SCREENS = ["chat", "tasks", "approvals", "tools", "memory", "workers", "audit", "settings", "emergency"];
const loaders = {
  chat: () => loadConversations(), tasks: () => loadTasks(), approvals: () => loadApprovals(),
  tools: () => loadTools(), memory: () => searchMemory(), workers: () => loadWorkers(),
  audit: () => loadAudit(), settings: () => loadSettings(), emergency: () => Promise.all([loadEmergency(), loadDesktopPanel()]),
};
function route() {
  if ($("#app-view").hidden) return;
  const name = SCREENS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "chat";
  document.querySelectorAll("[data-screen]").forEach((el) => { el.hidden = el.dataset.screen !== name; });
  document.querySelectorAll("[data-nav]").forEach((el) => {
    el.classList.toggle("active", el.dataset.nav === name);
    if (el.dataset.nav === name) el.setAttribute("aria-current", "page"); else el.removeAttribute("aria-current");
  });
  if (name !== "tasks") stopTaskStream();
  Promise.resolve(loaders[name]()).catch(() => {});
}
window.addEventListener("hashchange", route);

// ---------------------------------------------------------------- chat
async function loadConversations(selectId) {
  const { items } = await api("/v1/conversations");
  const select = $("#chat-select");
  select.replaceChildren(...items.map((c) => h("option", { value: c.id }, c.title)));
  if (!items.length) { state.conversation = null; $("#chat-log").replaceChildren(); return; }
  state.conversation = selectId || (items.some((c) => c.id === state.conversation) ? state.conversation : items[0].id);
  select.value = state.conversation;
  await renderChat();
}
async function renderChat() {
  if (!state.conversation) return;
  const conversation = await api(`/v1/conversations/${state.conversation}`);
  const log = $("#chat-log");
  log.replaceChildren(...conversation.messages.map((m) => bubble(m.role === "user" ? "user" : m.kind, m.content)));
  log.scrollTop = log.scrollHeight;
}
const bubble = (kind, content) => h("div", { class: `bubble ${kind}`, "data-kind": kind }, h("small", {}, kind.replace("_", " ")), h("p", {}, content));
$("#chat-select").addEventListener("change", (event) => { state.conversation = event.target.value; renderChat(); });
async function createConversation() {
  const created = await post("/v1/conversations", { title: `Chat ${new Date().toLocaleTimeString()}` });
  await loadConversations(created.id);
}
$("#chat-new").addEventListener("click", guard("#chat-message", createConversation));
$("#chat-form").addEventListener("submit", guard("#chat-message", async (event) => {
  event.preventDefault();
  if (!state.conversation) await createConversation();
  const message = $("#chat-input").value;
  $("#chat-input").value = "";
  setText("#chat-message", "");
  const log = $("#chat-log");
  log.append(bubble("user", message));
  const reply = bubble("model_suggestion", "");
  log.append(reply);
  const response = await api(`/v1/conversations/${state.conversation}/chat/stream`, {
    method: "POST", body: JSON.stringify({ message }), raw: true,
  });
  if (!response.ok) { setText("#chat-message", (await response.json().catch(() => ({}))).detail || "Chat failed"); return; }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let split;
    while ((split = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, split);
      buffer = buffer.slice(split + 2);
      const event_ = /^event: (.+)$/m.exec(block)?.[1];
      const data = JSON.parse(/^data: (.+)$/m.exec(block)?.[1] ?? "{}");
      if (event_ === "token") reply.querySelector("p").textContent += data.text;
      if (event_ === "error") setText("#chat-message", data.detail);
    }
    log.scrollTop = log.scrollHeight;
  }
  if (window.onChatReply) window.onChatReply(reply.querySelector("p").textContent);
}));
$("#ctx-form").addEventListener("submit", guard("#chat-message", async (event) => {
  event.preventDefault();
  if (!state.conversation) { setText("#chat-message", "Create a conversation first."); return; }
  await post(`/v1/conversations/${state.conversation}/messages`, {
    kind: $("#ctx-kind").value, content: $("#ctx-content").value, source: "web-ui",
  });
  $("#ctx-content").value = "";
  await renderChat();
  await inspectContext();
}));
async function inspectContext() {
  if (!state.conversation) return;
  const context = await api(`/v1/conversations/${state.conversation}/context`);
  setText("#ctx-view", `${context.system}\n\n${context.prompt}\n\n[${context.included_message_ids.length} included, ${context.dropped_message_ids.length} dropped, ${context.characters}/${context.max_characters} chars]`);
}
$("#ctx-inspect").addEventListener("click", guard("#chat-message", inspectContext));
$("#ctx-clear").addEventListener("click", guard("#chat-message", async () => {
  if (!state.conversation) return;
  await del(`/v1/conversations/${state.conversation}/messages`);
  await renderChat();
  await inspectContext();
}));

// ---------------------------------------------------------------- tasks
async function loadTasks() {
  const filter = $("#task-filter").value;
  const { items } = await api(`/v1/tasks?limit=30${filter ? `&status=${filter}` : ""}`);
  listOf("#tasks-list", items, (task) => row(task.goal, `${new Date(task.created_at).toLocaleString()} · ${task.note}`, task.status,
    [button("Open", () => openTask(task.id), "secondary small", "task-open")]), "No tasks match.");
}
$("#tasks-reload").addEventListener("click", guard("#task-message", loadTasks));
$("#task-filter").addEventListener("change", guard("#task-message", loadTasks));
$("#task-preview").addEventListener("click", guard("#task-message", async () => {
  const preview = await post("/v1/plans/preview", { goal: $("#task-goal").value });
  const view = $("#task-preview-view");
  view.hidden = false;
  view.textContent = preview.steps.length
    ? preview.steps.map((s, i) => `${i + 1}. ${s.tool_name} [${s.permission_tier}]${preview.requires_approval ? " (approval)" : ""} — ${s.description}`).join("\n")
    : `No plan: ${preview.unsupported_reason || "unsupported goal"}`;
}));
$("#task-form").addEventListener("submit", guard("#task-message", async (event) => {
  event.preventDefault();
  const task = await post("/v1/tasks", { goal: $("#task-goal").value, idempotency_key: crypto.randomUUID() });
  setText("#task-message", `Task ${task.id} accepted.`);
  $("#task-goal").value = "";
  await loadTasks();
  await openTask(task.id);
}));
function stopTaskStream() { if (state.taskStream) { state.taskStream.close(); state.taskStream = null; } }
async function openTask(taskId) {
  stopTaskStream();
  const panel = $("#task-detail");
  panel.hidden = false;
  panel.dataset.taskId = taskId;
  const render = async () => {
    const [task, detail, events] = await Promise.all([
      api(`/v1/tasks/${taskId}`), api(`/v1/tasks/${taskId}/plan`).catch(() => ({ plan: null, steps: [] })), api(`/v1/tasks/${taskId}/events`),
    ]);
    const runtime = Object.fromEntries((detail.steps || []).map((s) => [s.step_id, s]));
    const plan = { steps: (detail.plan?.steps || []).map((s) => ({ ...s, status: runtime[s.id]?.status || "pending" })) };
    setText("#task-detail-title", task.goal);
    setText("#task-detail-status", task.status);
    $("#task-cancel").hidden = ["succeeded", "failed", "cancelled", "expired"].includes(task.status);
    listOf("#task-steps", plan.steps || [], (s) => {
      const evidenceId = runtime[s.id]?.result?.evidence_id;
      return row(`${s.id}: ${s.tool_name}`, s.description, `${s.permission_tier || ""} ${s.status || ""}`.trim(),
        evidenceId ? [button("Evidence", () => { location.hash = "#workers"; openEvidence(evidenceId).catch(() => {}); },
          "secondary small", "step-evidence")] : []);
    }, "No plan steps yet.");
    listOf("#task-events", events.items, (e) => row(e.event_type, new Date(e.created_at).toLocaleTimeString(), `#${e.sequence}`));
  };
  await render();
  state.taskStream = new EventSource(`/v1/tasks/${taskId}/stream`);
  state.taskStream.addEventListener("task", () => render().catch(() => {}));
  state.taskStream.addEventListener("end", () => { render().catch(() => {}); stopTaskStream(); });
  state.taskStream.onerror = () => stopTaskStream();
}
$("#task-cancel").addEventListener("click", guard("#task-message", async () => {
  await post(`/v1/tasks/${$("#task-detail").dataset.taskId}/cancel`);
  await openTask($("#task-detail").dataset.taskId);
  await loadTasks();
}));

// ---------------------------------------------------------------- approvals
async function loadApprovals() {
  setText("#approvals-note", state.isAdmin ? "" : "Sign in with the admin token to approve or reject. You can still inspect pending actions.");
  const { items } = await api("/v1/tasks?status=awaiting_approval&limit=50");
  const pendings = await Promise.all(items.map((t) => api(`/v1/tasks/${t.id}/pending-approval`).then((p) => ({ task: t, pending: p })).catch(() => null)));
  listOf("#approvals-list", pendings.filter(Boolean), ({ task, pending }) => {
    const args = JSON.stringify(pending.action.arguments);
    const decide = (verb) => guard("#approvals-note", async () => {
      await post(`/v1/tasks/${task.id}/steps/${pending.step_id}/${verb}`, { reason: `${verb} via dashboard` });
      await loadApprovals();
      await refreshHealth();
    });
    return h("li", { class: "item", "data-testid": "approval-item" },
      h("div", {}, h("strong", {}, `${pending.action.tool_name} — ${task.goal}`),
        h("small", {}, `arguments: ${args}`), h("small", {}, `tier ${pending.action.tier} · step ${pending.step_id}`)),
      h("div", { class: "row" },
        state.isAdmin ? button("Approve", decide("approve"), "small", "approve") : null,
        state.isAdmin ? button("Reject", decide("reject"), "secondary small", "reject") : null));
  }, "Nothing is waiting for approval.");
}
$("#approvals-reload").addEventListener("click", guard("#approvals-note", loadApprovals));

// ---------------------------------------------------------------- tools, workers, audit, settings
async function loadTools() {
  const { tools } = await api("/v1/tools");
  listOf("#tools-list", tools, (t) => row(t.name, `${t.description} · ${t.permission_tier}`, t.read_only ? "READ ONLY" : "WRITE"));
}
async function loadWorkers() {
  const data = await api("/v1/workers");
  const items = [{ title: `embedded: ${data.embedded.worker_id}`, detail: data.embedded.enabled ? "enabled" : "disabled in configuration", pill: data.embedded.running ? "running" : "stopped" },
    ...data.leased.map((w) => ({ title: w.worker_id, detail: `${w.tasks} active task(s) · lease until ${w.lease_expires_at}`, pill: w.lease_active ? "lease active" : "lease expired" }))];
  if (data.emergency_stop) items.push({ title: "Emergency stop", detail: "Workers are refused new claims and heartbeats.", pill: "STOPPED" });
  listOf("#workers-list", items, (w) => row(w.title, w.detail, w.pill));
  await loadEvidence();
}
$("#workers-reload").addEventListener("click", guard("#workers-list", loadWorkers));
async function loadEvidence() {
  const { items } = await api("/v1/evidence?limit=30");
  listOf("#evidence-list", items, (e) => row(e.summary || e.kind || e.id,
    `${new Date(e.created_at * 1000).toLocaleString()} · ${e.files} file(s) · ${e.id}`, e.kind,
    [button("Open", () => openEvidence(e.id).catch(() => {}), "secondary small", "evidence-open")]), "No evidence yet.");
}
async function openEvidence(id) {
  const manifest = await api(`/v1/evidence/${encodeURIComponent(id)}`);
  $("#evidence-detail").hidden = false;
  setText("#evidence-title", manifest.metadata.summary || manifest.metadata.kind || manifest.id);
  setText("#evidence-verified", manifest.verified ? "VERIFIED — hashes match" : "NOT VERIFIED — modified after sealing");
  $("#evidence-verified").classList.toggle("danger", !manifest.verified);
  const url = (name) => `/v1/evidence/${encodeURIComponent(id)}/files/${name.split("/").map(encodeURIComponent).join("/")}`;
  listOf("#evidence-files", manifest.files, (f) => h("li", { class: "item" },
    h("div", {}, h("a", { href: url(f.name), target: "_blank", rel: "noopener noreferrer" }, f.name),
      h("small", {}, `${f.size} bytes · sha256 ${f.sha256.slice(0, 16)}…`))), "No files.");
  const shot = $("#evidence-shot");
  const hasShot = manifest.files.some((f) => f.name === "screenshot.png");
  shot.hidden = !hasShot;
  if (hasShot) shot.src = url("screenshot.png"); else shot.removeAttribute("src");
}
$("#evidence-reload").addEventListener("click", guard("#evidence-list", loadEvidence));
async function loadAudit() {
  const type = $("#audit-type").value.trim();
  const { items } = await api(`/v1/audit/events?limit=50${type ? `&event_type=${encodeURIComponent(type)}` : ""}`);
  listOf("#audit-list", items, (e) => row(`${e.event_type} — ${e.subject}`, `${e.actor} · ${new Date(e.created_at).toLocaleString()}`, `#${e.sequence}`));
}
$("#audit-reload").addEventListener("click", guard("#audit-verify-result", loadAudit));
$("#audit-verify").addEventListener("click", guard("#audit-verify-result", async () => {
  const result = await api("/v1/audit/verify");
  setText("#audit-verify-result", result.valid ? `Chain valid (${result.events_checked} events).` : `CHAIN BROKEN: ${result.reason}`);
}));
async function loadSettings() {
  const s = await api("/v1/settings");
  const entries = [
    ["environment", s.environment], ["planner", s.planner], ["embedded worker", s.embedded_worker], ["model", s.model],
    ["rate limit", `${s.rate_limit.requests} per ${s.rate_limit.window_seconds}s`],
    ["body limits", `${s.limits.json_body_bytes} B json / ${s.limits.audio_body_bytes} B audio`],
    ["memory ttl (session/standard/long)", `${s.memory.session_ttl_seconds}/${s.memory.standard_ttl_seconds}/${s.memory.long_term_ttl_seconds}`],
    ["memory encryption key", s.memory.encryption_configured ? "configured" : "not configured"],
    ["semantic retrieval", s.memory.semantic_retrieval ? "enabled" : "disabled"],
    ["session idle/absolute", `${s.session.idle_seconds}s / ${s.session.absolute_seconds}s`],
    ["secure cookie", s.session.secure_cookie], ["emergency stop", s.emergency_stop_active ? "ACTIVE" : "inactive"],
  ];
  listOf("#settings-list", entries, ([k, v]) => row(k, String(v)));
  try {
    const model = await api("/v1/models/health");
    $("#settings-list").append(row("model provider", model.reachable ? `reachable · model ${model.model_installed ? "installed" : "NOT installed"}` : "unreachable", model.provider));
  } catch (error) { if (error instanceof AuthRequired) throw error; }
}

// ---------------------------------------------------------------- memory
async function searchMemory() {
  const query = encodeURIComponent($("#memory-query").value);
  const { items } = await api(`/v1/memory?q=${query}&limit=20`);
  listOf("#memory-results", items, (m) => {
    const actions = [button("Delete", guard("#memory-message", async () => {
      await del(`/v1/memory/${m.id}`);
      const proof = await api(`/v1/memory/${m.id}/verify-deleted`);
      setText("#memory-message", proof.clean ? `Memory ${m.id} deleted from store, index and cache.` : `Memory ${m.id} still present somewhere!`);
      await searchMemory();
    }), "secondary small", "memory-delete")];
    if (m.sensitive && state.isAdmin) actions.unshift(button("Reveal", guard("#memory-message", async () => {
      const revealed = await api(`/v1/memory/${m.id}/reveal`);
      setText("#memory-message", `Memory ${m.id}: ${revealed.content}`);
    }), "secondary small", "memory-reveal"));
    return row(m.content, `${m.kind} · ${m.source} · expires ${m.expires_at || "never"}${m.sensitive ? " · encrypted" : ""}`, m.retention, actions);
  }, "No matching memories.");
}
$("#memory-search-form").addEventListener("submit", guard("#memory-message", (event) => { event.preventDefault(); return searchMemory(); }));
$("#memory-form").addEventListener("submit", guard("#memory-message", async (event) => {
  event.preventDefault();
  const saved = await post("/v1/memory", {
    content: $("#memory-content").value, kind: "episodic", source: "web-ui",
    retention: $("#memory-retention").value, sensitive: $("#memory-sensitive").checked,
  });
  $("#memory-content").value = "";
  $("#memory-sensitive").checked = false;  // never carry "sensitive" over to the next note
  setText("#memory-message", `Saved memory ${saved.id}${saved.sensitive ? " (encrypted)" : ""}.`);
  await searchMemory();
}));

// ---------------------------------------------------------------- emergency stop
async function loadEmergency() {
  const disabled = !state.isAdmin;
  ["#estop-on", "#estop-off", "#estop-reason"].forEach((id) => { $(id).disabled = disabled; });
  if (disabled) {
    const s = await api("/v1/settings");
    setText("#estop-state", s.emergency_stop_active ? "ACTIVE" : "inactive");
    setText("#estop-message", "Sign in with the admin token to change the emergency stop.");
    return;
  }
  const status = await api("/v1/emergency-stop");
  setText("#estop-state", status.active ? "ACTIVE" : "inactive");
  $("#estop-state").classList.toggle("danger", status.active);
}
$("#estop-on").addEventListener("click", guard("#estop-message", async () => {
  const reason = $("#estop-reason").value.trim();
  await post("/v1/emergency-stop", reason ? { reason } : {});
  setText("#estop-message", "Emergency stop activated.");
  await loadEmergency();
  await refreshHealth();
}));
$("#estop-off").addEventListener("click", guard("#estop-message", async () => {
  const reason = $("#estop-reason").value.trim();
  await del("/v1/emergency-stop", reason ? { reason } : undefined);
  setText("#estop-message", "Emergency stop released.");
  await loadEmergency();
  await refreshHealth();
}));

// ---------------------------------------------------------------- boot
(async function boot() {
  try {
    const response = await fetch("/v1/session", { credentials: "same-origin" });
    if (!response.ok) return showLogin();
    await enterApp(await response.json());
  } catch (_) { showLogin(); }
})();
