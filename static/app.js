const COLUMNS = [
  { id: "backlog", title: "Backlog", color: "#64748b" },
  { id: "todo", title: "To do", color: "#38bdf8" },
  { id: "in_progress", title: "In progress", color: "#818cf8" },
  { id: "waiting_approval", title: "Waiting for approval", color: "#f59e0b" },
  { id: "review", title: "In review", color: "#34d399" },
  { id: "done", title: "Done", color: "#10b981" },
];

const ROLE_LABELS = {
  architect: "Architect",
  developer: "Developer",
  reviewer: "Code reviewer",
  seo: "SEO specialist",
  marketer: "Marketer",
  web_designer: "Web designer",
  qa: "QA / tester",
  copywriter: "Copywriter",
};

const state = {
  projects: [],
  agents: [],
  skills: [],
  tasks: [],
  activeProjectId: localStorage.getItem("aicc_project_id") || "",
  engineFilter: "all",
  activeTaskId: null,
  activeTaskDetail: null,
  liveStreams: {},
  diagnostics: null,
  bootstrapSettings: {},
  engineCatalog: [],
  lanUrls: [],
  ws: null,
  setupLocked: false,

  // Draft UI states for modals
  newTaskWorkDirs: [],
  newTaskSkillIds: [],
  agentFormSkillIds: [],
  agentFormWorkDirs: [],
};

function getRoleLabel(role) {
  return (ROLE_LABELS[role] ? tr(ROLE_LABELS[role]) : role) || tr("Specialist");
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderMarkdownLite(text) {
  if (!text) return "";
  const parts = String(text).split(/(```[\s\S]*?```)/g);
  return parts
    .map((part) => {
      if (part.startsWith("```") && part.endsWith("```")) {
        const lines = part.slice(3, -3).split("\n");
        const firstLine = lines[0].trim();
        const code =
          lines.length > 1 && /^[a-zA-Z0-9_+-]+$/.test(firstLine)
            ? lines.slice(1).join("\n")
            : lines.join("\n");
        return `<pre><code>${escapeHtml(code)}</code></pre>`;
      }
      let html = escapeHtml(part);
      html = html.replace(/`([^`\n]+)`/g, "<code>$1</code>");
      html = html.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
      html = html.replace(/\n/g, "<br/>");
      return html;
    })
    .join("");
}

async function api(path, options = {}) {
  const timeoutMs = options.timeoutMs == null ? 20000 : options.timeoutMs;
  const requestOptions = { ...options };
  delete requestOptions.timeoutMs;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const opts = {
    ...requestOptions,
    signal: controller.signal,
    headers: {
      "Content-Type": "application/json",
      "X-AICC-Lang": document.documentElement.dataset.lang || "en",
      ...(requestOptions.headers || {}),
    },
  };
  let resp;
  try {
    resp = await fetch(path, opts);
  } catch (err) {
    const error = new Error(tr("The server did not respond."));
    error.timedOut = Boolean(err && err.name === "AbortError");
    throw error;
  } finally {
    clearTimeout(timer);
  }
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    let code = "";
    let path = "";
    try {
      const err = await resp.json();
      if (err && typeof err.detail === "object" && err.detail) {
        detail = err.detail.message || detail;
        code = err.detail.code || "";
        path = err.detail.path || "";
      } else {
        detail = err.detail || err.error || detail;
      }
    } catch (_) {}
    const error = new Error(detail);
    error.code = code;
    error.path = path;
    throw error;
  }
  return resp.json();
}

const UI_LANGS = ["en", "uk", "ru", "es", "pt"];

function browserInterfaceLang() {
  const list = navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || "en"];
  for (const item of list) {
    let code = String(item || "").toLowerCase().split("-")[0];
    if (code === "ua") code = "uk";
    if (UI_LANGS.includes(code)) return code;
  }
  return "en";
}

async function loadInterfaceLanguage() {
  try {
    window.AICC_I18N = await api("/api/i18n");
  } catch (_) {
    window.AICC_I18N = { messages: {}, skills: {}, agents: {} };
  }
  applyI18n();
  document.documentElement.classList.add("i18n-ready");
}

async function applyInterfaceLanguage(choice) {
  const picked = UI_LANGS.includes(choice) ? choice : "auto";
  try {
    if (picked === "auto") localStorage.removeItem("aicc.lang");
    else localStorage.setItem("aicc.lang", picked);
  } catch (_) {}
  const lang = picked === "auto" ? browserInterfaceLang() : picked;
  document.documentElement.lang = lang;
  document.documentElement.dataset.lang = lang;
  document.documentElement.dataset.langChoice = picked;
  const select = document.getElementById("setUiLanguage");
  if (select && select.value !== picked) select.value = picked;
  await loadInterfaceLanguage();
  renderProjects();
  renderEngineChrome();
  populateAgentDropdowns();
  renderBoard();
  if (document.getElementById("newTaskModal")?.classList.contains("open")) renderNewTaskFoldersAndSkills();
  if (document.getElementById("skillsModal")?.classList.contains("open")) renderSkillsList();
  if (document.getElementById("agentsModal")?.classList.contains("open")) renderAgentsList();
  if (state.activeTaskId) {
    syncDrawerHeader();
    renderChatFeed();
    renderApprovalBanner();
  }
  if (remoteAccessData) applyRemoteAccessUi(remoteAccessData);
  if (document.getElementById("setupModal")?.classList.contains("open")) {
    renderSetupForm(state.diagnostics || {});
  }
}

async function initApp() {
  await loadInterfaceLanguage();
  if (location.search.includes("token=")) {
    history.replaceState({}, document.title, location.pathname);
  }
  let data;
  try {
    data = await api("/api/bootstrap");
  } catch (err) {
    const list = document.getElementById("engineStatusList");
    if (list) list.textContent = tr("No response from the server.");
    return;
  }
  state.projects = data.projects || [];
  state.agents = data.agents || [];
  state.skills = data.skills || [];
  state.bootstrapSettings = data.settings || {};
  state.engineCatalog = data.engine_catalog || [];
  state.lanUrls = data.lan_urls || [];

  if (!state.activeProjectId || !state.projects.some((p) => p.id === state.activeProjectId)) {
    state.activeProjectId = state.projects[0]?.id || "";
  }

  renderProjects();
  renderEngineChrome();
  populateAgentDropdowns();
  try {
    await loadTasks();
  } catch (err) {
    showBoardError(err);
  }
  refreshDiagnostics();
  connectWebSocket();
  refreshInbox();
  refreshUpdateStatus();
  if (!state.bootstrapSettings.setup_complete) {
    await openSetupWizard(true);
  }

  document.getElementById("composerInput").addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      sendAndRunTask();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeTaskDrawer();
      document.querySelectorAll(".modal-backdrop.open").forEach((m) => {
        if (m.id === "setupModal" && state.setupLocked) return;
        m.classList.remove("open");
      });
    }
  });
}

function connectWebSocket() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws`);
  state.ws = ws;
  const ind = document.getElementById("wsIndicator");

  ws.onopen = () => {
    ind.textContent = tr("● Online");
    ind.style.color = "var(--success)";
    if (state.updatesLoaded) refreshUpdateStatus();
    state.updatesLoaded = true;
  };

  ws.onclose = () => {
    ind.textContent = tr("○ Reconnecting...");
    ind.style.color = "var(--warn)";
    setTimeout(connectWebSocket, 2500);
  };

  ws.onmessage = (ev) => {
    try {
      const packet = JSON.parse(ev.data);
      handleWsEvent(packet.type, packet.data || {});
    } catch (_) {}
  };
}

function ensureLiveStream(taskId) {
  if (!state.liveStreams[taskId]) {
    state.liveStreams[taskId] = { text: "", reasoning: "", tools: [], status: "" };
  }
  return state.liveStreams[taskId];
}

function handleWsEvent(type, data) {
  if (type === "task_created") {
    if (data.task && data.task.project_id === state.activeProjectId) {
      const idx = state.tasks.findIndex((t) => t.id === data.task.id);
      if (idx === -1) state.tasks.push(data.task);
      renderBoard();
    }
  } else if (type === "task_updated") {
    const t = data.task;
    if (!t) return;
    const idx = state.tasks.findIndex((x) => x.id === t.id);
    if (idx >= 0) state.tasks[idx] = t;
    else if (t.project_id === state.activeProjectId) state.tasks.push(t);
    renderBoard();
    if (t.status === "paused" || t.status === "review") {
      notifyWaiting(tr("Waiting for me"), t.title || "");
    }
    refreshInbox();
    if (state.activeTaskId === t.id && state.activeTaskDetail) {
      state.activeTaskDetail.task = t;
      syncDrawerHeader();
    }
  } else if (type === "task_deleted") {
    state.tasks = state.tasks.filter((t) => t.id !== data.task_id);
    renderBoard();
    if (state.activeTaskId === data.task_id) closeTaskDrawer();
  } else if (type === "message_added") {
    if (state.activeTaskId === data.task_id && state.activeTaskDetail) {
      const exists = state.activeTaskDetail.messages.some((m) => m.id === data.message.id);
      if (!exists) state.activeTaskDetail.messages.push(data.message);
      if (data.message.sender_type === "agent" || data.message.sender_type === "error") {
        delete state.liveStreams[data.task_id];
      }
      renderChatFeed();
    }
  } else if (type === "run_status") {
    const ls = ensureLiveStream(data.task_id);
    ls.status = data.detail || "";
    if (state.activeTaskId === data.task_id) renderChatFeed();
  } else if (type === "run_reasoning_chunk") {
    const ls = ensureLiveStream(data.task_id);
    ls.reasoning += data.delta || "";
    if (state.activeTaskId === data.task_id) renderChatFeed();
  } else if (type === "run_stream_chunk") {
    const ls = ensureLiveStream(data.task_id);
    ls.text += data.delta || "";
    if (state.activeTaskId === data.task_id) renderChatFeed();
  } else if (type === "run_tool_call") {
    const ls = ensureLiveStream(data.task_id);
    ls.tools.push(`⚙ ${data.tool}(${JSON.stringify(data.arguments || {}).slice(0, 110)})`);
    if (state.activeTaskId === data.task_id) renderChatFeed();
  } else if (type === "approval_requested") {
    notifyWaiting(tr("Waiting for me"), data.approval?.summary || tr("Approval"));
    refreshInbox();
    if (state.activeTaskId === data.task_id && state.activeTaskDetail) {
      state.activeTaskDetail.approvals.unshift(data.approval);
      renderApprovalBanner();
    }
  } else if (type === "approval_resolved") {
    refreshInbox();
    if (state.activeTaskId === data.task_id && state.activeTaskDetail) {
      const idx = state.activeTaskDetail.approvals.findIndex((a) => a.id === data.approval.id);
      if (idx >= 0) state.activeTaskDetail.approvals[idx] = data.approval;
      renderApprovalBanner();
    }
  } else if (type === "run_finished") {
    if (data && data.ok === false) notifyWaiting(tr("Waiting for me"), data.error || tr("Error"));
    refreshInbox();
    delete state.liveStreams[data.task_id];
    if (state.activeTaskId === data.task_id && state.activeTaskDetail) {
      state.activeTaskDetail.is_running = false;
      syncDrawerHeader();
      renderChatFeed();
    }
  } else if (type === "update_status") {
    renderUpdateStatus(data);
  }
}

const FALLBACK_ENGINE_CATALOG = [
  { id: "antigravity", label: "Antigravity", hint: "agy CLI. Architect and developer." },
  { id: "cursor", label: "Cursor", hint: "cursor-agent, and opening the project in the IDE." },
  { id: "qwen", label: "Qwen, local", hint: "PolyStrata, LM Studio, or Ollama. If the server is already running, you can pick models below." },
  { id: "claude", label: "Claude Code", hint: "CLI claude." },
  { id: "codex", label: "Codex", hint: "CLI codex." },
];

function activeEngineCatalog() {
  return state.engineCatalog && state.engineCatalog.length ? state.engineCatalog : FALLBACK_ENGINE_CATALOG;
}

const ENGINE_MARK = {
  antigravity: "✦",
  cursor: "⌘",
  qwen: "◈",
  openai_api: "🔌",
  claude: "✱",
  codex: "◎",
  custom_cli: "⌨",
};

function isEngineEnabled(engineId) {
  if (engineId === "openai_api" || engineId === "custom_cli") return true;
  if (!state.bootstrapSettings.setup_complete) return true;
  return (state.bootstrapSettings.enabled_engines || []).includes(engineId);
}

function engineStatusText(engineId, diag) {
  const row = (diag && diag[engineId]) || {};
  if (engineId === "antigravity") {
    return row.available ? (row.ls_connected ? "LS + CLI" : tr("agy ready")) : tr("not found");
  }
  if (engineId === "qwen") {
    if (row.available) return row.recommended || tr("online");
    if (row.error_kind === "timeout") return tr("not running");
    return tr("server off");
  }
  if (engineId === "openai_api") {
    return "OpenAI / FreeLLMAPI";
  }
  if (engineId === "custom_cli") {
    return "CLI";
  }
  return row.available ? tr("CLI ready") : tr("not found");
}

function renderEngineChrome() {
  const catalog = activeEngineCatalog();
  const list = document.getElementById("engineStatusList");
  if (list) {
    list.innerHTML = "";
    catalog.forEach((engine) => {
      if (!isEngineEnabled(engine.id)) return;
      const row = document.createElement("div");
      row.className = "engine-row";
      row.innerHTML = `
        <div class="engine-status-left">
          <span class="status-dot" id="dot-${engine.id}"></span>
          <span>${escapeHtml(tr(engine.label))}</span>
        </div>
        <span class="engine-meta" id="meta-${engine.id}">${tr("checking...")}</span>
      `;
      list.appendChild(row);
    });
  }

  const pills = document.getElementById("engineFilters");
  if (pills) {
    const current = state.engineFilter || "all";
    pills.innerHTML = "";
    const addPill = (id, label) => {
      const span = document.createElement("span");
      span.className = "pill" + (current === id ? " active" : "");
      span.dataset.engine = id;
      span.textContent = label;
      span.onclick = () => setEngineFilter(id);
      pills.appendChild(span);
    };
    addPill("all", tr("All agents"));
    catalog.forEach((engine) => {
      if (!isEngineEnabled(engine.id)) return;
      const mark = ENGINE_MARK[engine.id] || "•";
      addPill(engine.id, `${mark} ${tr(engine.label)}`);
    });
    if (current !== "all" && !isEngineEnabled(current)) {
      setEngineFilter("all");
    }
  }

  const sel = document.getElementById("newAgentEngine");
  if (sel) {
    const prev = sel.value;
    sel.innerHTML = "";
    catalog.forEach((engine) => {
      if (!isEngineEnabled(engine.id) && engine.id !== prev) return;
      const opt = document.createElement("option");
      opt.value = engine.id;
      opt.textContent = tr(engine.label);
      sel.appendChild(opt);
    });
    if (prev && [...sel.options].some((opt) => opt.value === prev)) sel.value = prev;
    else if (!sel.value && sel.options.length) sel.selectedIndex = 0;
  }

  if (state.diagnostics) applyEngineDiagnostics(state.diagnostics);
}

function applyEngineDiagnostics(d) {
  activeEngineCatalog().forEach((engine) => {
    const dot = document.getElementById(`dot-${engine.id}`);
    const meta = document.getElementById(`meta-${engine.id}`);
    if (!dot || !meta) return;
    const row = d[engine.id] || {};
    const label = engineStatusText(engine.id, d);
    dot.className = "status-dot " + (row.available ? "online" : "offline");
    meta.textContent = label;
    meta.title = engine.id === "qwen" && row.error ? row.error : label;
  });

  const sel = document.getElementById("detectedQwenModels");
  if (!sel) return;
  const allowed = state.bootstrapSettings.enabled_qwen_models || [];
  const models = (d.qwen?.models || []).filter((name) => !allowed.length || allowed.includes(name));
  sel.innerHTML = `<option value="">${tr("Pick from the server...")}</option>`;
  models.forEach((name) => {
    const opt = document.createElement("option");
    opt.value = name;
    opt.textContent = name;
    sel.appendChild(opt);
  });
}

function markEnginesUnresponsive() {
  const text = tr("No response from the server.");
  activeEngineCatalog().forEach((engine) => {
    const dot = document.getElementById(`dot-${engine.id}`);
    const meta = document.getElementById(`meta-${engine.id}`);
    if (!dot || !meta) return;
    dot.className = "status-dot offline";
    meta.textContent = text;
    meta.title = text;
  });
}

function markEnginesStillChecking() {
  if (state.diagnostics) return;
  const text = tr("checking...");
  activeEngineCatalog().forEach((engine) => {
    const dot = document.getElementById(`dot-${engine.id}`);
    const meta = document.getElementById(`meta-${engine.id}`);
    if (!dot || !meta) return;
    dot.className = "status-dot";
    meta.textContent = text;
    meta.title = text;
  });
}

async function refreshDiagnostics() {
  try {
    const d = await api("/api/diagnostics", { timeoutMs: 8000 });
    state.diagnostics = d;
    applyEngineDiagnostics(d);
  } catch (err) {
    if (err && err.timedOut) {
      markEnginesStillChecking();
      return;
    }
    markEnginesUnresponsive();
  }
}

function engineLabel(engineId) {
  const item = activeEngineCatalog().find((engine) => engine.id === engineId);
  const mark = ENGINE_MARK[engineId] || "•";
  return `${mark} ${item ? tr(item.label) : engineId}`;
}

function renderProjects() {
  const list = document.getElementById("projectList");
  list.innerHTML = "";
  state.projects.forEach((p) => {
    const div = document.createElement("div");
    div.className = "project-item" + (p.id === state.activeProjectId ? " active" : "");
    div.onclick = () => selectProject(p.id);
    if (p.folder_missing) div.classList.add("folder-missing");
    div.innerHTML = `
      <span class="project-dot" style="background:${escapeHtml(p.color || "#6366f1")}"></span>
      <span class="project-name" title="${escapeHtml(p.path)}">${escapeHtml(p.name)}</span>
      ${p.folder_missing ? `<span class="missing-flag" title="${tr("Folder missing")}">⚠</span>` : ""}
      <span class="badge-count">${p.task_count || 0}</span>
    `;
    list.appendChild(div);
  });

  const active = state.projects.find((p) => p.id === state.activeProjectId);
  document.getElementById("activeProjectName").textContent = active ? active.name : tr("No project selected");
  const pathEl = document.getElementById("activeProjectPath");
  if (active && active.folder_missing) {
    pathEl.innerHTML = `<span class="missing-flag">⚠ ${escapeHtml(tr("Folder missing"))}</span> ${escapeHtml(active.path)} <button type="button" class="btn btn-sm" onclick="openGitModal()">${escapeHtml(tr("Choose another folder"))}</button>`;
  } else {
    pathEl.textContent = active ? active.path : "";
  }
  if (active && !active.folder_missing) {
    const label = document.createElement("label");
    label.className = "guide-toggle";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = Boolean(active.publish_guides);
    box.onchange = () => toggleProjectGuides(active.id, box.checked);
    label.appendChild(box);
    label.appendChild(document.createTextNode(" " + tr("Write skill files into this project")));
    pathEl.appendChild(document.createElement("br"));
    pathEl.appendChild(label);
    const trees = document.createElement("label");
    trees.className = "guide-toggle";
    const treeBox = document.createElement("input");
    treeBox.type = "checkbox";
    treeBox.checked = Boolean(active.use_worktrees);
    treeBox.onchange = () => toggleProjectWorktrees(active.id, treeBox.checked);
    trees.appendChild(treeBox);
    trees.appendChild(document.createTextNode(" " + tr("Give each run its own git worktree")));
    pathEl.appendChild(document.createElement("br"));
    pathEl.appendChild(trees);
  }
}

async function toggleProjectWorktrees(projectId, enabled) {
  const updated = await api(`/api/projects/${projectId}`, {
    method: "PATCH",
    body: JSON.stringify({ use_worktrees: enabled }),
  });
  const idx = state.projects.findIndex((item) => item.id === projectId);
  if (idx >= 0) state.projects[idx] = updated;
  renderProjects();
}

async function toggleProjectGuides(projectId, enabled) {
  const updated = await api(`/api/projects/${projectId}`, {
    method: "PATCH",
    body: JSON.stringify({ publish_guides: enabled }),
  });
  const idx = state.projects.findIndex((item) => item.id === projectId);
  if (idx >= 0) state.projects[idx] = updated;
  renderProjects();
}

function showBoardError(err) {
  const board = document.getElementById("boardContainer");
  if (!board) return;
  board.innerHTML = "";
  const banner = document.createElement("div");
  banner.className = "update-banner";
  banner.textContent = tr("Could not load the board: {error}").replace("{error}", err && err.message ? err.message : tr("The server did not respond."));
  board.appendChild(banner);
}

async function selectProject(projectId) {
  state.activeProjectId = projectId;
  localStorage.setItem("aicc_project_id", projectId);
  toggleMobileSidebar(false);
  renderProjects();
  try {
    await loadTasks();
  } catch (err) {
    showBoardError(err);
  }
}

function populateAgentDropdowns() {
  const ids = ["newTaskAgent", "drawerAgent", "handoffTargetAgent"];
  ids.forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    const keepId = id === "drawerAgent" ? el.value : "";
    el.innerHTML = "";
    state.agents.forEach((raw) => {
      const a = viewAgent(raw);
      if (!isEngineEnabled(a.engine) && a.id !== keepId) return;
      const opt = document.createElement("option");
      opt.value = a.id;
      opt.textContent = `${a.name} [${getRoleLabel(a.role)}]`;
      el.appendChild(opt);
    });
    if (keepId && [...el.options].some((opt) => opt.value === keepId)) {
      el.value = keepId;
    }
  });
}

