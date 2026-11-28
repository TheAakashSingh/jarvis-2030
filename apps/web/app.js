const $ = (selector) => document.querySelector(selector);
const text = (element, value) => { element.textContent = value ?? ""; };
let authPromptPromise;
const api = async (path, options = {}, retry = true) => {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  const token = sessionStorage.getItem("jarvis_api_token");
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(path, { ...options, headers });
  if (response.status === 401 && retry) {
    if (!authPromptPromise) {
      authPromptPromise = Promise.resolve(window.prompt("Enter your JARVIS API token (stored for this tab only):"))
        .then((value) => {
          if (value) sessionStorage.setItem("jarvis_api_token", value);
          return value;
        })
        .finally(() => { authPromptPromise = null; });
    }
    const entered = await authPromptPromise;
    if (entered) return api(path, options, false);
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
  return body;
};
const makeItem = (title, detail, status) => {
  const item = document.createElement("li");
  item.className = "item";
  const content = document.createElement("div");
  const heading = document.createElement("strong");
  heading.textContent = title;
  const description = document.createElement("small");
  description.textContent = detail || "";
  content.append(heading, description);
  item.append(content);
  if (status) {
    const pill = document.createElement("span");
    pill.className = "pill";
    pill.textContent = status;
    item.append(pill);
  }
  return item;
};
async function refreshStatus() {
  const [health, system, tools, tasks] = await Promise.all([
    api("/health"), api("/v1/system"), api("/v1/tools"), api("/v1/tasks?limit=10"),
  ]);
  $("#health-dot").className = "dot ok";
  text($("#health-label"), "Core API online");
  text($("#api-status"), health.status);
  text($("#execution-mode"), system.execution);
  text($("#tool-count"), tools.tools.length);
  text($("#task-count"), tasks.count);
  const toolList = $("#tools-list");
  toolList.replaceChildren();
  tools.tools.forEach((tool) => toolList.append(makeItem(
    tool.name, `${tool.description} · ${tool.permission_tier}`,
    tool.read_only ? "READ ONLY" : "WRITE",
  )));
  const taskList = $("#tasks-list");
  taskList.replaceChildren();
  if (!tasks.items.length) taskList.append(makeItem("No tasks yet", "Submit a task to begin.", ""));
  tasks.items.forEach((task) => taskList.append(makeItem(
    task.goal, `Created ${new Date(task.created_at).toLocaleString()} · ${task.note}`, task.status,
  )));
}
async function refresh() {
  try { await refreshStatus(); }
  catch (error) {
    $("#health-dot").className = "dot bad";
    text($("#health-label"), "Core API unavailable");
    text($("#api-status"), "offline");
    console.error(error);
  }
}
$("#refresh").addEventListener("click", refresh);
$("#refresh-tasks").addEventListener("click", refresh);
$("#task-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const message = $("#task-message");
  try {
    const constraints = $("#task-constraints").value.split(",").map((x) => x.trim()).filter(Boolean);
    const task = await api("/v1/tasks", {
      method: "POST",
      body: JSON.stringify({ goal: $("#task-goal").value, constraints, idempotency_key: crypto.randomUUID() }),
    });
    text(message, `Task ${task.id} accepted for planning. Workers are not dispatched yet.`);
    $("#task-goal").value = "";
    await refresh();
  } catch (error) { text(message, error.message); }
});
$("#memory-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/v1/memory", {
      method: "POST",
      body: JSON.stringify({ content: $("#memory-content").value, kind: "episodic", source: "web-ui" }),
    });
    $("#memory-content").value = "";
    await searchMemory();
  } catch (error) { $("#memory-results").textContent = error.message; }
});
async function searchMemory() {
  try {
    const query = encodeURIComponent($("#memory-query").value);
    const result = await api(`/v1/memory?q=${query}&limit=20`);
    const list = $("#memory-results");
    list.replaceChildren();
    if (!result.items.length) list.append(makeItem("No matches", "Try a different query.", ""));
    result.items.forEach((item) => list.append(makeItem(
      item.content, `${item.kind} · source: ${item.source} · ${item.created_at}`, item.retention,
    )));
  } catch (error) { $("#memory-results").textContent = error.message; }
}
$("#memory-search-form").addEventListener("submit", (event) => { event.preventDefault(); searchMemory(); });
refresh();