async function loadTasks() {
  if (!state.activeProjectId) {
    state.tasks = [];
    renderBoard();
    return;
  }
  state.tasks = await api(`/api/tasks?project_id=${encodeURIComponent(state.activeProjectId)}`);
  renderBoard();
}

function getAgentById(agentId) {
  return state.agents.find((a) => a.id === agentId) || null;
}

function setEngineFilter(engine) {
  state.engineFilter = engine;
  document.querySelectorAll("#engineFilters .pill").forEach((el) => {
    el.classList.toggle("active", el.dataset.engine === engine);
  });
  renderBoard();
}

function renderBoard() {
  const board = document.getElementById("boardContainer");
  board.innerHTML = "";
  const active = state.projects.find((p) => p.id === state.activeProjectId);
  if (active && active.folder_missing) {
    const banner = document.createElement("div");
    banner.className = "update-banner";
    banner.innerHTML = `<span>⚠ ${escapeHtml(tr("The project folder is missing. Pick the folder it moved to."))}</span><button type="button" class="btn btn-sm btn-primary" onclick="openGitModal()">${escapeHtml(tr("Choose another folder"))}</button>`;
    board.appendChild(banner);
  }

  const filtered = state.tasks.filter((t) => {
    const ag = getAgentById(t.agent_id);
    if (ag && !isEngineEnabled(ag.engine)) return false;
    if (state.engineFilter === "all") return true;
    return ag && ag.engine === state.engineFilter;
  });

  COLUMNS.forEach((col) => {
    const colTasks = filtered.filter(
      (t) => t.status === col.id || (col.id === "in_progress" && (t.status === "paused" || t.status === "queued"))
    );
    const colEl = document.createElement("div");
    colEl.className = "kanban-col";
    colEl.ondragover = (e) => {
      e.preventDefault();
      colEl.classList.add("drag-over");
    };
    colEl.ondragleave = () => colEl.classList.remove("drag-over");
    colEl.ondrop = async (e) => {
      e.preventDefault();
      colEl.classList.remove("drag-over");
      const taskId = e.dataTransfer.getData("text/plain");
      if (taskId) {
        await api(`/api/tasks/${taskId}`, {
          method: "PATCH",
          body: JSON.stringify({ status: col.id }),
        });
        await loadTasks();
      }
    };

    colEl.innerHTML = `
      <div class="col-header">
        <div class="col-title-wrap">
          <span class="col-dot" style="background:${col.color}"></span>
          <span>${tr(col.title)}</span>
        </div>
        <span class="badge-count">${colTasks.length}</span>
      </div>
      <div class="col-cards"></div>
    `;

    const cardsWrap = colEl.querySelector(".col-cards");
    colTasks.forEach((t) => {
      const ag = getAgentById(t.agent_id);
      const engine = ag ? ag.engine : "";
      const engineText = engineLabel(engine);
      const isPaused = t.status === "paused";
      const isQueued = t.status === "queued";
      const isRunning = Boolean(t.active_run_id) && !isPaused && !isQueued;
      const needsAppr = t.status === "waiting_approval" || (t.pending_approvals || 0) > 0;
      const queueLabel = isQueued
        ? tr("In queue, #{n}").replace("{n}", String(t.queue_position || 1))
        : "";

      const card = document.createElement("div");
      card.className =
        "task-card" + (isRunning ? " running" : "") + (isPaused ? " paused" : "") + (isQueued ? " queued" : "") + (needsAppr ? " needs-approval" : "");
      card.draggable = !isPaused && !isQueued;
      card.ondragstart = (e) => e.dataTransfer.setData("text/plain", t.id);
      card.onclick = () => openTaskDrawer(t.id);

      const prioLabel = tr(t.priority === "high" ? "High" : t.priority === "low" ? "Low" : "Medium");
      const permIcon =
        t.permission_mode === "read_only"
          ? "🔒"
          : t.permission_mode === "full_auto"
          ? "⚡"
          : "🛡";
      const dirsCount = (t.work_dirs || []).length;
      const skillsCount = new Set([...(ag?.skill_ids || []), ...(t.skill_ids || [])]).size;
      const extrasBadge =
        (dirsCount ? `📁${dirsCount} ` : "") + (skillsCount ? `🧩${skillsCount} ` : "");

      const activeProject = state.projects.find((p) => p.id === state.activeProjectId);
      const missingBadge = activeProject && activeProject.folder_missing
        ? `<span class="missing-flag" title="${tr("Folder missing")}">⚠</span>`
        : "";
      card.innerHTML = `
        <div class="card-top">
          <span class="engine-tag engine-${engine}">${engineText}</span>
          <span class="priority-tag prio-${t.priority}">${prioLabel}</span>
          ${isPaused ? `<span class="priority-tag">${escapeHtml(tr("Paused"))}</span>` : ""}
          ${isQueued ? `<span class="priority-tag">${escapeHtml(queueLabel)}</span>` : ""}
          ${t.worktree_branch ? `<span class="priority-tag">${escapeHtml(tr("Worktree"))}</span>` : ""}
          ${missingBadge}
        </div>
        <div class="card-title">${escapeHtml(t.title)}</div>
        ${t.description ? `<div class="card-desc">${escapeHtml(t.description)}</div>` : ""}
        ${t.blocked_reason ? `<div class="card-alert">⚠ ${escapeHtml(tr(t.blocked_reason))}</div>` : ""}
        <div class="card-footer">
          <span>${escapeHtml(ag ? getRoleLabel(ag.role) : tr("No agent"))}</span>
          <span>${extrasBadge}${permIcon} 💬 ${t.message_count || 0}</span>
        </div>
      `;
      cardsWrap.appendChild(card);
    });

    board.appendChild(colEl);
  });
}

/* Folder & Skill Chips Helpers */
function displayWorkFolder(dir) {
  if (!dir) return dir;
  const norm = (value) => String(value).replace(/\\/g, "/").replace(/\/+$/, "");
  const target = norm(dir);
  const roots = (state.projects || [])
    .map((project) => project.path)
    .filter(Boolean)
    .sort((a, b) => norm(b).length - norm(a).length);
  for (const root of roots) {
    const base = norm(root);
    if (target.toLowerCase() === base.toLowerCase()) return tr("Project root");
    if (target.toLowerCase().startsWith(base.toLowerCase() + "/")) {
      return target.slice(base.length + 1);
    }
  }
  return dir;
}

function renderFolderChips(containerId, dirs, onRemove) {
  const wrap = document.getElementById(containerId);
  if (!wrap) return;
  wrap.innerHTML = "";
  if (!dirs.length) {
    wrap.innerHTML = `<span style="font-size:12px; color:var(--text-dim);">${tr("Default: project root folder")}</span>`;
    return;
  }
  dirs.forEach((dir, idx) => {
    const chip = document.createElement("span");
    chip.className = "folder-chip";
    const label = displayWorkFolder(dir);
    chip.innerHTML = `<span title="${escapeHtml(dir)}">📁 ${escapeHtml(label)}</span><button type="button" title="${tr("Remove folder")}">✕</button>`;
    chip.querySelector("button").onclick = () => onRemove(idx);
    wrap.appendChild(chip);
  });
}

function renderSkillSelectorChips(containerId, selectedIds, onToggle, inheritedIds = []) {
  const wrap = document.getElementById(containerId);
  if (!wrap) return;
  wrap.innerHTML = "";
  if (!state.skills.length) {
    wrap.innerHTML = `<span style="font-size:12px; color:var(--text-dim);">${tr("No skills yet. Add them in Skills.")}</span>`;
    return;
  }
  state.skills.forEach((raw) => {
    const sk = viewSkill(raw);
    const isInherited = inheritedIds.includes(sk.id);
    const isSelected = selectedIds.includes(sk.id) || isInherited;
    const chip = document.createElement("span");
    chip.className = "skill-chip" + (isSelected ? " selected" : "");
    chip.title = `${sk.category}: ${sk.description || sk.name}` + (isInherited ? " (" + tr("included in the agent profile") + ")" : "");
    chip.textContent = `🧩 ${sk.name}` + (isInherited ? " • " + tr("agent") : "");
    chip.onclick = () => {
      if (isInherited) return;
      onToggle(sk.id);
    };
    wrap.appendChild(chip);
  });
}

let fsPickerCallback = null;
let fsParentPath = "";

function openFolderBrowser(initialPath, onPicked) {
  fsPickerCallback = onPicked;
  document.getElementById("folderPickerModal").classList.add("open");
  loadFsDirs(initialPath || "");
}

async function loadFsDirs(targetPath = "") {
  const listEl = document.getElementById("fsDirsList");
  listEl.innerHTML = `<div style="padding:12px; color:var(--text-muted);">${tr("Loading folders...")}</div>`;
  try {
    const showHidden = Boolean(document.getElementById("fsShowHidden")?.checked);
    const data = await api(
      `/api/fs/dirs?path=${encodeURIComponent(targetPath || "")}&show_hidden=${showHidden ? "1" : "0"}`
    );
    document.getElementById("fsCurrentPath").value = data.current || "";
    fsParentPath = data.parent || "";
    document.getElementById("fsBtnUp").disabled = !fsParentPath;

    const drivesBar = document.getElementById("fsDrivesBar");
    drivesBar.innerHTML = "";
    (data.drives || []).forEach((drv) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-sm";
      btn.textContent = `💽 ${drv}`;
      btn.onclick = () => loadFsDirs(drv);
      drivesBar.appendChild(btn);
    });

    listEl.innerHTML = "";
    if (!data.dirs || !data.dirs.length) {
      const hiddenNote = !showHidden && data.hidden_omitted
        ? `<div style="color:var(--text-dim); font-size:12px;">${tr("Hidden folders are hidden. Turn on Show hidden to see them.")}</div>`
        : "";
      listEl.innerHTML = `<div style="padding:14px; color:var(--text-dim); text-align:center;">${tr("No subfolders. Use “Use this folder” below.")}${hiddenNote}</div>`;
      return;
    }

    data.dirs.forEach((d) => {
      const row = document.createElement("div");
      row.className = "fs-row";
      row.innerHTML = `
        <span class="fs-row-name">📁 ${escapeHtml(d.name)}</span>
        <button type="button" class="btn btn-sm">${tr("Select")}</button>
      `;
      row.querySelector(".fs-row-name").onclick = () => loadFsDirs(d.path);
      row.querySelector("button").onclick = (e) => {
        e.stopPropagation();
        finishFsPick(d.path);
      };
      listEl.appendChild(row);
    });
  } catch (err) {
    listEl.innerHTML = `<div style="padding:12px; color:var(--danger);">${tr("Error:")} ${escapeHtml(err.message)}</div>`;
  }
}

function navigateFsUp() {
  if (fsParentPath) loadFsDirs(fsParentPath);
}

async function createFsFolder() {
  const input = document.getElementById("fsNewFolderName");
  const errorEl = document.getElementById("fsNewFolderError");
  const name = (input?.value || "").trim();
  const parent = document.getElementById("fsCurrentPath").value.trim();
  if (errorEl) errorEl.textContent = "";
  if (!name) {
    if (errorEl) errorEl.textContent = tr("Enter a folder name.");
    return;
  }
  try {
    const created = await api("/api/fs/mkdir", {
      method: "POST",
      body: JSON.stringify({ parent, name }),
    });
    if (input) input.value = "";
    await loadFsDirs(created.path);
  } catch (err) {
    if (errorEl) errorEl.textContent = err.message;
  }
}

function confirmFsCurrentFolder() {
  const val = document.getElementById("fsCurrentPath").value.trim();
  if (val) finishFsPick(val);
}

function finishFsPick(chosenPath) {
  closeModal("folderPickerModal");
  if (typeof fsPickerCallback === "function") {
    const cb = fsPickerCallback;
    fsPickerCallback = null;
    cb(chosenPath);
  }
}

function browseForInput(inputId, afterPickCallback) {
  const inp = document.getElementById(inputId);
  const activeProj = state.projects.find((p) => p.id === state.activeProjectId);
  const startPath = inp?.value.trim() || activeProj?.path || "";
  openFolderBrowser(startPath, (picked) => {
    if (inp) inp.value = picked;
    if (typeof afterPickCallback === "function") afterPickCallback();
  });
}

/* Task Drawer */
async function openTaskDrawer(taskId) {
  state.activeTaskId = taskId;
  let detail;
  try {
    detail = await api(`/api/tasks/${taskId}/detail`);
  } catch (err) {
    alert(tr("Could not open the card: {error}").replace("{error}", err.message));
    return;
  }
  state.activeTaskDetail = detail;
  document.getElementById("taskDrawerBackdrop").classList.add("open");
  syncDrawerHeader();
  renderChatFeed();
  renderApprovalBanner();
}

function closeTaskDrawer() {
  state.activeTaskId = null;
  state.activeTaskDetail = null;
  document.getElementById("taskDrawerBackdrop").classList.remove("open");
}

function syncDrawerHeader() {
  if (!state.activeTaskDetail) return;
  const t = state.activeTaskDetail.task;
  const ag = getAgentById(t.agent_id);
  const proj = state.projects.find((p) => p.id === t.project_id);
  const paused = t.status === "paused" || Boolean(state.activeTaskDetail.is_paused);
  const queued = t.status === "queued";
  const waiting = t.status === "waiting_approval";
  const working = !paused && !waiting && !queued && (t.status === "in_progress" || Boolean(t.active_run_id) || state.activeTaskDetail.is_running);
  const queueLabel = tr("In queue, #{n}").replace("{n}", String(t.queue_position || 1));

  document.getElementById("drawerTitle").value = t.title || "";
  document.getElementById("drawerStatus").value = t.status === "paused" || queued ? "in_progress" : (t.status || "todo");
  document.getElementById("drawerAgent").value = t.agent_id || "";
  document.getElementById("drawerPerm").value = t.permission_mode || "ask_approval";
  document.getElementById("drawerDescription").value = t.description || "";
  document.getElementById("drawerPriority").value = t.priority || "medium";
  document.getElementById("drawerSessionId").value = t.external_session_id || "";
  document.getElementById("handoffBrief").value = t.handoff_brief || "";

  // Scope bar above chat
  const activeDirs = (t.work_dirs && t.work_dirs.length) ? t.work_dirs : (ag?.work_dirs?.length ? ag.work_dirs : [proj?.path || "."]);
  const activeSkillIds = Array.from(new Set([...(ag?.skill_ids || []), ...(t.skill_ids || [])]));
  const activeSkillNames = activeSkillIds
    .map((id) => viewSkill(state.skills.find((s) => s.id === id) || { id }).name)
    .filter(Boolean);

  const permNote = document.getElementById("permEnforceNote");
  if (permNote) {
    const engineId = ag ? ag.engine : "";
    const catalog = state.engineCatalog || [];
    const entry = catalog.find((item) => item.id === engineId);
    const enforced = !entry || entry.read_only_enforced !== "0";
    const mode = t.permission_mode || "ask_approval";
    if (mode === "read_only" && !enforced) {
      permNote.textContent = tr("Read only is not enforced by this CLI. The board reverts file edits in the working folders afterwards. Shell and network side effects are not blocked.");
    } else if (mode === "read_only") {
      permNote.textContent = tr("Read only is enforced by this engine.");
    } else if (mode === "ask_approval" && engineId && engineId !== "qwen" && engineId !== "openai_api") {
      permNote.textContent = tr("Ask mode snapshots the working folders and shows the diff before changes are kept.");
    } else if (mode === "ask_approval") {
      permNote.textContent = tr("Ask mode waits for approval on each file edit or command.");
    } else {
      permNote.textContent = "";
    }
  }

  const summaryBar = document.getElementById("drawerScopeSummary");
  summaryBar.innerHTML = `
    <span>📁 <b>${tr("Folders:")}</b> ${escapeHtml(activeDirs.map(displayWorkFolder).join(", "))}</span>
    ${activeSkillNames.length ? `<span>· 🧩 <b>${tr("Skills:")}</b> ${escapeHtml(activeSkillNames.join(", "))}</span>` : ""}
    <button class="btn btn-sm btn-ghost" style="padding:2px 7px; margin-left:auto;" onclick="switchDrawerTab('details')">${tr("Change folders / skills")}</button>
  `;

  // Drawer Details Tab: Work Dirs & Skills chips
  renderFolderChips("drawerWorkDirsChips", t.work_dirs || [], async (removeIdx) => {
    const next = [...(t.work_dirs || [])];
    next.splice(removeIdx, 1);
    await saveTaskField("work_dirs", next);
    syncDrawerHeader();
  });

  renderSkillSelectorChips(
    "drawerSkillsChips",
    t.skill_ids || [],
    async (skillId) => {
      const curr = t.skill_ids || [];
      const next = curr.includes(skillId) ? curr.filter((x) => x !== skillId) : [...curr, skillId];
      await saveTaskField("skill_ids", next);
      syncDrawerHeader();
    },
    ag?.skill_ids || []
  );

  const stopBtn = document.getElementById("btnStopRun");
  stopBtn.style.display = working || paused || waiting || queued ? "inline-flex" : "none";
  stopBtn.textContent = queued ? tr("Cancel queue") : tr("Stop");
  const runBtn = document.getElementById("btnSendRun");
  if (runBtn) {
    if (queued) {
      runBtn.disabled = true;
      runBtn.textContent = queueLabel;
      runBtn.onclick = null;
    } else if (paused) {
      runBtn.disabled = false;
      runBtn.textContent = tr("Continue");
      runBtn.onclick = () => resumeActiveRun();
    } else if (working) {
      runBtn.disabled = false;
      runBtn.textContent = tr("Pause");
      runBtn.onclick = () => pauseActiveRun();
    } else {
      runBtn.disabled = waiting;
      runBtn.textContent = !waiting && t.blocked_reason ? tr("Retry") : tr("Run agent");
      runBtn.onclick = () => sendAndRunTask();
    }
  }
  const pauseMode = state.activeTaskDetail.pause_mode || "";
  renderWorktreePanel(t);
  document.getElementById("runStateLabel").textContent = queued
    ? queueLabel
    : paused
    ? (pauseMode === "between_steps"
      ? tr("Paused between steps. This engine cannot freeze the model server; the current reply finishes, then the run waits.")
      : tr("Paused. The process is suspended."))
    : working
    ? tr("● The agent is working...")
    : tr("Ready to run (Ctrl+Enter)");
}

async function renderWorktreePanel(task) {
  const panel = document.getElementById("worktreePanel");
  if (!panel) return;
  if (!task.worktree_branch) {
    panel.style.display = "none";
    panel.innerHTML = "";
    return;
  }
  panel.style.display = "block";
  let diff = "";
  try {
    const info = await api(`/api/tasks/${task.id}/worktree`);
    if (state.activeTaskDetail?.task?.id !== task.id) return;
    diff = info.diff || "";
  } catch (err) {
    diff = err.message;
  }
  panel.innerHTML = `
    <div style="font-size: 13px; margin-bottom: 6px;"><b>${escapeHtml(tr("Worktree"))}</b> ${escapeHtml(task.worktree_branch)} → ${escapeHtml(task.worktree_base || "")}</div>
    <pre style="white-space: pre-wrap; max-height: 180px; overflow: auto; font-size: 12px;">${escapeHtml(diff || tr("No changes against the working branch."))}</pre>
    <div class="row-inline" style="margin-top: 8px;">
      <button class="btn btn-sm btn-primary" type="button" id="btnMergeWorktree">${escapeHtml(tr("Merge into the working branch"))}</button>
      <button class="btn btn-sm btn-danger" type="button" id="btnRejectWorktree">${escapeHtml(tr("Discard the worktree"))}</button>
    </div>
  `;
  document.getElementById("btnMergeWorktree").onclick = () => settleWorktree(task.id, "merge");
  document.getElementById("btnRejectWorktree").onclick = () => settleWorktree(task.id, "reject");
}

async function settleWorktree(taskId, action) {
  try {
    const updated = await api(`/api/tasks/${taskId}/worktree/${action}`, { method: "POST" });
    if (state.activeTaskDetail) state.activeTaskDetail.task = updated.task;
    syncDrawerHeader();
    await loadTasks();
  } catch (err) {
    alert(err.message);
  }
}

async function addDrawerWorkDir() {
  if (!state.activeTaskDetail) return;
  const inp = document.getElementById("drawerAddDirInput");
  const val = inp.value.trim();
  if (!val) return;
  const curr = state.activeTaskDetail.task.work_dirs || [];
  if (!curr.includes(val)) {
    await saveTaskField("work_dirs", [...curr, val]);
  }
  inp.value = "";
  syncDrawerHeader();
}

function switchDrawerTab(tabName) {
  document.querySelectorAll(".drawer-tabs .tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabName);
  });
  document.getElementById("tabChat").style.display = tabName === "chat" ? "flex" : "none";
  document.getElementById("tabDetails").style.display = tabName === "details" ? "block" : "none";
  document.getElementById("tabHandoff").style.display = tabName === "handoff" ? "block" : "none";
}

function renderChatFeed() {
  if (!state.activeTaskDetail) return;
  const feed = document.getElementById("chatFeed");
  feed.innerHTML = "";
  const msgs = state.activeTaskDetail.messages || [];

  if (msgs.length === 0 && !state.liveStreams[state.activeTaskId]) {
    feed.innerHTML = `
      <div style="text-align:center; color:var(--text-dim); margin:auto; padding:32px;">
        ${tr("No messages yet. Write a task or press Run agent.")}
      </div>
    `;
    return;
  }

  msgs.forEach((m) => {
    const div = document.createElement("div");
    const cls =
      m.sender_type === "user"
        ? "msg-user"
        : m.sender_type === "error"
        ? "msg-error"
        : m.sender_type === "system"
        ? "msg-system"
        : "msg-agent";
    div.className = `msg-bubble ${cls}`;
    const time = m.created_at
      ? new Date(m.created_at).toLocaleTimeString(document.documentElement.lang || "en", { hour: "2-digit", minute: "2-digit" })
      : "";
    const toolsUsed = Array.isArray(m.metadata?.tools) ? m.metadata.tools : [];
    const savedToolsHtml = toolsUsed.length
      ? `<details style="margin-bottom:8px; font-size:12px; color:var(--text-muted); background:rgba(0,0,0,0.25); padding:6px 10px; border-radius:6px;">
           <summary style="cursor:pointer; font-weight:600;">${tr("Tools used:")} ${toolsUsed.length}</summary>
           <div class="tool-log-list" style="margin-top:6px;">${toolsUsed.map((t) => `<div class="tool-log-item">${escapeHtml(t)}</div>`).join("")}</div>
         </details>`
      : "";
    div.innerHTML = `
      <div class="msg-header">
        <span>${escapeHtml(m.sender_name || m.sender_type)} ${m.engine ? "· " + escapeHtml(m.engine.toUpperCase()) : ""}</span>
        <span>${time}</span>
      </div>
      ${savedToolsHtml}
      <div class="msg-content">${renderMarkdownLite(m.content)}</div>
    `;
    feed.appendChild(div);
  });

  const live = state.liveStreams[state.activeTaskId];
  if (live && (live.text || live.reasoning || live.tools.length || live.status)) {
    const box = document.createElement("div");
    box.className = "live-stream-box";
    const toolsHtml = live.tools.length
      ? `<div class="tool-log-list">${live.tools.map((t) => `<div class="tool-log-item">${escapeHtml(t)}</div>`).join("")}</div>`
      : "";
    const reasoningHtml = live.reasoning
      ? `<details open style="margin-bottom:8px; font-size:12px; color:var(--text-muted); background:rgba(0,0,0,0.25); padding:6px 10px; border-radius:6px;">
           <summary style="cursor:pointer; font-weight:600;">${tr("Model reasoning")} (${live.reasoning.length})</summary>
           <div style="margin-top:4px; white-space:pre-wrap; max-height:160px; overflow:auto;">${escapeHtml(live.reasoning.slice(-1800))}</div>
         </details>`
      : "";
    box.innerHTML = `
      <div class="msg-header" style="color: var(--agy-color);">
        <span>${tr("Live agent output")} ${live.status ? "— " + escapeHtml(live.status) : ""}</span>
      </div>
      ${toolsHtml}
      ${reasoningHtml}
      <div class="msg-content">${renderMarkdownLite(live.text || (live.reasoning ? tr("Writing a reply...") : "..."))}</div>
    `;
    feed.appendChild(box);
  }

  feed.scrollTop = feed.scrollHeight;
}

function renderApprovalBanner() {
  const container = document.getElementById("approvalContainer");
  container.innerHTML = "";
  if (!state.activeTaskDetail) return;

  const pending = (state.activeTaskDetail.approvals || []).find((a) => a.status === "pending");
  if (!pending) return;

  const preview =
    pending.payload?.diff ||
    pending.payload?.command ||
    pending.payload?.prompt_preview ||
    JSON.stringify(pending.payload || {}, null, 2);

  const div = document.createElement("div");
  div.className = "approval-banner";
  div.innerHTML = `
    <div class="approval-title">${tr("Approval required")} (${escapeHtml(pending.tool_name)})</div>
    <div style="font-size:13px;">${escapeHtml(pending.summary)}</div>
    <div class="approval-preview">${escapeHtml(preview)}</div>
    <div class="row-inline">
      <input type="text" id="approvalNoteInput" style="flex:1;" placeholder="${tr("Note for the agent (optional)...")}" />
      <button class="btn btn-danger" onclick="decideApproval('${pending.id}', false)">${tr("Reject")}</button>
      <button class="btn btn-success" onclick="decideApproval('${pending.id}', true)">${tr("Allow")}</button>
    </div>
  `;
  container.appendChild(div);
}

async function decideApproval(approvalId, approved) {
  const noteEl = document.getElementById("approvalNoteInput");
  const note = noteEl ? noteEl.value : "";
  await api(`/api/approvals/${approvalId}/resolve`, {
    method: "POST",
    body: JSON.stringify({ approved, note }),
  });
}

async function saveTaskField(field, value) {
  if (!state.activeTaskId) return;
  const updated = await api(`/api/tasks/${state.activeTaskId}`, {
    method: "PATCH",
    body: JSON.stringify({ [field]: value }),
  });
  if (state.activeTaskDetail) state.activeTaskDetail.task = updated;
  syncDrawerHeader();
  await loadTasks();
}

async function pauseActiveRun() {
  if (!state.activeTaskId) return;
  try {
    const result = await api(`/api/tasks/${state.activeTaskId}/pause`, { method: "POST" });
    if (state.activeTaskDetail) {
      state.activeTaskDetail.task = result.task;
      state.activeTaskDetail.is_paused = true;
      state.activeTaskDetail.pause_mode = result.pause_mode || "";
    }
    syncDrawerHeader();
    await loadTasks();
  } catch (err) {
    alert(err.message);
  }
}

async function resumeActiveRun() {
  if (!state.activeTaskId) return;
  try {
    const result = await api(`/api/tasks/${state.activeTaskId}/resume`, { method: "POST" });
    if (state.activeTaskDetail) {
      state.activeTaskDetail.task = result.task;
      state.activeTaskDetail.is_paused = false;
      state.activeTaskDetail.pause_mode = "";
      state.activeTaskDetail.is_running = true;
    }
    syncDrawerHeader();
    await loadTasks();
  } catch (err) {
    alert(err.message);
  }
}

async function sendAndRunTask() {
  if (!state.activeTaskId || !state.activeTaskDetail) return;
  const status = state.activeTaskDetail.task?.status;
  if (status === "paused" || status === "in_progress" || status === "waiting_approval") return;
  const input = document.getElementById("composerInput");
  const t = state.activeTaskDetail.task;
  const prompt = input.value.trim() || t.description || t.title;
  if (!prompt) return;

  const agentId = document.getElementById("drawerAgent").value;
  input.value = "";
  state.liveStreams[state.activeTaskId] = { text: "", reasoning: "", tools: [], status: tr("Starting...") };
  state.activeTaskDetail.is_running = true;
  syncDrawerHeader();
  renderChatFeed();

  try {
    await api(`/api/tasks/${state.activeTaskId}/run`, {
      method: "POST",
      body: JSON.stringify({ prompt, agent_id: agentId }),
    });
  } catch (err) {
    delete state.liveStreams[state.activeTaskId];
    state.activeTaskDetail.is_running = false;
    syncDrawerHeader();
    renderChatFeed();
    if (err.code === "folder_missing") {
      openGitModal();
      return;
    }
    alert(tr("Could not start:") + " " + err.message);
  }
}

async function stopActiveRun() {
  if (!state.activeTaskId) return;
  await api(`/api/tasks/${state.activeTaskId}/stop`, { method: "POST" });
}

async function executeHandoff() {
  if (!state.activeTaskId) return;
  const brief = document.getElementById("handoffBrief").value.trim();
  const targetAgentId = document.getElementById("handoffTargetAgent").value;
  const permMode = document.getElementById("handoffPermMode").value;
  if (!brief) {
    alert(tr("Write the brief before handing it off."));
    return;
  }
  switchDrawerTab("chat");
  state.liveStreams[state.activeTaskId] = { text: "", reasoning: "", tools: [], status: tr("Handing off and starting...") };
  try {
    await api(`/api/tasks/${state.activeTaskId}/handoff`, {
      method: "POST",
      body: JSON.stringify({
        target_agent_id: targetAgentId,
        brief,
        permission_mode: permMode,
        auto_start: true,
      }),
    });
    const detail = await api(`/api/tasks/${state.activeTaskId}/detail`);
    state.activeTaskDetail = detail;
    syncDrawerHeader();
    renderChatFeed();
  } catch (err) {
    alert(tr("Could not hand off:") + " " + err.message);
  }
}

async function deleteCurrentTask() {
  if (!state.activeTaskId) return;
  if (!confirm(tr("Delete this task card?"))) return;
  await api(`/api/tasks/${state.activeTaskId}`, { method: "DELETE" });
  closeTaskDrawer();
  await loadTasks();
}

/* Modal: New Task */
function openNewTaskModal() {
  if (!state.activeProjectId) {
    alert(tr("Add a project first."));
    return;
  }
  document.getElementById("newTaskTitle").value = "";
  document.getElementById("newTaskDesc").value = "";
  document.getElementById("newTaskDirInput").value = "";
  state.newTaskWorkDirs = [];
  state.newTaskSkillIds = [];
  onNewTaskAgentChange();
  renderNewTaskFoldersAndSkills();
  document.getElementById("newTaskModal").classList.add("open");
  setTimeout(() => document.getElementById("newTaskTitle").focus(), 50);
}

function onNewTaskAgentChange() {
  const agentId = document.getElementById("newTaskAgent").value;
  const ag = getAgentById(agentId);
  if (ag && ag.permission_mode) {
    document.getElementById("newTaskPerm").value = ag.permission_mode;
  }
  renderNewTaskFoldersAndSkills();
}

function addNewTaskWorkDir() {
  const inp = document.getElementById("newTaskDirInput");
  const val = inp.value.trim();
  if (!val) return;
  if (!state.newTaskWorkDirs.includes(val)) {
    state.newTaskWorkDirs.push(val);
  }
  inp.value = "";
  renderNewTaskFoldersAndSkills();
}

function renderNewTaskFoldersAndSkills() {
  const agentId = document.getElementById("newTaskAgent").value;
  const ag = getAgentById(agentId);
  renderFolderChips("newTaskDirsChips", state.newTaskWorkDirs, (idx) => {
    state.newTaskWorkDirs.splice(idx, 1);
    renderNewTaskFoldersAndSkills();
  });
  renderSkillSelectorChips(
    "newTaskSkillsChips",
    state.newTaskSkillIds,
    (skillId) => {
      if (state.newTaskSkillIds.includes(skillId)) {
        state.newTaskSkillIds = state.newTaskSkillIds.filter((x) => x !== skillId);
      } else {
        state.newTaskSkillIds.push(skillId);
      }
      renderNewTaskFoldersAndSkills();
    },
    ag?.skill_ids || []
  );
}

async function submitNewTask() {
  const title = document.getElementById("newTaskTitle").value.trim();
  if (!title) {
    alert(tr("Enter a task title."));
    return;
  }
  // Auto-include a typed folder if the user did not click "+ Folder"
  const pendingDir = document.getElementById("newTaskDirInput").value.trim();
  if (pendingDir && !state.newTaskWorkDirs.includes(pendingDir)) {
    state.newTaskWorkDirs.push(pendingDir);
  }

  const desc = document.getElementById("newTaskDesc").value.trim();
  const agentId = document.getElementById("newTaskAgent").value;
  const priority = document.getElementById("newTaskPriority").value;
  const perm = document.getElementById("newTaskPerm").value;
  const autoRun = document.getElementById("newTaskAutoRun").checked;

  try {
    const task = await api("/api/tasks", {
      method: "POST",
      body: JSON.stringify({
        project_id: state.activeProjectId,
        title,
        description: desc,
        agent_id: agentId,
        priority,
        permission_mode: perm,
        work_dirs: state.newTaskWorkDirs,
        skill_ids: state.newTaskSkillIds,
        auto_run: autoRun,
      }),
    });
    closeModal("newTaskModal");
    await loadTasks();
    if (autoRun) {
      openTaskDrawer(task.id);
    }
  } catch (err) {
    alert(tr("Could not create the task:") + " " + err.message);
  }
}

/* Modal: Project */
function openProjectModal() {
  document.getElementById("projName").value = "";
  document.getElementById("projPath").value = "";
  document.getElementById("projDesc").value = "";
  const guides = document.getElementById("projGuides");
  if (guides) guides.checked = false;
  const trees = document.getElementById("projWorktrees");
  if (trees) trees.checked = false;
  document.getElementById("projectModal").classList.add("open");
}

function pickFolderNative() {
  const currentVal = document.getElementById("projPath").value.trim();
  openFolderBrowser(currentVal, (picked) => {
    document.getElementById("projPath").value = picked;
    const nameInput = document.getElementById("projName");
    if (!nameInput.value.trim()) {
      const parts = picked.replace(/\\/g, "/").split("/").filter(Boolean);
      nameInput.value = parts[parts.length - 1] || "Project";
    }
  });
}

async function submitNewProject() {
  const name = document.getElementById("projName").value.trim();
  const path = document.getElementById("projPath").value.trim();
  const description = document.getElementById("projDesc").value.trim();
  if (!name || !path) {
    alert(tr("Enter a project name and folder."));
    return;
  }
  try {
    const publishGuides = Boolean(document.getElementById("projGuides")?.checked);
    const useWorktrees = Boolean(document.getElementById("projWorktrees")?.checked);
    const proj = await api("/api/projects", {
      method: "POST",
      body: JSON.stringify({ name, path, description, publish_guides: publishGuides, use_worktrees: useWorktrees }),
    });
    state.projects.push(proj);
    closeModal("projectModal");
    await selectProject(proj.id);
  } catch (err) {
    alert(tr("Error:") + " " + err.message);
  }
}

/* Modal: Git */
async function openGitModal() {
  if (!state.activeProjectId) return;
  toggleMobileSidebar(false);
  document.getElementById("gitModal").classList.add("open");
  const body = document.getElementById("gitModalBody");
  body.innerHTML = tr("Reading git status...");
  try {
    const info = await api(`/api/projects/${state.activeProjectId}/git`);
    if (info.folder_missing) {
      body.innerHTML = `<div style="color:var(--warn); margin-bottom:12px;">${escapeHtml(info.error || tr("Folder not found: {path}").replace("{path}", ""))}</div>`;
      await renderRelocatePanel(body);
      return;
    }
    if (!info.is_git) {
      body.innerHTML = `<div style="color:var(--warn);">${escapeHtml(info.error || tr("This project folder is not a Git repository."))}</div>`;
      return;
    }
    const filesHtml = info.files.length
      ? info.files.map((f) => `<div><code>${escapeHtml(f.status)}</code> ${escapeHtml(f.path)}</div>`).join("")
      : `<div style="color:var(--success);">${tr("Working tree is clean. There is nothing to commit.")}</div>`;

    const coloredDiff = (info.diff || "")
      .split("\n")
      .map((line) => {
        const esc = escapeHtml(line);
        if (line.startsWith("+") && !line.startsWith("+++")) return `<span class="diff-add">${esc}</span>`;
        if (line.startsWith("-") && !line.startsWith("---")) return `<span class="diff-del">${esc}</span>`;
        if (line.startsWith("@@")) return `<span class="diff-hunk">${esc}</span>`;
        return esc;
      })
      .join("\n");

    body.innerHTML = `
      <div style="margin-bottom:12px;">${tr("Branch:")} <b>${escapeHtml(info.branch)}</b> · ${tr("Changed files:")} <b>${info.files.length}</b></div>
      <div style="background:var(--bg-surface); padding:10px 12px; border-radius:6px; margin-bottom:12px; font-size:12.5px; max-height:130px; overflow:auto;">
        ${filesHtml}
      </div>
      ${coloredDiff ? `<div class="diff-box">${coloredDiff}</div>` : ""}
    `;
  } catch (err) {
    body.innerHTML = `<div style="color:var(--danger);">${tr("Error:")} ${escapeHtml(err.message)}</div>`;
    if (err.code === "folder_missing") await renderRelocatePanel(body);
  }
}

async function renderRelocatePanel(container) {
  const project = state.projects.find((p) => p.id === state.activeProjectId);
  const wrap = document.createElement("div");
  wrap.className = "relocate-panel";
  let suggestions = [];
  try {
    const hints = await api(`/api/projects/${state.activeProjectId}/folder-suggestions`);
    suggestions = hints.suggestions || [];
  } catch (_) {}
  const suggestionHtml = suggestions.length
    ? `<div class="form-group"><label>${tr("Suggestions")}</label><div class="chips-wrap" id="relocateSuggestions"></div></div>`
    : "";
  wrap.innerHTML = `
    <p style="margin-top:0;">${tr("The project folder is missing. Pick the folder it moved to.")}</p>
    ${suggestionHtml}
    <div class="form-group">
      <label>${tr("Type a folder path")}</label>
      <div class="row-inline">
        <input type="text" id="relocatePathInput" style="flex:1;" value="" placeholder="${escapeHtml(project ? project.path : "")}" />
        <button type="button" class="btn btn-sm" id="relocateBrowseBtn">${tr("Browse on this computer")}</button>
      </div>
    </div>
    <div id="relocatePreview"></div>
    <div class="row-inline">
      <button type="button" class="btn btn-primary" id="relocateCheckBtn">${tr("Check this folder")}</button>
    </div>
  `;
  container.appendChild(wrap);
  const input = wrap.querySelector("#relocatePathInput");
  suggestions.forEach((item) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-sm";
    btn.textContent = item.path;
    btn.title = item.reason || "";
    btn.onclick = () => {
      input.value = item.path;
    };
    wrap.querySelector("#relocateSuggestions").appendChild(btn);
  });
  wrap.querySelector("#relocateBrowseBtn").onclick = () => browseNativeFolder(input);
  wrap.querySelector("#relocateCheckBtn").onclick = () => previewRelocate(input.value.trim(), wrap.querySelector("#relocatePreview"));
}

async function browseNativeFolder(input) {
  try {
    const result = await api("/api/fs/pick-folder", { method: "POST" });
    if (!result.cancelled && result.path) input.value = result.path;
  } catch (err) {
    alert(err.message);
  }
}

async function previewRelocate(path, previewEl) {
  if (!path) {
    previewEl.innerHTML = `<div style="color:var(--warn);">${tr("Enter a folder path.")}</div>`;
    return;
  }
  try {
    const plan = await api(`/api/projects/${state.activeProjectId}/relocate`, {
      method: "POST",
      body: JSON.stringify({ path, apply: false }),
    });
    const note = plan.update_count
      ? tr("{count} work folders inside the old path will be updated.").replace("{count}", String(plan.update_count))
      : tr("No work folders need to move. The project path will change.");
    const lines = (plan.changes || [])
      .flatMap((change) => change.paths || [])
      .map((pair) => `<div><code>${escapeHtml(pair.from)}</code> → <code>${escapeHtml(pair.to)}</code></div>`)
      .join("");
    previewEl.innerHTML = `
      <div style="margin:10px 0;">${escapeHtml(note)}</div>
      <div style="font-size:12px; max-height:140px; overflow:auto;">${lines}</div>
      <button type="button" class="btn btn-primary" id="relocateApplyBtn">${tr("Move the project here")}</button>
    `;
    previewEl.querySelector("#relocateApplyBtn").onclick = () => applyRelocate(path);
  } catch (err) {
    previewEl.innerHTML = `<div style="color:var(--danger);">${escapeHtml(err.message)}</div>`;
  }
}

async function applyRelocate(path) {
  const plan = await api(`/api/projects/${state.activeProjectId}/relocate`, {
    method: "POST",
    body: JSON.stringify({ path, apply: true }),
  });
  if (plan.project) {
    const idx = state.projects.findIndex((p) => p.id === plan.project.id);
    if (idx >= 0) state.projects[idx] = plan.project;
    else state.projects.push(plan.project);
  }
  renderProjects();
  await loadTasks();
  await openGitModal();
}

/* Modal: Skills Manager */
function openSkillsModal() {
  toggleMobileSidebar(false);
  renderSkillsList();
  resetSkillForm();
  document.getElementById("skillsModal").classList.add("open");
}

function renderSkillsList() {
  const wrap = document.getElementById("skillsListContainer");
  wrap.innerHTML = "";
  if (!state.skills.length) {
    wrap.innerHTML = `<div style="color:var(--text-dim);">${tr("No skills yet. Create one below or import a SKILL.md.")}</div>`;
    return;
  }
  state.skills.forEach((raw) => {
    const sk = viewSkill(raw);
    const div = document.createElement("div");
    div.style.cssText = "background:var(--bg-surface); border:1px solid var(--border); border-radius:8px; padding:12px;";
    div.innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:6px;">
        <div>
          <b>🧩 ${escapeHtml(sk.name)}</b>
          <span class="role-badge" style="margin-left:8px;">${escapeHtml(sk.category)}</span>
        </div>
        <div class="row-inline">
          <button class="btn btn-sm" onclick="editSkill('${sk.id}')">${tr("Edit")}</button>
          <button class="btn btn-sm btn-danger" onclick="removeSkill('${sk.id}')">${tr("Delete")}</button>
        </div>
      </div>
      ${sk.description ? `<div style="font-size:12.5px; color:var(--text-muted); margin-bottom:6px;">${escapeHtml(sk.description)}</div>` : ""}
      <details style="font-size:12px; color:var(--text-dim);">
        <summary style="cursor:pointer;">${tr("Show skill instructions")}</summary>
        <div style="margin-top:6px; white-space:pre-wrap; color:var(--text-main); background:var(--bg-app); padding:8px; border-radius:6px;">${escapeHtml(sk.instructions)}</div>
      </details>
    `;
    wrap.appendChild(div);
  });
}

function editSkill(skillId) {
  const raw = state.skills.find((s) => s.id === skillId);
  if (!raw) return;
  const sk = viewSkill(raw);
  document.getElementById("editSkillId").value = sk.id;
  document.getElementById("skillNameInput").value = sk.name;
  document.getElementById("skillCategoryInput").value = sk.category || tr("General");
  document.getElementById("skillDescInput").value = sk.description || "";
  document.getElementById("skillInstructionsInput").value = sk.instructions || "";
  document.getElementById("skillFormTitle").textContent = tr("Editing skill:") + " " + sk.name;
  document.getElementById("btnCancelSkillEdit").style.display = "inline-flex";
}

function resetSkillForm() {
  document.getElementById("editSkillId").value = "";
  document.getElementById("skillNameInput").value = "";
  document.getElementById("skillCategoryInput").value = tr("General");
  document.getElementById("skillDescInput").value = "";
  document.getElementById("skillInstructionsInput").value = "";
  document.getElementById("skillImportPathInput").value = "";
  document.getElementById("skillFormTitle").textContent = tr("+ Add a skill");
  document.getElementById("btnCancelSkillEdit").style.display = "none";
}

async function saveSkillForm() {
  const editId = document.getElementById("editSkillId").value;
  let name = document.getElementById("skillNameInput").value.trim();
  let category = document.getElementById("skillCategoryInput").value.trim() || tr("General");
  let description = document.getElementById("skillDescInput").value.trim();
  let instructions = document.getElementById("skillInstructionsInput").value.trim();
  const rawSkill = state.skills.find((s) => s.id === editId);
  if (rawSkill) {
    const view = viewSkill(rawSkill);
    if (name === view.name) name = rawSkill.name;
    if (category === (view.category || "")) category = rawSkill.category;
    if (description === (view.description || "")) description = rawSkill.description || "";
    if (instructions === (view.instructions || "")) instructions = rawSkill.instructions || "";
  }

  if (!name || !instructions) {
    alert(tr("Enter a skill name and instructions."));
    return;
  }

  if (editId) {
    const updated = await api(`/api/skills/${editId}`, {
      method: "PATCH",
      body: JSON.stringify({ name, category, description, instructions }),
    });
    const idx = state.skills.findIndex((s) => s.id === editId);
    if (idx >= 0) state.skills[idx] = updated;
  } else {
    const created = await api("/api/skills", {
      method: "POST",
      body: JSON.stringify({ name, category, description, instructions }),
    });
    state.skills.push(created);
  }
  resetSkillForm();
  renderSkillsList();
  if (state.activeTaskDetail) syncDrawerHeader();
}

async function removeSkill(skillId) {
  if (!confirm(tr("Delete this skill?"))) return;
  await api(`/api/skills/${skillId}`, { method: "DELETE" });
  state.skills = state.skills.filter((s) => s.id !== skillId);
  renderSkillsList();
  if (state.activeTaskDetail) syncDrawerHeader();
}

async function importSkillFromFile(event) {
  const file = event.target.files?.[0];
  if (!file) return;
  const text = await file.text();
  const fallback = file.name.replace(/\.(md|txt)$/i, "") || tr("Imported skill");
  try {
    const res = await api("/api/skills/import", {
      method: "POST",
      body: JSON.stringify({ markdown: text, fallback_name: fallback }),
    });
    const list = Array.isArray(res.imported) ? res.imported : [res];
    state.skills.push(...list);
    renderSkillsList();
  } catch (err) {
    alert(tr("Could not import the skill:") + " " + err.message);
  } finally {
    event.target.value = "";
  }
}

async function importSkillByPath() {
  const inp = document.getElementById("skillImportPathInput");
  const btn = document.getElementById("btnImportSkillUrl");
  const val = inp.value.trim();
  if (!val) {
    alert(tr("Paste a GitHub link (repository, folder, or SKILL.md) or a file path."));
    return;
  }
  const isUrl = /^https?:\/\//i.test(val);
  if (btn) {
    btn.disabled = true;
    btn.textContent = tr("Loading...");
  }
  try {
    const res = await api("/api/skills/import", {
      method: "POST",
      body: JSON.stringify(isUrl ? { url: val } : { file_path: val }),
    });
    const list = Array.isArray(res.imported) ? res.imported : [res];
    state.skills.push(...list);
    inp.value = "";
    renderSkillsList();
    if (list.length > 1) {
      alert(tr("Imported skills:") + " " + list.length);
    }
  } catch (err) {
    alert(tr("Import error:") + " " + err.message);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = tr("⬇ Import");
    }
  }
}

/* Modal: Agents & Roles Manager */
function openAgentsModal() {
  toggleMobileSidebar(false);
  renderAgentsList();
  resetAgentForm();
  document.getElementById("agentsModal").classList.add("open");
}

function renderAgentsList() {
  const wrap = document.getElementById("agentsListContainer");
  wrap.innerHTML = "";
  const hidden = state.agents.filter((a) => !isEngineEnabled(a.engine));
  state.agents.forEach((raw) => {
    const a = viewAgent(raw);
    if (!isEngineEnabled(a.engine)) return;
    const skillNames = (a.skill_ids || [])
      .map((id) => viewSkill(state.skills.find((s) => s.id === id) || { id }).name)
      .filter(Boolean);
    const dirsInfo = (a.work_dirs || []).length ? `<div style="font-size:11.5px; color:#93c5fd; margin-top:4px;">${tr("Folders:")} ${escapeHtml(a.work_dirs.join(", "))}</div>` : "";
    const skillsInfo = skillNames.length ? `<div style="font-size:11.5px; color:#6ee7b7; margin-top:4px;">${tr("Skills:")} ${escapeHtml(skillNames.join(", "))}</div>` : "";

    const item = document.createElement("div");
    item.style.cssText = "background:var(--bg-surface); border:1px solid var(--border); border-radius:8px; padding:12px;";
    item.innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:6px;">
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
          <b>${escapeHtml(a.name)}</b>
          <span class="engine-tag engine-${a.engine}">${escapeHtml(a.engine)}</span>
          <span class="role-badge">${escapeHtml(getRoleLabel(a.role))}</span>
        </div>
        <div class="row-inline">
          <button class="btn btn-sm" onclick="editAgent('${a.id}')">${tr("Edit")}</button>
          <button class="btn btn-sm btn-danger" onclick="removeAgent('${a.id}')">${tr("Delete")}</button>
        </div>
      </div>
      <div style="font-size:12px; color:var(--text-muted); white-space:pre-wrap;">${escapeHtml(a.system_prompt)}</div>
      ${skillsInfo}
      ${dirsInfo}
    `;
    wrap.appendChild(item);
  });
  if (hidden.length) {
    const note = document.createElement("div");
    note.className = "setup-note";
    note.textContent = tr("Hidden profiles for turned-off models: {count}. They come back when you turn the model on in Settings.").replace("{count}", hidden.length);
    wrap.appendChild(note);
  }
}

function renderAgentFormExtras() {
  renderSkillSelectorChips("agentFormSkillsChips", state.agentFormSkillIds, (skillId) => {
    if (state.agentFormSkillIds.includes(skillId)) {
      state.agentFormSkillIds = state.agentFormSkillIds.filter((x) => x !== skillId);
    } else {
      state.agentFormSkillIds.push(skillId);
    }
    renderAgentFormExtras();
  });
  renderFolderChips("agentFormDirsChips", state.agentFormWorkDirs, (idx) => {
    state.agentFormWorkDirs.splice(idx, 1);
    renderAgentFormExtras();
  });
}

function addAgentFormWorkDir() {
  const inp = document.getElementById("agentFormDirInput");
  const val = inp.value.trim();
  if (!val) return;
  if (!state.agentFormWorkDirs.includes(val)) {
    state.agentFormWorkDirs.push(val);
  }
  inp.value = "";
  renderAgentFormExtras();
}

function onAgentEngineChange() {
  const engine = document.getElementById("newAgentEngine").value;
  const openAiBox = document.getElementById("agentOpenAiFields");
  const cliBox = document.getElementById("agentCliFields");
  if (openAiBox) {
    openAiBox.style.display = engine === "qwen" || engine === "openai_api" ? "block" : "none";
  }
  if (cliBox) {
    cliBox.style.display = engine !== "qwen" && engine !== "openai_api" ? "block" : "none";
  }
}

function applyApiPreset(url) {
  document.getElementById("newAgentApiUrl").value = url;
  document.getElementById("agentApiProbeMsg").textContent = "";
}

async function probeAgentOpenAi() {
  const btn = document.getElementById("btnProbeAgentApi");
  const msg = document.getElementById("agentApiProbeMsg");
  const sel = document.getElementById("agentDetectedModels");
  const url = document.getElementById("newAgentApiUrl").value.trim();
  const key = document.getElementById("newAgentApiKey").value.trim();
  const agentId = document.getElementById("editAgentId").value;

  btn.disabled = true;
  btn.textContent = tr("Checking...");
  msg.textContent = "";
  try {
    const res = await api("/api/agents/probe-openai", {
      method: "POST",
      body: JSON.stringify({ api_base_url: url, api_key: key, agent_id: agentId }),
    });
    if (res.online) {
      const models = res.models || [];
      sel.innerHTML = `<option value="">${tr("Pick a model")} (${models.length})...</option>`;
      models.forEach((m) => {
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        sel.appendChild(opt);
      });
      sel.style.display = models.length ? "inline-block" : "none";
      if (!document.getElementById("newAgentModel").value.trim() && res.recommended) {
        document.getElementById("newAgentModel").value = res.recommended;
      }
      if (agentId) {
        const patch = { api_base_url: res.url || url };
        if (key && key !== "***KEEP***") patch.api_key = key;
        const chosenModel = document.getElementById("newAgentModel").value.trim();
        if (chosenModel) patch.model = chosenModel;
        const updated = await api(`/api/agents/${agentId}`, {
          method: "PATCH",
          body: JSON.stringify(patch),
        });
        const idx = state.agents.findIndex((a) => a.id === agentId);
        if (idx >= 0) state.agents[idx] = updated;
        if (updated.has_api_key) {
          document.getElementById("newAgentApiKey").value = "***KEEP***";
        }
        msg.style.color = "#6ee7b7";
        msg.textContent = `✓ ${tr("Connected and saved")} (${res.url}). ${tr("Models available:")} ${models.length}`;
      } else {
        msg.style.color = "#6ee7b7";
        msg.textContent = `✓ ${tr("Connected")} (${res.url}). ${tr("Models available:")} ${models.length}`;
      }
    } else {
      sel.style.display = "none";
      msg.style.color = "#fca5a5";
      msg.textContent = `✕ ${tr("Connection failed:")} ${res.error || tr("check URL and key")}`;
    }
  } catch (err) {
    msg.style.color = "#fca5a5";
    msg.textContent = `✕ ${tr("Error:")} ${err.message}`;
  } finally {
    btn.disabled = false;
    btn.textContent = tr("Check");
  }
}

function editAgent(agentId) {
  const raw = getAgentById(agentId);
  if (!raw) return;
  const a = viewAgent(raw);
  document.getElementById("editAgentId").value = a.id;
  document.getElementById("newAgentName").value = a.name;
  document.getElementById("newAgentEngine").value = a.engine;
  document.getElementById("newAgentRole").value = a.role || "developer";
  document.getElementById("newAgentModel").value = a.model || "";
  document.getElementById("newAgentPerm").value = a.permission_mode || "ask_approval";
  document.getElementById("newAgentPrompt").value = a.system_prompt || "";
  document.getElementById("newAgentApiUrl").value = raw.api_base_url || "";
  document.getElementById("newAgentApiKey").value = raw.has_api_key ? "***KEEP***" : "";
  document.getElementById("newAgentCliCommand").value = raw.cli_command || "";
  document.getElementById("agentApiProbeMsg").textContent = raw.has_api_key ? "🔑 " + tr("API key saved (leave as is or enter a new one)") : "";
  document.getElementById("agentDetectedModels").style.display = "none";
  state.agentFormSkillIds = [...(a.skill_ids || [])];
  state.agentFormWorkDirs = [...(a.work_dirs || [])];
  document.getElementById("agentFormTitle").textContent = tr("Editing agent:") + " " + a.name;
  document.getElementById("btnCancelAgentEdit").style.display = "inline-flex";
  onAgentEngineChange();
  renderAgentFormExtras();
  document.getElementById("agentEditorBox").scrollIntoView({ behavior: "smooth" });
}

function resetAgentForm() {
  document.getElementById("editAgentId").value = "";
  document.getElementById("newAgentName").value = "";
  const fallbackEngine = activeEngineCatalog().find((engine) => isEngineEnabled(engine.id));
  document.getElementById("newAgentEngine").value = fallbackEngine ? fallbackEngine.id : "qwen";
  document.getElementById("newAgentRole").value = "developer";
  document.getElementById("newAgentModel").value = "";
  document.getElementById("newAgentPerm").value = "ask_approval";
  document.getElementById("newAgentPrompt").value = "";
  document.getElementById("newAgentApiUrl").value = "";
  document.getElementById("newAgentApiKey").value = "";
  document.getElementById("newAgentCliCommand").value = "";
  document.getElementById("agentApiProbeMsg").textContent = "";
  document.getElementById("agentDetectedModels").style.display = "none";
  document.getElementById("agentFormDirInput").value = "";
  state.agentFormSkillIds = [];
  state.agentFormWorkDirs = [];
  document.getElementById("agentFormTitle").textContent = tr("+ Create a specialist agent");
  document.getElementById("btnCancelAgentEdit").style.display = "none";
  onAgentEngineChange();
  renderAgentFormExtras();
}

async function saveAgentForm() {
  const editId = document.getElementById("editAgentId").value;
  let name = document.getElementById("newAgentName").value.trim();
  const engine = document.getElementById("newAgentEngine").value;
  const role = document.getElementById("newAgentRole").value;
  const model = document.getElementById("newAgentModel").value.trim();
  const permission_mode = document.getElementById("newAgentPerm").value;
  const api_base_url = document.getElementById("newAgentApiUrl").value.trim();
  const api_key = document.getElementById("newAgentApiKey").value.trim();
  const cli_command = document.getElementById("newAgentCliCommand").value.trim();
  let system_prompt = document.getElementById("newAgentPrompt").value.trim();
  const rawAgent = state.agents.find((a) => a.id === editId);
  if (rawAgent) {
    const view = viewAgent(rawAgent);
    if (name === view.name) name = rawAgent.name;
    if (system_prompt === (view.system_prompt || "")) system_prompt = rawAgent.system_prompt || "";
  }

  const pendingDir = document.getElementById("agentFormDirInput").value.trim();
  if (pendingDir && !state.agentFormWorkDirs.includes(pendingDir)) {
    state.agentFormWorkDirs.push(pendingDir);
  }

  if (!name) {
    alert(tr("Enter an agent name."));
    return;
  }

  const payload = {
    name,
    engine,
    role,
    model,
    permission_mode,
    system_prompt,
    api_base_url,
    api_key,
    cli_command,
    skill_ids: state.agentFormSkillIds,
    work_dirs: state.agentFormWorkDirs,
  };

  if (editId) {
    const updated = await api(`/api/agents/${editId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
    const idx = state.agents.findIndex((a) => a.id === editId);
    if (idx >= 0) state.agents[idx] = updated;
  } else {
    const created = await api("/api/agents", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.agents.push(created);
  }

  populateAgentDropdowns();
  renderBoard();
  renderAgentsList();
  resetAgentForm();
  if (state.activeTaskDetail) syncDrawerHeader();
}

async function removeAgent(agentId) {
  if (!confirm(tr("Delete this agent profile?"))) return;
  await api(`/api/agents/${agentId}`, { method: "DELETE" });
  state.agents = state.agents.filter((a) => a.id !== agentId);
  populateAgentDropdowns();
  renderAgentsList();
  renderBoard();
}

/* Modal: Settings, QR & Internet Tunnel */
let remoteAccessData = null;

let updateInfo = null;

function updateCodeText(info) {
  const code = info && info.code;
  if (code === "dirty") return tr("This folder has uncommitted changes to tracked files. Commit or stash them, then update. The board will not discard your changes.");
  if (code === "diverged") return tr("History has diverged from {branch}. Fast-forward only. The board will not merge or discard local commits.").replace("{branch}", info.branch || "main");
  if (code === "busy") return tr("An agent is still running. The update waits until the run finishes.");
  if (code === "auth") return tr("GitHub rejected the token (HTTP 401). Add a token in Settings for a private repository.");
  if (code === "network") return tr("No network connection. Check the internet and try again.");
  if (code === "wrong_branch") return info.message || tr("Updates fast-forward only the configured branch and will not switch branches.");
  if (code === "available") return tr("An update is available.");
  if (code === "up_to_date") return tr("Already up to date ({version}).").replace("{version}", info.version || "");
  if (info && info.notice && info.notice.version) return tr("Updated to {version}.").replace("{version}", info.notice.version);
  return (info && info.message) || "";
}

function renderUpdateStatus(info) {
  updateInfo = info || null;
  if (!info) return;
  const versionEl = document.getElementById("updateVersion");
  if (versionEl) {
    versionEl.textContent = info.commit ? `${info.version} (${info.commit})` : info.version || "—";
  }
  const last = document.getElementById("updateLastCheck");
  if (last) {
    if (info.last_check) {
      const when = new Date(info.last_check);
      last.textContent = Number.isNaN(when.getTime()) ? info.last_check : when.toLocaleString();
    } else {
      last.textContent = tr("Never checked");
    }
  }
  const autoCheck = document.getElementById("setUpdateAutoCheck");
  if (autoCheck) autoCheck.checked = info.auto_check !== false;
  const autoInstall = document.getElementById("setUpdateAutoInstall");
  if (autoInstall) autoInstall.checked = Boolean(info.auto_install);
  const hours = document.getElementById("setUpdateHours");
  if (hours && info.interval_hours) hours.value = String(info.interval_hours);
  const token = document.getElementById("setGithubToken");
  if (token && info.has_github_token && !token.value) token.placeholder = tr("Token saved (leave blank to keep it)");
  const message = document.getElementById("updateMessage");
  if (message) message.textContent = updateCodeText(info);
  const log = document.getElementById("updateChangelog");
  const lines = (info.notice && info.notice.changelog) || info.changelog || [];
  if (log) {
    log.style.display = lines.length ? "block" : "none";
    log.textContent = lines.join("\n");
  }
  const installBtn = document.getElementById("btnInstallUpdate");
  if (installBtn) installBtn.style.display = info.available ? "inline-flex" : "none";
  const rollbackBtn = document.getElementById("btnRollbackUpdate");
  if (rollbackBtn) rollbackBtn.style.display = info.backup_available ? "inline-flex" : "none";
  renderUpdateBanner(info);
}

function renderUpdateBanner(info) {
  const banner = document.getElementById("updateBanner");
  if (!banner) return;
  if (info.notice && info.notice.version) {
    const lines = (info.notice.changelog || []).slice(0, 6).join(" · ");
    banner.style.display = "flex";
    banner.innerHTML = `<span>${escapeHtml(tr("Updated to {version}.").replace("{version}", info.notice.version))}${lines ? " — " + escapeHtml(lines) : ""}</span><button class="btn btn-sm" type="button" onclick="dismissUpdateNotice()">${escapeHtml(tr("Dismiss"))}</button>`;
    return;
  }
  if (info.available || info.code === "dirty" || info.code === "busy") {
    banner.style.display = "flex";
    const label = info.code === "busy"
      ? tr("Update ready. It will install when the board is idle.")
      : info.code === "dirty"
      ? tr("This folder has uncommitted changes to tracked files. Commit or stash them, then update. The board will not discard your changes.")
      : tr("An update is available.");
    banner.innerHTML = `<span>${escapeHtml(label)}</span><button class="btn btn-sm btn-primary" type="button" onclick="installUpdate()">${escapeHtml(tr("Install update"))}</button>`;
    return;
  }
  banner.style.display = "none";
  banner.innerHTML = "";
}

async function refreshUpdateStatus() {
  try {
    renderUpdateStatus(await api("/api/updates"));
  } catch (_) {}
}

async function saveUpdatePrefs() {
  const body = {
    auto_check: document.getElementById("setUpdateAutoCheck").checked,
    auto_install: document.getElementById("setUpdateAutoInstall").checked,
    interval_hours: Number(document.getElementById("setUpdateHours").value || 6),
  };
  const token = document.getElementById("setGithubToken").value.trim();
  if (token) body.github_token = token;
  const info = await api("/api/updates/settings", { method: "PUT", body: JSON.stringify(body) });
  document.getElementById("setGithubToken").value = "";
  renderUpdateStatus(info);
}

async function checkForUpdates() {
  const btn = document.getElementById("btnCheckUpdates");
  if (btn) btn.disabled = true;
  const message = document.getElementById("updateMessage");
  if (message) message.textContent = tr("Checking for updates...");
  try {
    await saveUpdatePrefs();
    renderUpdateStatus(await api("/api/updates/check", { method: "POST", timeoutMs: 180000 }));
  } catch (err) {
    if (message) message.textContent = tr("Could not check for updates: {error}").replace("{error}", err.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function sleepMs(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForBoardRestart(info) {
  if (!info || !info.restarting) return;
  const message = document.getElementById("updateMessage");
  if (message) message.textContent = tr("The board will restart.");
  await sleepMs(700);
  const deadline = Date.now() + 90000;
  let sawDown = false;
  while (Date.now() < deadline) {
    if (message) message.textContent = tr("Waiting for the board to come back...");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 1500);
    try {
      const resp = await fetch("/api/bootstrap", { cache: "no-store", signal: controller.signal });
      if (resp.ok && sawDown) {
        location.reload();
        return;
      }
    } catch (_) {
      sawDown = true;
    } finally {
      clearTimeout(timer);
    }
    await sleepMs(500);
  }
}

async function installUpdate() {
  const message = document.getElementById("updateMessage");
  if (message) message.textContent = tr("Installing update...");
  try {
    const info = await api("/api/updates/install", { method: "POST", timeoutMs: 180000, body: JSON.stringify({ restart: true }) });
    renderUpdateStatus(info);
    await waitForBoardRestart(info);
  } catch (err) {
    if (message) message.textContent = err.message;
  }
}

async function rollbackUpdate() {
  const message = document.getElementById("updateMessage");
  try {
    const info = await api("/api/updates/rollback", { method: "POST", timeoutMs: 180000, body: JSON.stringify({ restart: true }) });
    renderUpdateStatus(info);
    await waitForBoardRestart(info);
  } catch (err) {
    if (message) message.textContent = err.message;
  }
}

async function dismissUpdateNotice() {
  renderUpdateStatus(await api("/api/updates/dismiss", { method: "POST" }));
}

async function openSettingsModal() {
  toggleMobileSidebar(false);
  const s = state.bootstrapSettings;
  document.getElementById("setLmUrl").value = s.lm_studio_url || "http://127.0.0.1:8080/v1";
  document.getElementById("setQwenModel").value = s.default_qwen_model || "";
  document.getElementById("setAgyBin").value = s.agy_bin || "";
  document.getElementById("setCursorBin").value = s.cursor_agent_bin || "";
  document.getElementById("setClaudeBin").value = s.claude_bin || "";
  document.getElementById("setCodexBin").value = s.codex_bin || "";
  const limits = s.concurrency || {};
  const conc = (id, key, fallback) => {
    const input = document.getElementById(id);
    if (input) input.value = String(limits[key] || fallback);
  };
  conc("setConcLocal", "local", 1);
  conc("setConcOpenai", "openai_api", 3);
  conc("setConcCursor", "cursor", 2);
  conc("setConcClaude", "claude", 2);
  conc("setConcCodex", "codex", 2);
  conc("setConcAgy", "antigravity", 2);
  conc("setConcCustom", "custom_cli", 1);
  const langSelect = document.getElementById("setUiLanguage");
  if (langSelect) langSelect.value = document.documentElement.dataset.langChoice || "auto";
  const trustLan = document.getElementById("setTrustLan");
  if (trustLan) trustLan.checked = s.trust_lan === true || s.trust_lan === "1" || s.trust_lan === 1;
  const notifyBox = document.getElementById("setNotifyInbox");
  if (notifyBox) notifyBox.checked = localStorage.getItem("aicc_notify") === "1";

  document.getElementById("settingsModal").classList.add("open");
  refreshDiagnostics();
  await refreshRemoteAccessInfo();
  await refreshUpdateStatus();
  refreshBackups();
}

async function refreshRemoteAccessInfo() {
  try {
    remoteAccessData = await api("/api/remote-access");
    applyRemoteAccessUi(remoteAccessData);
  } catch (_) {}
}

function applyRemoteAccessUi(info) {
  remoteAccessData = info;
  const sel = document.getElementById("lanEntrySelect");
  sel.innerHTML = "";
  const entries = info.lan_entries || [];
  if (!entries.length) {
    const opt = document.createElement("option");
    opt.value = "0";
    opt.textContent = info.local_url;
    sel.appendChild(opt);
    document.getElementById("lanQrBox").innerHTML = "";
    const lnk = document.getElementById("lanActiveLink");
    lnk.href = info.local_url;
    lnk.textContent = info.local_url;
  } else {
    entries.forEach((e, idx) => {
      const opt = document.createElement("option");
      opt.value = String(idx);
      opt.textContent = `${e.url} (${e.kind})`;
      sel.appendChild(opt);
    });
    renderSelectedLanQr();
  }

  document.getElementById("remoteTokenPreview").textContent = info.access_token || "";

  const t = info.tunnel || {};
  const badge = document.getElementById("tunnelStatusBadge");
  const btn = document.getElementById("btnToggleTunnel");
  const zone = document.getElementById("tunnelActiveZone");

  if (t.running && t.auth_url) {
    badge.textContent = tr("● Online") + ` (${t.provider})`;
    badge.style.background = "rgba(16, 185, 129, 0.2)";
    badge.style.color = "#6ee7b7";
    btn.textContent = tr("■ Turn off");
    btn.className = "btn btn-danger";
    zone.style.display = "flex";
    document.getElementById("tunnelQrBox").innerHTML = t.qr_svg || "";
    const tLink = document.getElementById("tunnelActiveLink");
    tLink.href = t.auth_url;
    tLink.textContent = t.public_url;
  } else {
    badge.textContent = t.running ? tr("Connecting...") : tr("Off");
    badge.style.background = "rgba(148, 163, 184, 0.15)";
    badge.style.color = "var(--text-muted)";
    btn.textContent = tr("🌐 Turn on");
    btn.className = "btn btn-primary";
    zone.style.display = "none";
  }
}

function renderSelectedLanQr() {
  if (!remoteAccessData || !remoteAccessData.lan_entries?.length) return;
  const idx = parseInt(document.getElementById("lanEntrySelect").value || "0", 10) || 0;
  const entry = remoteAccessData.lan_entries[idx] || remoteAccessData.lan_entries[0];
  document.getElementById("lanQrBox").innerHTML = entry.qr_svg || "";
  const lnk = document.getElementById("lanActiveLink");
  lnk.href = entry.url;
  lnk.textContent = entry.url;
}

async function toggleInternetTunnel() {
  const btn = document.getElementById("btnToggleTunnel");
  const isRunning = remoteAccessData?.tunnel?.running;
  const provider = document.getElementById("tunnelProviderSelect").value;
  btn.disabled = true;
  btn.textContent = isRunning ? tr("Stopping...") : tr("Starting (~5s)...");
  try {
    const info = isRunning
      ? await api("/api/tunnel/stop", { method: "POST" })
      : await api("/api/tunnel/start", {
          method: "POST",
          body: JSON.stringify({ provider }),
        });
    applyRemoteAccessUi(info);
    if (!isRunning && info.tunnel?.error) {
      alert(info.tunnel.error);
    }
  } catch (err) {
    alert(tr("Tunnel error:") + " " + err.message);
  } finally {
    btn.disabled = false;
  }
}

async function rotateAccessToken() {
  if (!confirm(tr("Generate a new secret key? The old Internet QR code will stop working."))) return;
  const info = await api("/api/remote-access/rotate-token", { method: "POST" });
  applyRemoteAccessUi(info);
}

async function copyTextValue(val) {
  if (!val) return;
  try {
    await navigator.clipboard.writeText(val);
  } catch (_) {}
}

async function saveTrustLan(checked) {
  await api("/api/settings", {
    method: "PUT",
    body: JSON.stringify({ trust_lan: checked ? "1" : "0" }),
  });
  if (state.bootstrapSettings) state.bootstrapSettings.trust_lan = checked ? "1" : "0";
  await refreshRemoteAccessInfo();
}

async function refreshBackups() {
  const host = document.getElementById("backupList");
  if (!host) return;
  try {
    const data = await api("/api/backups");
    const keep = document.getElementById("setBackupKeep");
    if (keep && document.activeElement !== keep) keep.value = String(data.keep || 7);
    const rows = data.backups || [];
    host.innerHTML = rows.length
      ? rows
          .map(
            (item) =>
              `<div class="row-inline" style="justify-content: space-between;"><span>${escapeHtml(item.name)}</span><button class="btn btn-sm" type="button" data-backup="${escapeHtml(item.name)}">${escapeHtml(tr("Restore"))}</button></div>`
          )
          .join("")
      : `<span style="color: var(--text-muted);">${escapeHtml(tr("No backups yet."))}</span>`;
    host.querySelectorAll("[data-backup]").forEach((button) => {
      button.onclick = () => restoreBackup(button.getAttribute("data-backup"));
    });
  } catch (err) {
    host.textContent = err.message;
  }
}

async function createBackup() {
  const keep = document.getElementById("setBackupKeep");
  if (keep) {
    await api("/api/settings", { method: "PUT", body: JSON.stringify({ backup_keep: keep.value }) });
  }
  await api("/api/backups", { method: "POST" });
  await refreshBackups();
}

async function restoreBackup(name) {
  if (!name) return;
  if (!confirm(tr("Restore this backup? A new backup is written first. Running agents must be stopped."))) return;
  try {
    await api("/api/backups/restore", { method: "POST", body: JSON.stringify({ name, confirm: true }) });
    location.reload();
  } catch (err) {
    alert(err.message);
  }
}

async function downloadDiagnostics() {
  const response = await fetch("/api/diagnostics/download");
  if (!response.ok) {
    alert(tr("Could not download diagnostics."));
    return;
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "aicc-diagnostics.zip";
  link.click();
  URL.revokeObjectURL(url);
}

async function saveSettings() {
  const payload = {
    lm_studio_url: document.getElementById("setLmUrl").value.trim(),
    default_qwen_model: document.getElementById("setQwenModel").value.trim(),
    agy_bin: document.getElementById("setAgyBin").value.trim(),
    cursor_agent_bin: document.getElementById("setCursorBin").value.trim(),
    claude_bin: document.getElementById("setClaudeBin").value.trim(),
    codex_bin: document.getElementById("setCodexBin").value.trim(),
    trust_lan: document.getElementById("setTrustLan") && document.getElementById("setTrustLan").checked ? "1" : "0",
    concurrency_local: document.getElementById("setConcLocal").value,
    concurrency_openai_api: document.getElementById("setConcOpenai").value,
    concurrency_cursor: document.getElementById("setConcCursor").value,
    concurrency_claude: document.getElementById("setConcClaude").value,
    concurrency_codex: document.getElementById("setConcCodex").value,
    concurrency_antigravity: document.getElementById("setConcAgy").value,
    concurrency_custom_cli: document.getElementById("setConcCustom").value,
  };
  await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
  Object.assign(state.bootstrapSettings, payload);
  await refreshDiagnostics();
  closeModal("settingsModal");
}

async function openExternal(action) {
  if (!state.activeProjectId) return;
  try {
    await api(`/api/projects/${state.activeProjectId}/open`, {
      method: "POST",
      body: JSON.stringify({ action }),
    });
  } catch (err) {
    if (err.code === "folder_missing") {
      openGitModal();
      return;
    }
    alert(tr("Could not open:") + " " + err.message);
  }
}

function periodSince(days) {
  const count = Number(days);
  if (!count) return "";
  return new Date(Date.now() - count * 86400000).toISOString();
}

function formatDuration(ms) {
  if (ms === null || ms === undefined || ms === "") return "—";
  const seconds = Number(ms) / 1000;
  if (!Number.isFinite(seconds)) return "—";
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const minutes = Math.floor(seconds / 60);
  return `${minutes}m ${Math.round(seconds % 60)}s`;
}

async function openRunHistory() {
  document.getElementById("runsModal").classList.add("open");
  await refreshRunHistory();
}

async function refreshRunHistory() {
  const projectId = state.activeProjectId || "";
  const since = periodSince(document.getElementById("runsPeriod").value);
  const query = new URLSearchParams();
  if (projectId) query.set("project_id", projectId);
  if (since) query.set("since", since);
  const suffix = query.toString() ? `?${query.toString()}` : "";
  const stats = await api(`/api/runs/stats${suffix}`);
  const listed = await api(`/api/runs${suffix}`);
  const summary = document.getElementById("runsSummary");
  const rate = stats.success_rate === null || stats.success_rate === undefined
    ? "—"
    : `${Math.round(stats.success_rate * 100)}%`;
  const bits = [
    [tr("Runs"), String(stats.runs || 0)],
    [tr("Success rate"), rate],
    [tr("Total time"), formatDuration(stats.duration_ms)],
    [tr("Tokens in"), stats.tokens_in === null || stats.tokens_in === undefined ? "—" : String(stats.tokens_in)],
    [tr("Tokens out"), stats.tokens_out === null || stats.tokens_out === undefined ? "—" : String(stats.tokens_out)],
    [tr("Cost"), stats.cost === null || stats.cost === undefined ? "—" : String(stats.cost)],
  ];
  summary.innerHTML = bits
    .map(([label, value]) => `<span><b>${escapeHtml(label)}</b> ${escapeHtml(value)}</span>`)
    .join("");
  const groups = document.getElementById("runsByEngine");
  const rows = stats.by_engine || [];
  groups.innerHTML = rows.length
    ? rows
        .map((row) => {
          const name = [row.engine, row.model].filter(Boolean).join(" · ");
          const groupRate = row.finished ? `${Math.round((row.done_count / row.finished) * 100)}%` : "—";
          return `<div>${escapeHtml(name || tr("Unknown"))}: ${row.runs} · ${escapeHtml(groupRate)} · ${escapeHtml(formatDuration(row.duration_ms))}</div>`;
        })
        .join("")
    : "";
  const table = document.getElementById("runsTable");
  const runs = listed.runs || [];
  if (!runs.length) {
    table.innerHTML = `<div style="color: var(--text-muted);">${escapeHtml(tr("No runs yet"))}</div>`;
    return;
  }
  const head = ["Started", "Task", "Engine", "Model", "Status", "Duration", "Tokens in", "Tokens out", "Cost"]
    .map((label) => `<th style="text-align:left; padding: 4px 8px;">${escapeHtml(tr(label))}</th>`)
    .join("");
  const body = runs
    .map((run) => {
      const cells = [
        (run.started_at || run.created_at || "").replace("T", " ").slice(0, 19),
        run.task_title || run.task_id,
        run.engine,
        run.model,
        tr({ queued: "Queued", running: "Running", paused: "Paused", done: "Done", error: "Error", stopped: "Stopped" }[run.status] || run.status),
        formatDuration(run.duration_ms),
        run.tokens_in === null || run.tokens_in === undefined ? "—" : String(run.tokens_in),
        run.tokens_out === null || run.tokens_out === undefined ? "—" : String(run.tokens_out),
        run.cost === null || run.cost === undefined ? "—" : String(run.cost),
      ];
      return `<tr>${cells.map((cell) => `<td style="padding: 4px 8px;">${escapeHtml(cell)}</td>`).join("")}</tr>`;
    })
    .join("");
  table.innerHTML = `<table style="width:100%; border-collapse: collapse; font-size: 12.5px;"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}

const INBOX_KIND = {
  approval: "Approval",
  review: "In review",
  awaiting_merge: "Waiting to merge",
  paused: "Paused",
  error: "Error",
};

function notifyWaiting(title, body) {
  if (localStorage.getItem("aicc_notify") !== "1") return;
  if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
  try {
    new Notification(title, { body: body || "" });
  } catch (_) {}
}

async function toggleInboxNotifications(enabled) {
  if (!enabled) {
    localStorage.setItem("aicc_notify", "0");
    return;
  }
  if (typeof Notification === "undefined") {
    alert(tr("This browser cannot show notifications."));
    const box = document.getElementById("setNotifyInbox");
    if (box) box.checked = false;
    return;
  }
  const permission = await Notification.requestPermission();
  const ok = permission === "granted";
  localStorage.setItem("aicc_notify", ok ? "1" : "0");
  const box = document.getElementById("setNotifyInbox");
  if (box) box.checked = ok;
}

async function refreshInbox() {
  try {
    const data = await api("/api/inbox");
    state.inbox = data;
    const badge = document.getElementById("inboxBadge");
    if (badge) {
      badge.textContent = String(data.count || 0);
      badge.style.display = data.count ? "inline-flex" : "none";
    }
    if (document.getElementById("inboxModal")?.classList.contains("open")) renderInboxList();
  } catch (_) {}
}

function renderInboxList() {
  const host = document.getElementById("inboxList");
  if (!host) return;
  const items = state.inbox?.items || [];
  if (!items.length) {
    host.innerHTML = `<div style="color: var(--text-muted);">${escapeHtml(tr("Nothing is waiting."))}</div>`;
    return;
  }
  host.innerHTML = items
    .map((item, index) => {
      const actions = item.kind === "approval"
        ? `<button class="btn btn-sm btn-primary" type="button" data-inbox-approve="${index}">${escapeHtml(tr("Approve"))}</button>
           <button class="btn btn-sm" type="button" data-inbox-reject="${index}">${escapeHtml(tr("Reject"))}</button>`
        : "";
      return `<div class="row-inline" style="justify-content: space-between; gap: 8px; padding: 8px 0; border-bottom: 1px solid var(--border);">
        <button class="btn btn-ghost" type="button" data-inbox-open="${index}" style="text-align:left; flex:1;">
          <b>${escapeHtml(tr(INBOX_KIND[item.kind] || item.kind))}</b>
          ${escapeHtml(item.project_name || "")} · ${escapeHtml(item.task_title || item.summary || "")}
        </button>
        <span class="row-inline">${actions}</span>
      </div>`;
    })
    .join("");
  host.querySelectorAll("[data-inbox-open]").forEach((button) => {
    button.onclick = () => openInboxItem(items[Number(button.dataset.inboxOpen)]);
  });
  host.querySelectorAll("[data-inbox-approve]").forEach((button) => {
    button.onclick = (event) => {
      event.stopPropagation();
      decideInboxApproval(items[Number(button.dataset.inboxApprove)], true);
    };
  });
  host.querySelectorAll("[data-inbox-reject]").forEach((button) => {
    button.onclick = (event) => {
      event.stopPropagation();
      decideInboxApproval(items[Number(button.dataset.inboxApprove) || Number(button.dataset.inboxReject)], false);
    };
  });
}

async function openInbox() {
  document.getElementById("inboxModal").classList.add("open");
  await refreshInbox();
}

async function openInboxItem(item) {
  if (!item) return;
  closeModal("inboxModal");
  if (item.project_id && item.project_id !== state.activeProjectId) {
    await selectProject(item.project_id);
  }
  if (item.task_id) await openTaskDrawer(item.task_id);
}

async function decideInboxApproval(item, approved) {
  if (!item?.approval_id) return;
  await api(`/api/approvals/${item.approval_id}/resolve`, {
    method: "POST",
    body: JSON.stringify({ approved, note: "" }),
  });
  await refreshInbox();
}

function closeModal(id) {
  if (id === "setupModal" && state.setupLocked) return;
  document.getElementById(id).classList.remove("open");
}

async function openSetupWizard(locked) {
  state.setupLocked = Boolean(locked);
  const cancel = document.getElementById("setupCancelBtn");
  if (cancel) cancel.style.display = state.setupLocked ? "none" : "inline-flex";
  document.getElementById("setupModal").classList.add("open");
  if (!state.diagnostics) {
    try {
      state.diagnostics = await api("/api/diagnostics");
    } catch (_) {
      state.diagnostics = {};
    }
  }
  renderSetupForm(state.diagnostics || {});
}

function renderSetupForm(diag) {
  const catalog = activeEngineCatalog();
  const saved = new Set(state.bootstrapSettings.enabled_engines || []);
  const list = document.getElementById("setupEngineList");
  list.innerHTML = "";
  catalog.forEach((engine) => {
    const available = Boolean((diag[engine.id] || {}).available);
    const checked = state.bootstrapSettings.setup_complete ? saved.has(engine.id) : available;
    const label = document.createElement("label");
    label.className = "setup-choice";
    label.innerHTML = `
      <input type="checkbox" name="setupEngine" value="${escapeHtml(engine.id)}" ${checked ? "checked" : ""} />
      <span>
        <b>${escapeHtml(tr(engine.label))}</b>
        <small>${escapeHtml(tr(engine.hint || ""))} ${available ? tr("Found on this computer.") : tr("Not found on this computer yet. You can turn it on in advance.")}</small>
      </span>
    `;
    label.querySelector("input").addEventListener("change", () => renderSetupQwenModels(diag));
    list.appendChild(label);
  });
  renderSetupQwenModels(diag);
}

function renderSetupQwenModels(diag) {
  const box = document.getElementById("setupQwenModels");
  const qwen = document.querySelector('input[name="setupEngine"][value="qwen"]');
  if (!box || !qwen || !qwen.checked) {
    if (box) box.innerHTML = "";
    return;
  }
  const models = (diag.qwen && diag.qwen.models) || [];
  if (!models.length) {
    box.innerHTML = `<p class="setup-note">${tr("The local server did not answer. You can turn Qwen on now and set the model name in Settings when the server is up.")}</p>`;
    return;
  }
  const saved = new Set(state.bootstrapSettings.enabled_qwen_models || []);
  const useSaved = state.bootstrapSettings.setup_complete && saved.size > 0;
  box.innerHTML = `<p class="setup-note">${tr("Pick the local models. The first checked model becomes the default.")}</p>`;
  models.forEach((name) => {
    const checked = useSaved ? saved.has(name) : true;
    const label = document.createElement("label");
    label.className = "setup-choice";
    label.innerHTML = `
      <input type="checkbox" name="setupQwenModel" value="${escapeHtml(name)}" ${checked ? "checked" : ""} />
      <span><b>${escapeHtml(name)}</b></span>
    `;
    box.appendChild(label);
  });
}

async function saveSetupChoice() {
  const engines = [...document.querySelectorAll('input[name="setupEngine"]:checked')].map((el) => el.value);
  if (!engines.length) {
    alert(tr("Pick at least one model."));
    return;
  }
  const qwenModels = [...document.querySelectorAll('input[name="setupQwenModel"]:checked')].map((el) => el.value);
  try {
    const saved = await api("/api/setup", {
      method: "POST",
      body: JSON.stringify({ engines, qwen_models: qwenModels }),
    });
    state.bootstrapSettings.setup_complete = true;
    state.bootstrapSettings.enabled_engines = saved.enabled_engines || engines;
    state.bootstrapSettings.enabled_qwen_models = saved.enabled_qwen_models || [];
    if (saved.default_qwen_model) state.bootstrapSettings.default_qwen_model = saved.default_qwen_model;
    state.setupLocked = false;
    document.getElementById("setupModal").classList.remove("open");
    renderEngineChrome();
    populateAgentDropdowns();
    renderBoard();
    if (state.diagnostics) applyEngineDiagnostics(state.diagnostics);
  } catch (err) {
    alert(err.message);
  }
}

function handleBackdropClick(event, id, fn) {
  if (event.target.id === id) fn();
}

function toggleMobileSidebar(forceState) {
  const sb = document.getElementById("sidebar");
  const bd = document.getElementById("mobileSidebarBackdrop");
  const shouldOpen = typeof forceState === "boolean" ? forceState : !sb.classList.contains("mobile-open");
  sb.classList.toggle("mobile-open", shouldOpen);
  if (bd) bd.classList.toggle("open", shouldOpen);
}

window.addEventListener("DOMContentLoaded", initApp);
