const state = {
  settings: {},
  workspace: "",
  currentBrowseDir: "",
  currentConvId: null,
  currentRunId: null,
  editingFilePath: null,
  pendingImages: [], // [{name, b64}]
  pendingAttachments: [], // [{name, kind, text, size}]
  isStreaming: false,
  pinnedTooltipEl: null,
  openTabs: [], // [{id, type: 'file'|'task', title, path, content, ok}]
  activeTabId: null,
  convFiles: [], // [{path, name, action}]
  convTasks: [], // [{id, name, label, ok, output, arguments}]
  ollamaModels: [],
  behaviors: [],
  editingBehaviorId: null,
  editingBehaviorOrigFile: "",
  modelRecommendations: null,
  activeTipsCat: "popular",
};

const DESIGN_DEFAULTS = { theme: "dark", uiFont: 13.5, codeFont: 12.5 };

function loadDesignPrefs() {
  let prefs = { ...DESIGN_DEFAULTS };
  try {
    const raw = localStorage.getItem("localgravity_design");
    if (raw) prefs = { ...prefs, ...JSON.parse(raw) };
  } catch (_) {}
  applyDesignPrefs(prefs, false);
}

function applyDesignPrefs(prefs, save = true) {
  const theme = prefs.theme === "light" ? "light" : "dark";
  const uiFont = Number(prefs.uiFont) || 13.5;
  const codeFont = Number(prefs.codeFont) || 12.5;
  document.documentElement.setAttribute("data-theme", theme);
  document.documentElement.style.setProperty("--ui-font-size", `${uiFont}px`);
  document.documentElement.style.setProperty("--code-font-size", `${codeFont}px`);

  if ($("btnThemeDark")) $("btnThemeDark").classList.toggle("active", theme === "dark");
  if ($("btnThemeLight")) $("btnThemeLight").classList.toggle("active", theme === "light");
  if ($("rngUiFont")) $("rngUiFont").value = String(uiFont);
  if ($("uiFontSizeVal")) $("uiFontSizeVal").textContent = `${uiFont}px`;
  if ($("rngCodeFont")) $("rngCodeFont").value = String(codeFont);
  if ($("codeFontSizeVal")) $("codeFontSizeVal").textContent = `${codeFont}px`;

  if (save) {
    try {
      localStorage.setItem("localgravity_design", JSON.stringify({ theme, uiFont, codeFont }));
    } catch (_) {}
  }
}

// ---------------------------------------------------------------------------
// Antigravity-style Conversation Files & Tasks Viewer (Tabs + Activity List)
// ---------------------------------------------------------------------------

function normalizeFilePath(p) {
  if (!p) return "";
  const s = String(p).trim();
  if (/^[a-zA-Z]:[\\/]/.test(s) || s.startsWith("\\\\")) return s;
  const base = (state.workspace || "").replace(/[\\/]+$/, "");
  return base ? `${base}\\${s.replace(/^[.\\/]+/, "").replace(/\//g, "\\")}` : s;
}

function registerConversationToolRecord(tc) {
  if (!tc || !tc.name) return;
  const args = tc.arguments || {};
  const tname = tc.name;

  // Track files touched in this conversation (including generated media)
  if (["write_file", "edit_file", "read_file", "download_file", "generate_image", "generate_video", "generate_audio"].includes(tname)) {
    const rawPath = tc.saved_path || args.path || args.destination || "";
    if (rawPath) {
      const fullPath = normalizeFilePath(rawPath);
      const name = fullPath.split(/[\\/]/).pop() || fullPath;
      const existing = state.convFiles.find((f) => f.path.toLowerCase() === fullPath.toLowerCase());
      if (!existing) {
        state.convFiles.unshift({ path: fullPath, name, action: tname });
      } else {
        existing.action = tname;
      }
    }
  }

  // Track task/tool execution
  const labelArg = args.command || args.query || args.url || args.path || args.role || "";
  const shortLabel = labelArg ? `${tname}: ${String(labelArg).slice(0, 48)}` : tname;
  const taskId = tc.id || `task_${state.convTasks.length}_${Date.now()}`;
  const existingTask = state.convTasks.find((t) => t.id === taskId);
  const taskObj = {
    id: taskId,
    name: tname,
    label: shortLabel,
    ok: tc.ok !== false,
    arguments: args,
    output: tc.output || "",
  };
  if (existingTask) {
    Object.assign(existingTask, taskObj);
  } else {
    state.convTasks.unshift(taskObj);
  }
  renderConversationActivity();
}

function rebuildConversationActivityFromMessages(msgs) {
  state.convFiles = [];
  state.convTasks = [];
  (msgs || []).forEach((m) => {
    (m.tool_calls || []).forEach((tc) => registerConversationToolRecord(tc));
  });
  renderConversationActivity();
}

function renderConversationActivity() {
  const filesEl = $("convFilesList");
  const tasksEl = $("convTasksList");
  if (!filesEl || !tasksEl) return;

  if (!state.convFiles.length) {
    filesEl.innerHTML = '<div class="muted-label empty-hint">Nenhum arquivo alterado nesta conversa.</div>';
  } else {
    filesEl.innerHTML = "";
    state.convFiles.forEach((f) => {
      const item = document.createElement("div");
      const isActive = state.activeTabId === `file:${f.path}`;
      item.className = "ag-item" + (isActive ? " active" : "");
      item.title = `${f.path} (${f.action})`;
      item.innerHTML = `<span class="ag-dot file"></span><span class="ag-item-label">${escapeHtml(f.name)}</span>`;
      item.onclick = () => openFileInEditor(f.path);
      filesEl.appendChild(item);
    });
  }

  if (!state.convTasks.length) {
    tasksEl.innerHTML = '<div class="muted-label empty-hint">Nenhuma tarefa registrada ainda.</div>';
  } else {
    tasksEl.innerHTML = "";
    state.convTasks.slice(0, 40).forEach((t) => {
      const item = document.createElement("div");
      const isActive = state.activeTabId === `task:${t.id}`;
      item.className = "ag-item" + (isActive ? " active" : "");
      item.title = t.label;
      item.innerHTML = `<span class="ag-dot ${t.ok ? "ok" : "err"}"></span><span class="ag-item-label">${escapeHtml(t.label)}</span>`;
      item.onclick = () => openTaskInViewer(t);
      tasksEl.appendChild(item);
    });
  }
}

function renderOpenTabs() {
  const strip = $("openTabsStrip");
  if (!strip) return;
  strip.innerHTML = "";
  state.openTabs.forEach((tab) => {
    const el = document.createElement("div");
    el.className = "ag-tab" + (tab.id === state.activeTabId ? " active" : "");
    el.title = tab.path || tab.title;
    el.innerHTML = `<span class="ag-tab-name">${escapeHtml(tab.title)}</span><button class="ag-tab-close" title="Fechar aba">x</button>`;
    el.onclick = (e) => {
      if (e.target.classList.contains("ag-tab-close")) return;
      activateTab(tab.id);
    };
    el.querySelector(".ag-tab-close").onclick = (e) => {
      e.stopPropagation();
      closeTab(tab.id);
    };
    strip.appendChild(el);
  });
}

function activateTab(tabId) {
  const tab = state.openTabs.find((t) => t.id === tabId);
  if (!tab) return;
  state.activeTabId = tabId;
  renderOpenTabs();
  renderConversationActivity();

  if (tab.type === "file") {
    state.editingFilePath = tab.path;
    $("editorFilePath").textContent = tab.title;
    $("editorFilePath").title = tab.path;
    $("editorTextarea").value = tab.content || "";
    $("editorTextarea").classList.remove("hidden");
    $("taskOutputViewer").classList.add("hidden");
    $("btnSaveFile").classList.remove("hidden");
    $("btnReloadFile").classList.remove("hidden");
    $("btnSendFileToChat").classList.remove("hidden");
  } else {
    state.editingFilePath = null;
    $("editorFilePath").textContent = tab.title;
    $("editorFilePath").title = tab.title;
    $("taskOutputViewer").textContent = tab.content || "";
    $("editorTextarea").classList.add("hidden");
    $("taskOutputViewer").classList.remove("hidden");
    $("btnSaveFile").classList.add("hidden");
    $("btnReloadFile").classList.add("hidden");
    $("btnSendFileToChat").classList.add("hidden");
  }
}

function closeTab(tabId) {
  const idx = state.openTabs.findIndex((t) => t.id === tabId);
  if (idx === -1) return;
  state.openTabs.splice(idx, 1);
  if (state.activeTabId === tabId) {
    const next = state.openTabs[idx] || state.openTabs[idx - 1];
    if (next) {
      activateTab(next.id);
    } else {
      state.activeTabId = null;
      state.editingFilePath = null;
      $("editorFilePath").textContent = "Nenhum arquivo ou tarefa selecionada";
      $("editorTextarea").value = "";
      $("editorTextarea").classList.remove("hidden");
      $("taskOutputViewer").classList.add("hidden");
    }
  }
  renderOpenTabs();
  renderConversationActivity();
}

function openTaskInViewer(task) {
  const tabId = `task:${task.id}`;
  const body = `TAREFA: ${task.name}\nSTATUS: ${task.ok ? "OK" : "ERRO"}\n\nARGUMENTOS:\n${JSON.stringify(task.arguments || {}, null, 2)}\n\nSAIDA:\n${task.output || "(sem saida)"}`;
  const existing = state.openTabs.find((t) => t.id === tabId);
  if (existing) {
    existing.content = body;
  } else {
    state.openTabs.push({ id: tabId, type: "task", title: task.label.slice(0, 32), content: body });
  }
  $("inspectorPanel").classList.remove("hidden");
  switchInspectorTab("editor");
  activateTab(tabId);
}

const $ = (id) => document.getElementById(id);

async function api(path, opts = {}) {
  const controller = new AbortController();
  const timeoutMs = opts.timeoutMs || 8000;
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      signal: controller.signal,
      ...opts,
    });
    if (!res.ok) throw new Error(await res.text());
    return await res.json();
  } finally {
    clearTimeout(timer);
  }
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function normalizeOllamaUrl(raw) {
  let u = String(raw || "").trim();
  if (!u) return "http://127.0.0.1:11434";
  if (!/^https?:\/\//i.test(u)) u = "http://" + u;
  // Append default port 11434 if user only typed IP/host without port or path
  try {
    const parsed = new URL(u);
    if (!parsed.port && !raw.includes("://")) {
      parsed.port = "11434";
    }
    return parsed.origin;
  } catch {
    return u.replace(/\/+$/, "");
  }
}

function renderMarkdown(md) {
  if (!md) return "";
  let text = String(md);
  const codeBlocks = [];
  text = text.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push({ lang: lang || "text", code });
    return `@@CODEBLOCK_${idx}@@`;
  });

  text = escapeHtml(text);
  text = text.replace(/^### (.*)$/gm, "<h3>$1</h3>");
  text = text.replace(/^## (.*)$/gm, "<h2>$1</h2>");
  text = text.replace(/^# (.*)$/gm, "<h1>$1</h1>");
  text = text.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/\*(.+?)\*/g, "<em>$1</em>");
  text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
  text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank">$1</a>');
  text = text.replace(/^\s*[-*] (.*)$/gm, "<li>$1</li>");
  text = text.replace(/(<li>.*<\/li>\n?)+/g, (m) => `<ul>${m}</ul>`);
  text = text.replace(/\n\n+/g, "</p><p>");
  text = `<p>${text}</p>`.replace(/<p>\s*<(h[1-3]|ul|pre)/g, "<$1").replace(/<\/(h[1-3]|ul|pre)>\s*<\/p>/g, "</$1>");

  text = text.replace(/@@CODEBLOCK_(\d+)@@/g, (_, idx) => {
    const b = codeBlocks[Number(idx)];
    const safe = escapeHtml(b.code);
    return `<pre><div class="code-head"><span>${escapeHtml(b.lang)}</span><button class="mini-btn copy-code-btn" onclick="copyCodeBlock(this)">Copiar</button></div><code>${safe}</code></pre>`;
  });
  return text;
}

window.copyCodeBlock = function (btn) {
  const code = btn.parentElement.nextElementSibling.textContent;
  navigator.clipboard.writeText(code);
  btn.textContent = "Copiado";
  setTimeout(() => (btn.textContent = "Copiar"), 1200);
};

// ---------------------------------------------------------------------------
// Help Tooltips (?) - Hover & Click
// ---------------------------------------------------------------------------

function showTooltipFor(el) {
  const tip = $("floatingTooltip");
  const text = el.getAttribute("data-tip");
  if (!text) return;
  tip.textContent = text;
  tip.classList.remove("hidden");

  const rect = el.getBoundingClientRect();
  const tipRect = tip.getBoundingClientRect();
  let left = rect.left - tipRect.width + rect.width;
  let top = rect.bottom + 8;

  if (left < 10) left = 10;
  if (left + tipRect.width > window.innerWidth - 10) {
    left = window.innerWidth - tipRect.width - 10;
  }
  if (top + tipRect.height > window.innerHeight - 10) {
    top = rect.top - tipRect.height - 8;
  }

  tip.style.left = `${Math.round(left)}px`;
  tip.style.top = `${Math.round(top)}px`;
}

function hideTooltip(force = false) {
  if (!force && state.pinnedTooltipEl) return;
  if (state.pinnedTooltipEl) {
    state.pinnedTooltipEl.classList.remove("active");
    state.pinnedTooltipEl = null;
  }
  $("floatingTooltip").classList.add("hidden");
}

function initTooltips() {
  document.querySelectorAll(".help-tip").forEach((el) => {
    el.addEventListener("mouseenter", () => {
      if (!state.pinnedTooltipEl) showTooltipFor(el);
    });
    el.addEventListener("mouseleave", () => {
      if (!state.pinnedTooltipEl) hideTooltip();
    });
    el.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (state.pinnedTooltipEl === el) {
        hideTooltip(true);
      } else {
        if (state.pinnedTooltipEl) state.pinnedTooltipEl.classList.remove("active");
        state.pinnedTooltipEl = el;
        el.classList.add("active");
        showTooltipFor(el);
      }
    });
  });

  document.addEventListener("click", (e) => {
    if (state.pinnedTooltipEl && !e.target.classList.contains("help-tip")) {
      hideTooltip(true);
    }
  });
}

// ---------------------------------------------------------------------------
// Initialization
// ---------------------------------------------------------------------------

function debugLog(message) {
  try {
    fetch("/api/debug/log", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: "FRONTEND", message: String(message) }),
      keepalive: true,
    }).catch(() => {});
  } catch (_) {}
}

window.addEventListener("error", (e) => {
  debugLog(`JS ERROR: ${e.message} @ ${e.filename}:${e.lineno}:${e.colno}`);
});
window.addEventListener("unhandledrejection", (e) => {
  debugLog(`UNHANDLED PROMISE: ${e.reason}`);
});

const SLASH_ACTIONS = [
  { cat: "Modo e Controle", cmd: "/limpo", desc: "Executa silenciosamente e deixa apenas um resumo breve ao final" },
  { cat: "Modo e Controle", cmd: "/equipe", desc: "Pipeline Multi-Modelo cooperativo (Pesquisa + Codigo juntos)" },
  { cat: "Modo e Controle", cmd: "/planejar", desc: "Analisa o projeto e cria um plano estruturado antes de editar" },
  { cat: "Modo e Controle", cmd: "/resumir", desc: "Resumo ultra-direto em topicos curtos com os pontos essenciais" },
  { cat: "Modo e Controle", cmd: "/comportamento", desc: "Le 100% de um arquivo de conversa (sem limite) e cria um comportamento nomeado no menu" },
  { cat: "Codigo e Arquivos", cmd: "/editar", desc: "Le e edita arquivos existentes diretamente no disco (coder)" },
  { cat: "Codigo e Arquivos", cmd: "/criar", desc: "Cria arquivos e projetos completos no workspace (coder)" },
  { cat: "Codigo e Arquivos", cmd: "/corrigir", desc: "Investiga causa raiz de erros/bugs, corrige no arquivo e valida" },
  { cat: "Codigo e Arquivos", cmd: "/revisar", desc: "Audita codigo apontando bugs reais, gargalos e melhorias" },
  { cat: "Web e Visao", cmd: "/pesquisar", desc: "Pesquisa real na internet usando navegador integrado headless" },
  { cat: "Web e Visao", cmd: "/clonar-design", desc: "Inspeciona site de referencia e recria o design em HTML/CSS/JS" },
  { cat: "Web e Visao", cmd: "/descrever", desc: "Descricao fotografica completa e objetiva de todos os elementos da imagem" },
  { cat: "Web e Visao", cmd: "/tela", desc: "Captura screenshot da tela atual e analisa com modelo visual" },
];

let ollamaLogPaused = false;
let ollamaLogRefreshing = false;

function renderSlashMenu(filter = "") {
  const menu = $("slashMenu");
  const q = filter.toLowerCase();
  const matches = SLASH_ACTIONS.filter(
    (a) => a.cmd.includes(q) || a.desc.toLowerCase().includes(q) || a.cat.toLowerCase().includes(q)
  );
  if (!matches.length) {
    menu.classList.add("hidden");
    return;
  }
  let lastCat = "";
  let first = true;
  const htmlParts = [];
  matches.forEach((a) => {
    if (a.cat !== lastCat) {
      lastCat = a.cat;
      htmlParts.push(`<div class="slash-cat-header">${escapeHtml(a.cat)}</div>`);
    }
    htmlParts.push(`
      <div class="slash-item${first ? " active" : ""}" data-cmd="${a.cmd}">
        <span class="slash-cmd">${a.cmd}</span>
        <span class="slash-desc">${escapeHtml(a.desc)}</span>
      </div>
    `);
    first = false;
  });
  menu.innerHTML = htmlParts.join("");
  menu.querySelectorAll(".slash-item").forEach((el) => {
    el.onclick = () => insertSlashCommand(el.dataset.cmd);
  });
  menu.classList.remove("hidden");
}

function insertSlashCommand(cmd) {
  const inp = $("promptInput");
  const val = inp.value;
  // Replace trailing /partial token or prepend
  const replaced = val.replace(/(?:^|\s)\/[a-zA-Z0-9_-]*$/, (m) => (m.startsWith(" ") ? " " + cmd + " " : cmd + " "));
  inp.value = replaced === val ? `${cmd} ${val}` : replaced;
  $("slashMenu").classList.add("hidden");
  inp.focus();
}

async function refreshOllamaLogs() {
  if (ollamaLogPaused || ollamaLogRefreshing) return;
  const panel = $("insp-ollama");
  if (!panel || !panel.classList.contains("active")) return;
  ollamaLogRefreshing = true;
  try {
    const data = await api("/api/ollama/logs?tail=120");
    const running = (data.running_models || [])
      .map((m) => `${m.name} (${m.size_vram_gb}GB VRAM${m.server_name ? " @ " + m.server_name : ""})`)
      .join(" | ");
    $("ollamaVramBanner").textContent = running ? `Na VRAM agora: ${running}` : "Na VRAM agora: nenhum modelo carregado";

    const parts = [];
    if (data.activity_lines && data.activity_lines.length) {
      parts.push("=== ATIVIDADE LOCALGRAVITY / MULTI-MODELO ===\n" + data.activity_lines.join("\n"));
    }
    if (data.server_log_lines && data.server_log_lines.length) {
      parts.push("=== OLLAMA SERVER.LOG ===\n" + data.server_log_lines.join("\n"));
    }
    const out = $("ollamaLogOutput");
    const atBottom = out.scrollHeight - out.scrollTop - out.clientHeight < 60;
    out.textContent = parts.join("\n\n") || "Nenhuma atividade registrada ainda.";
    if (atBottom) out.scrollTop = out.scrollHeight;
  } catch (_) {
  } finally {
    ollamaLogRefreshing = false;
  }
}

let hwRefreshing = false;

async function init() {
  debugLog("init() iniciado");
  loadDesignPrefs();
  bindEvents();
  initTooltips();
  renderWelcome();
  try {
    await loadSettings();
    debugLog("loadSettings() concluido: workspace=" + state.workspace);
  } catch (e) {
    debugLog("loadSettings() ERRO: " + e.message);
  }
  // Fire non-blocking initial fetches with debug logging
  refreshConversations().then(() => debugLog("refreshConversations() ok")).catch((e) => debugLog("refreshConversations() ERRO: " + e.message));
  refreshSkills().then(() => debugLog("refreshSkills() ok")).catch((e) => debugLog("refreshSkills() ERRO: " + e.message));
  refreshBehaviors().then(() => debugLog("refreshBehaviors() ok")).catch((e) => debugLog("refreshBehaviors() ERRO: " + e.message));
  refreshModels().then(() => debugLog("refreshModels() ok")).catch((e) => debugLog("refreshModels() ERRO: " + e.message));
  refreshHardware().then(() => debugLog("refreshHardware() ok")).catch((e) => debugLog("refreshHardware() ERRO: " + e.message));
  browseFiles(state.workspace).then(() => debugLog("browseFiles() ok")).catch((e) => debugLog("browseFiles() ERRO: " + e.message));
  setInterval(() => {
    if (!document.hidden) {
      refreshHardware();
      refreshOllamaLogs();
    }
  }, 3000);
}

async function loadSettings() {
  const cfg = await api("/api/settings");
  state.settings = cfg;
  state.workspace = cfg.workspace || "C:\\Users";
  state.currentBrowseDir = state.workspace;
  $("workspaceLabel").textContent = state.workspace.split(/[\\/]/).pop() || state.workspace;
  $("workspaceLabel").title = state.workspace;
  $("modeSelect").value = cfg.execution_mode || "auto";
  if ($("promptModeSelect")) $("promptModeSelect").value = cfg.prompt_mode || "standard";
  if ($("behaviorSelect") && cfg.active_behavior_id) $("behaviorSelect").value = cfg.active_behavior_id;

  $("cfgOllamaUrl").value = cfg.ollama_url || "http://127.0.0.1:11434";
  if ($("cfgClusterParallel")) $("cfgClusterParallel").checked = cfg.cluster_parallel_enabled !== false;
  $("cfgNumCtx").value = cfg.num_ctx || 16384;
  $("cfgNumGpu").value = cfg.num_gpu ?? 999;
  $("cfgNumThread").value = cfg.num_thread || 16;
  $("cfgTemp").value = cfg.temperature ?? 0.3;
  $("cfgMaxSteps").value = cfg.max_steps || 20;
  $("cfgKvCache").value = cfg.kv_cache_type || "q8_0";
  $("cfgMultiEnabled").checked = cfg.multi_model_enabled !== false;
  if ($("cfgMultiStrategy")) $("cfgMultiStrategy").value = cfg.multi_model_strategy || "auto";
  if ($("cfgMaxLoadedModels")) $("cfgMaxLoadedModels").value = String(cfg.max_loaded_models ?? 0);
  if ($("cfgMaxSubtasks")) $("cfgMaxSubtasks").value = cfg.max_subtasks || 3;
  refreshMultiModelPlan();
}

async function refreshMultiModelPlan() {
  try {
    const plan = await api("/api/multi-model/plan");
    const badge = $("mmStatusBadge");
    if (badge) {
      badge.textContent = plan.enabled ? `Ativo (${plan.max_active_models} slot)` : "Desativado";
      badge.className = "mm-status-badge " + (plan.enabled ? "on" : "off");
    }
    if ($("mmPlanMode")) $("mmPlanMode").textContent = plan.mode_label || "Plano Multi-Modelo";
    if ($("mmPlanMetrics")) {
      const modeTag = plan.cluster_parallel
        ? `Cluster ${plan.online_servers}x Paralelo`
        : plan.parallel_subtasks
          ? "Paralelo"
          : "Sequencial";
      $("mmPlanMetrics").textContent = `${plan.total_vram_gb}GB VRAM | ${modeTag}`;
    }
    if ($("mmPlanRec")) $("mmPlanRec").textContent = plan.recommendation || "";
  } catch (_) {}
}

async function refreshBehaviors(autoSelectId = null) {
  try {
    const data = await api("/api/behaviors");
    state.behaviors = data.behaviors || [];
    const sel = $("behaviorSelect");
    const activeId = autoSelectId !== null ? autoSelectId : (sel?.value || state.settings.active_behavior_id || "");

    if (sel) {
      sel.innerHTML = "";
      const noneOpt = document.createElement("option");
      noneOpt.value = "";
      noneOpt.textContent = "Comportamento: Padrao";
      sel.appendChild(noneOpt);
      state.behaviors.forEach((b) => {
        const opt = document.createElement("option");
        opt.value = b.id;
        opt.textContent = `Comportamento: ${b.name}`;
        sel.appendChild(opt);
      });
      if (activeId && state.behaviors.some((b) => b.id === activeId)) {
        sel.value = activeId;
      } else {
        sel.value = "";
      }
      const hasActive = Boolean(sel.value);
      $("btnRenameActiveBehavior")?.classList.toggle("hidden", !hasActive);
      $("btnDeleteActiveBehavior")?.classList.toggle("hidden", !hasActive);
    }

    const listEl = $("behaviorList");
    if (!listEl) return;
    if (!state.behaviors.length) {
      listEl.innerHTML = '<div class="muted-label empty-hint">Nenhum comportamento criado ainda. Clique em + Novo ou peca no chat para criar a partir de qualquer arquivo de conversa.</div>';
      return;
    }
    listEl.innerHTML = "";
    const curSel = sel ? sel.value : "";
    state.behaviors.forEach((b) => {
      const isActive = curSel === b.id;
      const card = document.createElement("div");
      card.className = "behavior-card" + (isActive ? " active" : "");
      const charsTxt = b.source_chars > 0 ? `${Number(b.source_chars).toLocaleString("pt-BR")} chars` : "manual";
      const meta = `${charsTxt} | ${b.traits_count || 0} tracos`;
      card.innerHTML = `
        <div class="behavior-card-head">
          <span class="behavior-card-name" title="${escapeHtml(b.name)}">${escapeHtml(b.name)}</span>
          <span class="behavior-card-meta">${escapeHtml(meta)}</span>
        </div>
        <div class="behavior-card-desc">${escapeHtml(b.description || "")}</div>
        <div class="behavior-card-actions">
          <button class="mini-btn ${isActive ? "accent" : ""}" data-act="toggle">${isActive ? "Ativo" : "Ativar"}</button>
          <button class="mini-btn" data-act="rename">Renomear</button>
          <button class="mini-btn" data-act="edit">Editar</button>
          <button class="mini-btn unload-btn" data-act="delete">Excluir</button>
        </div>
      `;
      card.querySelector('[data-act="toggle"]').onclick = async () => {
        const nextId = isActive ? "" : b.id;
        if (sel) sel.value = nextId;
        state.settings = await api("/api/settings", { method: "POST", body: JSON.stringify({ active_behavior_id: nextId }) });
        refreshBehaviors(nextId);
      };
      card.querySelector('[data-act="rename"]').onclick = () => renameBehaviorById(b.id);
      card.querySelector('[data-act="edit"]').onclick = () => openBehaviorModal(b);
      card.querySelector('[data-act="delete"]').onclick = () => deleteBehaviorById(b.id);
      listEl.appendChild(card);
    });
  } catch (_) {}
}

async function renameBehaviorById(bid) {
  const target = (state.behaviors || []).find((b) => b.id === bid);
  if (!target) return;
  const newName = prompt("Novo nome para este comportamento:", target.name);
  if (!newName || !newName.trim() || newName.trim() === target.name) return;
  try {
    await api(`/api/behaviors/${encodeURIComponent(bid)}`, {
      method: "PUT",
      body: JSON.stringify({ name: newName.trim() }),
    });
    await refreshBehaviors($("behaviorSelect")?.value || "");
  } catch (e) {
    alert("Erro ao renomear comportamento: " + e.message);
  }
}

async function deleteBehaviorById(bid) {
  const target = (state.behaviors || []).find((b) => b.id === bid);
  if (!target) return;
  if (!confirm(`Excluir permanentemente o comportamento "${target.name}" de learning.db?`)) return;
  try {
    await api(`/api/behaviors/${encodeURIComponent(bid)}`, { method: "DELETE" });
    const curSel = $("behaviorSelect")?.value || "";
    if (state.settings.active_behavior_id === bid) state.settings.active_behavior_id = "";
    await refreshBehaviors(curSel === bid ? "" : curSel);
  } catch (e) {
    alert("Erro ao excluir comportamento: " + e.message);
  }
}

function openBehaviorModal(editObj = null) {
  state.editingBehaviorId = editObj ? editObj.id : null;
  state.editingBehaviorOrigFile = editObj ? (editObj.source_file || "") : "";
  $("behaviorModalTitle").textContent = editObj ? `Editar Comportamento: ${editObj.name}` : "Criar Novo Comportamento";
  $("behNameInput").value = editObj ? editObj.name : "";
  $("behFilePathInput").value = editObj ? (editObj.source_file || "") : "";
  $("behDescInput").value = editObj ? (editObj.description || "") : "";
  $("behInstrInput").value = editObj ? (editObj.instructions || "") : "";
  $("behCreateStatus").textContent = "";
  $("btnConfirmBehavior").textContent = editObj ? "Salvar Alteracoes" : "Criar Comportamento";
  $("behaviorModal").classList.remove("hidden");
  $("behNameInput").focus();
}

function populateMediaModelSelects() {
  const mediaSpecs = [
    { id: "cfgImageGenModel", key: "image_gen_model" },
    { id: "cfgVideoGenModel", key: "video_gen_model" },
    { id: "cfgAudioGenModel", key: "audio_gen_model" },
  ];
  mediaSpecs.forEach(({ id, key }) => {
    const sel = $(id);
    if (!sel) return;
    const savedRaw = String(state.settings[key] || "").replace(/^ollama:/i, "");
    const saved = savedRaw.toLowerCase().startsWith("hf:") ? "" : savedRaw;
    sel.innerHTML = "";

    const noneOpt = document.createElement("option");
    noneOpt.value = "";
    noneOpt.textContent = "Nenhum configurado";
    sel.appendChild(noneOpt);

    (state.ollamaModels || []).forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.name;
      opt.textContent = `${m.name} (${m.size_gb} GB)`;
      sel.appendChild(opt);
    });

    if (saved && [...sel.options].some((o) => o.value === saved)) {
      sel.value = saved;
    }
  });
}

async function loadModelRecommendations(force = false) {
  const listEl = $("modelTipsList");
  const metaEl = $("modelTipsMeta");
  if (!listEl) return;
  listEl.innerHTML = '<div class="muted-label">Consultando modelos populares no Ollama...</div>';
  try {
    const data = await api(`/api/models/recommendations?force=${force ? "true" : "false"}`, { timeoutMs: 15000 });
    state.modelRecommendations = data;
    const ts = formatMsgTimestamp(data.updated_at);
    const srcTxt = data.source_status === "live" ? "ao vivo" : "offline";
    if (metaEl) metaEl.textContent = `Dicas Ollama (${srcTxt}) - ${ts.short} | Clique para preencher`;
    renderModelTips();
  } catch (e) {
    listEl.innerHTML = `<div class="muted-label">Nao foi possivel atualizar dicas: ${escapeHtml(e.message)}</div>`;
  }
}

function renderModelTipsItems(items, badgeText = "Ollama") {
  const listEl = $("modelTipsList");
  if (!listEl) return;
  if (!items || !items.length) {
    listEl.innerHTML = '<div class="muted-label">Nenhum modelo encontrado para este filtro.</div>';
    return;
  }
  listEl.innerHTML = "";
  items.forEach((item) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tip-model-item";
    btn.innerHTML = `
      <div class="tip-model-head">
        <span class="tip-model-id">${escapeHtml(item.id)}</span>
        <span class="tip-model-badge">${escapeHtml(badgeText)}</span>
      </div>
      <div class="tip-model-note">${escapeHtml(item.note || "")}</div>
    `;
    btn.onclick = () => {
      $("pullModelInput").value = item.id;
      $("pullModelInput").focus();
      $("pullStatus").textContent = `Selecionado: ${item.id}. Clique em Baixar para instalar no Ollama.`;
    };
    listEl.appendChild(btn);
  });
}

function renderModelTips() {
  if (!state.modelRecommendations) return;
  const cat = state.activeTipsCat || "popular";
  const items = (state.modelRecommendations.categories || {})[cat] || [];
  const badge = cat === "image_gen" ? "Imagem" : "Ollama";
  renderModelTipsItems(items, badge);
}

async function runOllamaLibrarySearch() {
  const q = ($("ollamaSearchInput")?.value || "").trim();
  const cat = $("ollamaSearchFilter")?.value || "all";
  const listEl = $("modelTipsList");
  const metaEl = $("modelTipsMeta");
  if (!listEl) return;
  listEl.innerHTML = '<div class="muted-label">Buscando modelos no ollama.com...</div>';
  try {
    const data = await api(
      `/api/models/search?q=${encodeURIComponent(q)}&category=${encodeURIComponent(cat)}`,
      { timeoutMs: 15000 }
    );
    const labelMap = {
      all: "Todos",
      image_gen: "Criacao de Imagem",
      vision: "Visao",
      code: "Codigo",
      reasoning: "Raciocinio",
      tools: "Ferramentas",
    };
    if (metaEl) metaEl.textContent = `Busca Ollama (${labelMap[cat] || cat}): ${(data.models || []).length} resultado(s)`;
    renderModelTipsItems(data.models || [], cat === "image_gen" ? "Imagem" : "Ollama");
  } catch (e) {
    listEl.innerHTML = `<div class="muted-label">Erro ao buscar modelos: ${escapeHtml(e.message)}</div>`;
  }
}

function renderInstalledOllamaModels(models) {
  const box = $("installedOllamaModelsList");
  if (!box) return;
  if (!models || !models.length) {
    box.innerHTML = '<div class="muted-label">Nenhum modelo instalado no Ollama.</div>';
    return;
  }
  box.innerHTML = "";
  models.forEach((m) => {
    const row = document.createElement("div");
    row.className = "hf-inst-item";
    const metaParts = [`${m.size_gb} GB`];
    if (m.parameter_size) metaParts.push(m.parameter_size);
    if (m.quantization) metaParts.push(m.quantization);
    row.innerHTML = `
      <div class="hf-inst-meta">
        <span class="hf-inst-name" title="${escapeHtml(m.name)}">${escapeHtml(m.name)}</span>
        <span class="hf-inst-sub">${escapeHtml(metaParts.join(" | "))}</span>
      </div>
      <div class="btn-row">
        <button class="mini-btn unload-btn" type="button">Excluir</button>
      </div>
    `;
    const delBtn = row.querySelector("button");
    delBtn.onclick = async () => {
      if (!confirm(`Excluir permanentemente o modelo "${m.name}" (${m.size_gb} GB) do Ollama?`)) return;
      delBtn.disabled = true;
      delBtn.textContent = "Excluindo...";
      $("pullStatus").textContent = `Excluindo modelo ${m.name}...`;
      try {
        await api("/api/models/delete", {
          method: "POST",
          body: JSON.stringify({ model: m.name }),
          timeoutMs: 30000,
        });
        $("pullStatus").textContent = `Modelo ${m.name} excluido com sucesso.`;
        await refreshModels();
        await refreshHardware();
      } catch (e) {
        $("pullStatus").textContent = `Erro ao excluir ${m.name}: ${e.message}`;
        delBtn.disabled = false;
        delBtn.textContent = "Excluir";
      }
    };
    box.appendChild(row);
  });
}

function populateSpecialistSelects(models) {
  const specs = [
    { id: "cfgCoderModel", key: "coder_model" },
    { id: "cfgVisionModel", key: "vision_model" },
    { id: "cfgResearchModel", key: "research_model" },
    { id: "cfgPlannerModel", key: "planner_model" },
  ];
  specs.forEach(({ id, key }) => {
    const sel = $(id);
    if (!sel) return;
    const saved = state.settings[key] || "";
    sel.innerHTML = "";
    const autoOpt = document.createElement("option");
    autoOpt.value = "";
    autoOpt.textContent = "Automatico";
    sel.appendChild(autoOpt);
    models.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.name;
      opt.textContent = `${m.name} (${m.size_gb} GB)`;
      sel.appendChild(opt);
    });
    if (saved && models.some((m) => m.name === saved)) {
      sel.value = saved;
    }
  });
}

async function refreshModels() {
  try {
    const data = await api("/api/models");
    const dot = $("ollamaDot");
    dot.className = "status-dot " + (data.ollama_running ? "online" : "offline");
    dot.title = data.ollama_running ? "Servidor Ollama Online" : "Servidor Ollama Offline (clique em Conectar)";

    const sel = $("modelSelect");
    const prev = sel.value || state.settings.default_model;
    sel.innerHTML = "";
    if (!data.models.length) {
      state.ollamaModels = [];
      renderInstalledOllamaModels([]);
      populateSpecialistSelects([]);
      populateMediaModelSelects();
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = data.ollama_running ? "Nenhum modelo encontrado" : "Ollama Offline...";
      sel.appendChild(opt);
      return;
    }
    state.ollamaModels = data.models || [];
    data.models.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.name;
      const srvTag =
        (m.server_count || 1) >= 2
          ? ` [${m.server_count} servidores]`
          : m.server_name && !String(m.server_url || "").includes("127.0.0.1") && !String(m.server_url || "").includes("localhost")
            ? ` [${m.server_name}]`
            : "";
      opt.textContent = `${m.name} (${m.size_gb} GB)${srvTag}`;
      sel.appendChild(opt);
    });
    populateSpecialistSelects(data.models);
    populateMediaModelSelects();
    renderInstalledOllamaModels(data.models);
    if (prev && data.models.some((m) => m.name === prev)) {
      sel.value = prev;
    } else {
      sel.value = data.models[0].name;
      await api("/api/settings", { method: "POST", body: JSON.stringify({ default_model: sel.value }) });
    }
  } catch (e) {
    console.error(e);
  }
}

function renderClusterServers(clusterData) {
  const listEl = $("clusterServersList");
  const badge = $("clusterStatusBadge");
  if (!clusterData) return;

  const onlineCount = Number(clusterData.online_servers || 0);
  const totalCount = Number(clusterData.total_servers || 0);
  if (badge) {
    if (clusterData.parallel_active) {
      badge.textContent = `${onlineCount} servidores em paralelo`;
      badge.className = "mm-status-badge on";
    } else if (onlineCount > 0) {
      badge.textContent = `${onlineCount}/${totalCount} online`;
      badge.className = "mm-status-badge on";
    } else {
      badge.textContent = "Offline";
      badge.className = "mm-status-badge off";
    }
  }
  if (!listEl) return;

  const servers = clusterData.servers || [];
  state.clusterServers = servers;
  if (!servers.length) {
    listEl.innerHTML = '<div class="muted-label empty-hint">Nenhum servidor configurado.</div>';
    return;
  }

  listEl.innerHTML = "";
  servers.forEach((s) => {
    const card = document.createElement("div");
    card.className = "cluster-server-card" + (s.online ? " online" : "") + (!s.enabled ? " disabled" : "");
    const dotCls = s.online ? "online" : "offline";
    const statusTxt = !s.enabled
      ? "Pausado"
      : s.online
        ? `Online (${s.latency_ms}ms | ${s.models_count} modelos)`
        : `Offline${s.error ? ": " + s.error.slice(0, 48) : ""}`;
    const specParts = [];
    if (s.vram_gb > 0) specParts.push(`VRAM ${Number(s.vram_gb).toFixed(1)} GB`);
    if (s.gpu_count > 0) specParts.push(`${s.gpu_count}x GPU`);
    if (s.ram_gb > 0) specParts.push(`RAM ${Number(s.ram_gb).toFixed(0)} GB`);
    if (s.cpu_threads > 0) specParts.push(`${s.cpu_threads}T CPU`);
    if (s.telemetry_live) specParts.push("Ao vivo");
    const specsLine = specParts.length
      ? specParts.join(" | ")
      : "Especificacoes nao informadas (clique em Editar para somar no cluster)";

    card.innerHTML = `
      <div class="cluster-server-top">
        <span class="cluster-server-name">
          <span class="status-dot ${dotCls}"></span>
          <span>${escapeHtml(s.name)}</span>
        </span>
        <span class="muted-label">${escapeHtml(statusTxt)}</span>
      </div>
      <div class="cluster-server-url">${escapeHtml(s.url)}</div>
      <div class="cluster-server-specs">${escapeHtml(specsLine)}</div>
      <div class="cluster-server-actions">
        <label style="display:inline-flex;align-items:center;gap:4px;font-size:11px;cursor:pointer;">
          <input type="checkbox" data-act="toggle" ${s.enabled ? "checked" : ""} style="width:auto;" />
          <span>Ativo</span>
        </label>
        <button class="mini-btn" type="button" data-act="test">Testar</button>
        ${!s.is_local ? '<button class="mini-btn" type="button" data-act="edit">Editar</button>' : ""}
        ${!s.is_local ? '<button class="mini-btn unload-btn" type="button" data-act="delete">Remover</button>' : ""}
      </div>
    `;

    card.querySelector('[data-act="toggle"]').onchange = async (e) => {
      try {
        await api("/api/servers", {
          method: "POST",
          body: JSON.stringify({
            id: s.id,
            name: s.name,
            url: s.url,
            enabled: e.target.checked,
            specs: s.specs || {},
          }),
          timeoutMs: 12000,
        });
        await Promise.all([refreshHardware(), refreshModels(), refreshMultiModelPlan()]);
      } catch (err) {
        alert("Erro ao atualizar servidor: " + err.message);
      }
    };

    card.querySelector('[data-act="test"]').onclick = async (e) => {
      const btn = e.target;
      btn.disabled = true;
      btn.textContent = "Testando...";
      try {
        const res = await api("/api/servers/test", {
          method: "POST",
          body: JSON.stringify({ url: s.url }),
          timeoutMs: 10000,
        });
        const info = res.server || {};
        $("urlStatusMsg").textContent = res.ok
          ? `${s.name}: online (${info.latency_ms}ms, ${info.models_count} modelos)`
          : `${s.name}: offline (${info.error || "sem resposta"})`;
        await refreshHardware();
      } catch (err) {
        $("urlStatusMsg").textContent = "Erro ao testar: " + err.message;
      } finally {
        btn.disabled = false;
        btn.textContent = "Testar";
      }
    };

    const editBtn = card.querySelector('[data-act="edit"]');
    if (editBtn) {
      editBtn.onclick = () => openServerForm(s);
    }

    const delBtn = card.querySelector('[data-act="delete"]');
    if (delBtn) {
      delBtn.onclick = async () => {
        if (!confirm(`Remover o servidor "${s.name}" (${s.url}) da lista?`)) return;
        try {
          await api(`/api/servers/${encodeURIComponent(s.id)}`, { method: "DELETE", timeoutMs: 10000 });
          await Promise.all([refreshHardware(), refreshModels(), refreshMultiModelPlan()]);
        } catch (err) {
          alert("Erro ao remover servidor: " + err.message);
        }
      };
    }

    listEl.appendChild(card);
  });
}

function openServerForm(editSrv = null) {
  const box = $("addServerBox");
  if (!box) return;
  box.classList.remove("hidden");
  $("addServerTitle").textContent = editSrv ? `Editar Servidor: ${editSrv.name}` : "Adicionar Servidor / Rede Ollama";
  $("srvEditId").value = editSrv ? editSrv.id : "";
  $("srvNameInput").value = editSrv ? editSrv.name : "";
  $("srvUrlInput").value = editSrv ? editSrv.url : "";
  const sp = (editSrv && editSrv.specs) || {};
  $("srvVramInput").value = sp.vram_gb || "";
  $("srvGpuCountInput").value = sp.gpu_count || "";
  $("srvRamInput").value = sp.ram_gb || "";
  $("srvCpuThreadsInput").value = sp.cpu_threads || "";
  $("srvFormStatus").textContent = "";
  $("srvNameInput").focus();
}

async function refreshHardware() {
  if (hwRefreshing) return;
  hwRefreshing = true;
  try {
    const hw = await api("/api/hardware");
    const c = hw.cluster || null;
    if (c) renderClusterServers(c);

    const dot = $("ollamaDot");
    const wasOffline = dot.classList.contains("offline");
    dot.className = "status-dot " + (hw.ollama_running ? "online" : "offline");
    if (hw.ollama_running && (wasOffline || !$("modelSelect").value)) {
      refreshModels();
    }

    if (c && c.online_servers >= 2) {
      const modeTxt = c.parallel_active ? "Paralelo" : "Cluster";
      $("hwSummary").textContent =
        `${modeTxt} (${c.online_servers} nos): VRAM ${Number(c.used_vram_gb).toFixed(1)}/${Number(c.total_vram_gb).toFixed(0)}GB (${c.total_gpus}x GPU) | ${Number(c.total_ram_gb).toFixed(0)}GB RAM | ${c.total_cpu_threads}T CPU`;
    } else {
      const vramStr = hw.gpus.length
        ? `VRAM ${hw.used_vram_gb.toFixed(1)}/${hw.total_vram_gb.toFixed(0)}GB (${hw.gpus.length}x GPU)`
        : "CPU Only";
      $("hwSummary").textContent = `${vramStr} | CPU ${Math.round(hw.cpu_percent)}% | RAM ${hw.ram_used_gb.toFixed(1)}/${hw.ram_total_gb.toFixed(0)}GB`;
    }

    const gpuVendorLabel = (rawName) => {
      const n = String(rawName || "").toLowerCase();
      if (n.includes("nvidia") || n.includes("geforce") || n.includes("rtx") || n.includes("gtx")) return "NVIDIA";
      if (n.includes("amd") || n.includes("radeon")) return "AMD";
      if (n.includes("intel") || n.includes("arc")) return "Intel";
      return "GPU";
    };
    const cards = [];

    // Combined cluster capacity card whenever 2+ servers are configured
    if (c && c.total_servers >= 2) {
      const vramPct = c.total_vram_gb > 0 ? Math.min(100, Math.round((c.used_vram_gb / c.total_vram_gb) * 100)) : 0;
      cards.push(`
        <div class="cluster-total-card">
          <div class="cluster-total-head">
            <span>Total Disponivel (${c.online_servers}/${c.total_servers} maquinas online)</span>
            <span>${c.parallel_active ? "Paralelo Ativo" : "Paralelo Inativo"}</span>
          </div>
          <div class="cluster-total-grid">
            <div class="cluster-metric-pill">
              <span class="cluster-metric-label">VRAM Somada (${c.total_gpus}x GPU)</span>
              <span class="cluster-metric-val">${Number(c.used_vram_gb).toFixed(1)} / ${Number(c.total_vram_gb).toFixed(1)} GB (${vramPct}%)</span>
            </div>
            <div class="cluster-metric-pill">
              <span class="cluster-metric-label">RAM Somada</span>
              <span class="cluster-metric-val">${Number(c.total_ram_gb).toFixed(0)} GB</span>
            </div>
            <div class="cluster-metric-pill">
              <span class="cluster-metric-label">CPU Somada</span>
              <span class="cluster-metric-val">${c.total_cpu_threads} Threads</span>
            </div>
          </div>
        </div>
      `);
    }

    hw.gpus.forEach((g, idx) => {
      const pct = g.vram_total_mb ? Math.round((g.vram_used_mb / g.vram_total_mb) * 100) : 0;
      const vendor = gpuVendorLabel(g.name);
      cards.push(`
        <div class="hw-bar-card">
          <div class="hw-bar-head">
            <span>GPU ${idx + 1}: ${vendor} (${Math.round(g.temp_c)} C)</span>
            <span>${(g.vram_used_mb / 1024).toFixed(2)} / ${(g.vram_total_mb / 1024).toFixed(1)} GB (${pct}%)</span>
          </div>
          <div class="hw-bar-track"><div class="hw-bar-fill" style="width:${pct}%"></div></div>
        </div>
      `);
    });
    cards.push(`
      <div class="hw-bar-card">
        <div class="hw-bar-head">
          <span>CPU Local (${hw.cpu_cores_physical}C / ${hw.cpu_cores_logical}T)</span>
          <span>${hw.cpu_percent.toFixed(0)}%</span>
        </div>
        <div class="hw-bar-track"><div class="hw-bar-fill" style="width:${hw.cpu_percent}%"></div></div>
      </div>
      <div class="hw-bar-card">
        <div class="hw-bar-head">
          <span>Memoria RAM Local</span>
          <span>${hw.ram_used_gb.toFixed(1)} / ${hw.ram_total_gb.toFixed(1)} GB (${hw.ram_percent.toFixed(0)}%)</span>
        </div>
        <div class="hw-bar-track"><div class="hw-bar-fill" style="width:${hw.ram_percent}%"></div></div>
      </div>
    `);

    // Remote online servers summary cards
    if (c && c.servers) {
      c.servers
        .filter((s) => !s.is_local && s.enabled)
        .forEach((s) => {
          const pct = s.vram_gb > 0 ? Math.min(100, Math.round((s.used_vram_gb / s.vram_gb) * 100)) : 0;
          const rightTxt = s.online
            ? `${Number(s.used_vram_gb).toFixed(1)} / ${Number(s.vram_gb).toFixed(1)} GB VRAM | ${s.gpu_count}x GPU | ${Number(s.ram_gb).toFixed(0)}GB RAM | ${s.cpu_threads}T`
            : "Offline";
          cards.push(`
            <div class="hw-bar-card">
              <div class="hw-bar-head">
                <span>Rede: ${escapeHtml(s.name)} (${s.online ? s.latency_ms + "ms" : "offline"})</span>
                <span>${escapeHtml(rightTxt)}</span>
              </div>
              <div class="hw-bar-track"><div class="hw-bar-fill" style="width:${s.online ? pct : 0}%"></div></div>
            </div>
          `);
        });
    }

    $("hwCards").innerHTML = cards.join("");
  } catch (_) {
  } finally {
    hwRefreshing = false;
  }
}

// ---------------------------------------------------------------------------
// Conversations
// ---------------------------------------------------------------------------

async function refreshConversations() {
  const list = await api("/api/conversations");
  const el = $("chatList");
  el.innerHTML = "";
  list.forEach((c) => {
    const item = document.createElement("div");
    item.className = "list-item" + (c.id === state.currentConvId ? " active" : "");
    item.innerHTML = `
      <span class="list-item-title">${escapeHtml(c.title)}</span>
      <button class="list-item-del" title="Excluir">X</button>
    `;
    item.onclick = (e) => {
      if (e.target.classList.contains("list-item-del")) return;
      openConversation(c.id);
    };
    item.querySelector(".list-item-del").onclick = async () => {
      await api(`/api/conversations/${c.id}`, { method: "DELETE" });
      if (state.currentConvId === c.id) {
        state.currentConvId = null;
        renderWelcome();
      }
      refreshConversations();
    };
    el.appendChild(item);
  });

  if (!state.currentConvId) {
    renderWelcome();
  }
}

async function createNewChat() {
  const conv = await api("/api/conversations", {
    method: "POST",
    body: JSON.stringify({
      title: "Nova Conversa",
      model: $("modelSelect").value || "",
      workspace: state.workspace,
    }),
  });
  state.currentConvId = conv.id;
  state.convFiles = [];
  state.convTasks = [];
  renderConversationActivity();
  await refreshConversations();
  renderWelcome();
  $("promptInput").focus();
}

async function openConversation(cid) {
  state.currentConvId = cid;
  await refreshConversations();
  const msgs = await api(`/api/conversations/${cid}/messages`);
  const box = $("messagesContainer");
  box.innerHTML = "";
  if (!msgs.length) {
    renderWelcome();
    return;
  }
  let lastUserPrompt = "";
  let lastUserMsgId = "";
  msgs.forEach((m) => {
    if (m.role === "user") {
      lastUserPrompt = m.content || "";
      lastUserMsgId = m.id || "";
    }
    appendMessageUI(m, lastUserPrompt, lastUserMsgId);
  });
  rebuildConversationActivityFromMessages(msgs);
  box.scrollTop = box.scrollHeight;
}

const WELCOME_TIPS = [
  "Anexe PDFs, Word, Excel, imagens, audio ou video pelo menu + Anexar para analise direta no chat.",
  "Use o Modo: Descricao Fotografica (ou /descrever) para gerar descricoes tecnicas completas de todos os elementos de uma imagem.",
  "Voce nao precisa decorar comandos: escreva normalmente e o modelo decide sozinho quando pesquisar, editar arquivos ou rodar testes.",
  "Digite / no campo de mensagem para abrir atalhos categorizados como /planejar, /corrigir, /revisar, /limpo e /pesquisar.",
  "Em conversas longas, o LocalGravity comprime o contexto em checkpoints no SQLite para economizar VRAM e retomar exatamente do ultimo ponto.",
  "Selecione Modo: Direto (Original) quando quiser conversar direto com o modelo no Ollama sem instrucoes extras do agente.",
  "Anexe videos curtos pelo menu + Anexar: o app extrai quadros-chave automaticamente para modelos visuais.",
  "Use o painel Hardware a direita para monitorar GPUs, ajustar parametros ou conectar em um servidor Ollama externo na rede.",
  "Peca pesquisas em tempo real ou comparativos de mercado: o navegador headless integrado consulta paginas dinamicas e traz dados reais.",
  "Avalie as respostas com Curtir ou Nao Curtir para ensinar suas preferencias ao agente atraves do banco local learning.db.",
];

let welcomeTipTimer = null;
let welcomeTipIdx = 0;

function stopWelcomeTips() {
  if (welcomeTipTimer) {
    clearInterval(welcomeTipTimer);
    welcomeTipTimer = null;
  }
}

function renderWelcome() {
  stopWelcomeTips();
  welcomeTipIdx = Math.floor(Math.random() * WELCOME_TIPS.length);
  $("messagesContainer").innerHTML = `
    <div class="welcome-box">
      <h1>LocalGravity Studio</h1>
      <p>Seu agente local completo com acesso ao Windows, arquivos, codigo, PDFs/Office, pesquisa na internet, visao computacional e skills.</p>
      <div class="welcome-tip-wrap" id="welcomeTipBox">
        <span class="welcome-tip-label">Dica</span>
        <span class="welcome-tip-text" id="welcomeTipText">${escapeHtml(WELCOME_TIPS[welcomeTipIdx])}</span>
      </div>
    </div>
  `;
  welcomeTipTimer = setInterval(() => {
    const el = $("welcomeTipText");
    if (!el) {
      stopWelcomeTips();
      return;
    }
    el.classList.add("fading");
    setTimeout(() => {
      const currentEl = $("welcomeTipText");
      if (!currentEl) return;
      welcomeTipIdx = (welcomeTipIdx + 1) % WELCOME_TIPS.length;
      currentEl.textContent = WELCOME_TIPS[welcomeTipIdx];
      currentEl.classList.remove("fading");
    }, 280);
  }, 10000);
}

window.quickPrompt = function (text) {
  $("promptInput").value = text;
  sendMessage();
};

function copyTextWithFeedback(text, btn, defaultLabel = "Copiar") {
  navigator.clipboard.writeText(text || "");
  btn.textContent = "Copiado";
  setTimeout(() => (btn.textContent = defaultLabel), 1200);
}

function formatMsgTimestamp(tsSeconds) {
  const d = tsSeconds ? new Date(Number(tsSeconds) * 1000) : new Date();
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  const ss = String(d.getSeconds()).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  const mo = String(d.getMonth() + 1).padStart(2, "0");
  const yyyy = d.getFullYear();
  return { short: `${hh}:${mm}:${ss}`, full: `${dd}/${mo}/${yyyy} ${hh}:${mm}:${ss}` };
}

function buildMessageActionsBar(m, lastUserPrompt = "", lastUserMsgId = "") {
  const bar = document.createElement("div");
  bar.className = "msg-actions";

  // Timestamp (+ tokens/s benchmark for assistant) placed on the left side of action/like buttons
  const tsInfo = formatMsgTimestamp(m.created_at);
  const metaWrap = document.createElement("span");
  metaWrap.className = "msg-meta-bench";
  const tsSpan = document.createElement("span");
  tsSpan.textContent = tsInfo.short;
  tsSpan.title = tsInfo.full;
  metaWrap.appendChild(tsSpan);

  if (m.role === "assistant" && m.metrics && (m.metrics.tokens_per_sec > 0 || m.metrics.elapsed_sec > 0)) {
    const bench = document.createElement("span");
    bench.className = "bench-pill";
    const parts = [];
    if (m.metrics.tokens_per_sec > 0) parts.push(`${Number(m.metrics.tokens_per_sec).toFixed(1)} tok/s`);
    if (m.metrics.tokens > 0) parts.push(`${m.metrics.tokens} tok`);
    if (m.metrics.elapsed_sec > 0) parts.push(`${Number(m.metrics.elapsed_sec).toFixed(1)}s`);
    bench.textContent = parts.join(" | ");
    bench.title = `Benchmark da resposta (${m.metrics.model || "LLM local"})`;
    metaWrap.appendChild(bench);
  }
  bar.appendChild(metaWrap);

  // Copy button for BOTH user and assistant messages
  const btnCopy = document.createElement("button");
  btnCopy.className = "msg-action-btn";
  btnCopy.textContent = "Copiar";
  btnCopy.title = "Copiar texto da mensagem";
  btnCopy.onclick = () => copyTextWithFeedback(m.content || "", btnCopy, "Copiar");
  bar.appendChild(btnCopy);

  if (m.role === "user") {
    const btnReset = document.createElement("button");
    btnReset.className = "msg-action-btn reset-btn";
    btnReset.textContent = "Resetar Prompt";
    btnReset.title = "Voltar a conversa ate este ponto e colocar o texto na caixa de entrada";
    btnReset.onclick = () => resetPromptFromMessage(m.id, m.content || "", false);
    bar.appendChild(btnReset);

    const btnRetry = document.createElement("button");
    btnRetry.className = "msg-action-btn";
    btnRetry.textContent = "Repetir";
    btnRetry.title = "Apagar resposta anterior e reenviar este prompt agora";
    btnRetry.onclick = () => resetPromptFromMessage(m.id, m.content || "", true);
    bar.appendChild(btnRetry);
  } else {
    const btnLike = document.createElement("button");
    btnLike.className = "msg-action-btn" + (m.rating > 0 ? " liked" : "");
    btnLike.textContent = m.rating > 0 ? "Curtido" : "Curtir";
    btnLike.title = "Indicar que esta resposta foi boa (salva no learning.db)";

    const btnDislike = document.createElement("button");
    btnDislike.className = "msg-action-btn" + (m.rating < 0 ? " disliked" : "");
    btnDislike.textContent = m.rating < 0 ? "Nao Curtido" : "Nao Curtir";
    btnDislike.title = "Indicar que esta resposta precisa melhorar (salva no learning.db)";

    const toolsUsed = (m.tool_calls || []).map((t) => t.name).join(", ");

    const submitRating = async (ratingVal, note = "") => {
      if (!m.id || !state.currentConvId) return;
      await api("/api/feedback", {
        method: "POST",
        body: JSON.stringify({
          conversation_id: state.currentConvId,
          message_id: m.id,
          rating: ratingVal,
          model: $("modelSelect").value || "",
          user_prompt: lastUserPrompt || "",
          assistant_response: m.content || "",
          tools_used: toolsUsed,
          note,
        }),
      });
      m.rating = ratingVal;
      btnLike.className = "msg-action-btn" + (ratingVal > 0 ? " liked" : "");
      btnLike.textContent = ratingVal > 0 ? "Curtido" : "Curtir";
      btnDislike.className = "msg-action-btn" + (ratingVal < 0 ? " disliked" : "");
      btnDislike.textContent = ratingVal < 0 ? "Nao Curtido" : "Nao Curtir";
    };

    btnLike.onclick = () => submitRating(1);

    btnDislike.onclick = async () => {
      await submitRating(-1);
      // Show optional inline note input so user can tell the model what to adjust
      if (!bar.parentElement.querySelector(".feedback-note-row")) {
        const noteRow = document.createElement("div");
        noteRow.className = "feedback-note-row";
        noteRow.innerHTML = `
          <input type="text" placeholder="Opcional: o que o modelo deve ajustar nas proximas respostas?" />
          <button class="mini-btn accent">Salvar Ajuste</button>
        `;
        const inp = noteRow.querySelector("input");
        const saveBtn = noteRow.querySelector("button");
        const doSave = async () => {
          const noteText = inp.value.trim();
          if (noteText) await submitRating(-1, noteText);
          noteRow.remove();
        };
        saveBtn.onclick = doSave;
        inp.addEventListener("keydown", (e) => {
          if (e.key === "Enter") doSave();
        });
        bar.parentElement.appendChild(noteRow);
        inp.focus();
      }
    };

    bar.appendChild(btnLike);
    bar.appendChild(btnDislike);

    if (lastUserMsgId) {
      const btnRetry = document.createElement("button");
      btnRetry.className = "msg-action-btn reset-btn";
      btnRetry.textContent = "Resetar Prompt";
      btnRetry.title = "Resetar esta resposta e repetir o prompt anterior";
      btnRetry.onclick = () => resetPromptFromMessage(lastUserMsgId, lastUserPrompt || "", true);
      bar.appendChild(btnRetry);
    }
  }

  return bar;
}

async function resetPromptFromMessage(messageId, promptText, autoResend = false) {
  if (state.isStreaming) return;
  if (!state.currentConvId) return;
  if (messageId) {
    try {
      await api(`/api/conversations/${state.currentConvId}/rewind`, {
        method: "POST",
        body: JSON.stringify({ message_id: messageId, include_target: true }),
      });
    } catch (e) {
      debugLog("rewind ERRO: " + e.message);
    }
    await openConversation(state.currentConvId);
  }
  const input = $("promptInput");
  input.value = promptText || "";
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 170) + "px";
  input.focus();
  if (autoResend && promptText) {
    sendMessage();
  }
}

function renderGeneratedMediaHtml(tc) {
  if (!tc || !tc.ok || !tc.saved_path) return "";
  const mediaUrl = `/api/files/media?path=${encodeURIComponent(tc.saved_path)}`;
  const kind = (tc.media_kind || "").toLowerCase();
  const fname = tc.saved_path.split(/[\\/]/).pop() || tc.saved_path;
  if (kind === "image" || tc.name === "generate_image") {
    return `
      <div class="gen-media-card">
        <img src="${mediaUrl}" alt="${escapeHtml(fname)}" loading="lazy" />
        <div class="gen-media-cap"><span>${escapeHtml(fname)}</span><code>${escapeHtml(tc.saved_path)}</code></div>
      </div>
    `;
  }
  if (kind === "video" || tc.name === "generate_video") {
    return `
      <div class="gen-media-card">
        <video src="${mediaUrl}" controls preload="metadata"></video>
        <div class="gen-media-cap"><span>${escapeHtml(fname)}</span><code>${escapeHtml(tc.saved_path)}</code></div>
      </div>
    `;
  }
  if (kind === "audio" || tc.name === "generate_audio") {
    return `
      <div class="gen-media-card">
        <audio src="${mediaUrl}" controls preload="metadata"></audio>
        <div class="gen-media-cap"><span>${escapeHtml(fname)}</span><code>${escapeHtml(tc.saved_path)}</code></div>
      </div>
    `;
  }
  return "";
}

function appendMessageUI(m, lastUserPrompt = "", lastUserMsgId = "") {
  const box = $("messagesContainer");
  const welcome = box.querySelector(".welcome-box");
  if (welcome) {
    stopWelcomeTips();
    welcome.remove();
  }

  const row = document.createElement("div");
  row.className = `msg-row ${m.role}`;
  if (m.id) row.dataset.msgId = m.id;
  const roleLabel = m.role === "user" ? "Voce" : "LocalGravity";

  let extras = "";
  if (m.tool_calls && m.tool_calls.length) {
    m.tool_calls.forEach((tc) => {
      const badge = tc.ok ? '<span class="tool-badge ok">OK</span>' : '<span class="tool-badge err">ERRO</span>';
      extras += `
        <details class="tool-card">
          <summary><span>Ferramenta: ${escapeHtml(tc.name)}</span>${badge}</summary>
          <div class="tool-body">ARGS: ${escapeHtml(JSON.stringify(tc.arguments, null, 2))}\n\nSAIDA:\n${escapeHtml(tc.output)}</div>
        </details>
      `;
      extras += renderGeneratedMediaHtml(tc);
    });
  }

  row.innerHTML = `
    <span class="msg-role-tag">${roleLabel}</span>
    <div class="msg-bubble">
      ${extras}
      <div class="md-body">${m.role === "user" ? escapeHtml(m.content).replace(/\n/g, "<br>") : renderMarkdown(m.content)}</div>
    </div>
  `;
  const bubble = row.querySelector(".msg-bubble");
  bubble.appendChild(buildMessageActionsBar(m, lastUserPrompt, lastUserMsgId));
  box.appendChild(row);
  return row;
}

// ---------------------------------------------------------------------------
// Chat Streaming (SSE)
// ---------------------------------------------------------------------------

async function sendMessage() {
  if (state.isStreaming) return;
  const input = $("promptInput");
  const text = input.value.trim();
  if (!text && !state.pendingImages.length && !state.pendingAttachments.length) return;

  const model = $("modelSelect").value;
  if (!model) {
    alert("Nenhum modelo Ollama selecionado. Clique em Conectar ou verifique o endereco do servidor na aba Hardware.");
    return;
  }

  if (!state.currentConvId) {
    const conv = await api("/api/conversations", {
      method: "POST",
      body: JSON.stringify({ title: "Nova Conversa", model, workspace: state.workspace }),
    });
    state.currentConvId = conv.id;
    await refreshConversations();
  }

  const images = state.pendingImages.map((i) => i.b64);
  const attachments = [...state.pendingAttachments];
  const attSummary = [
    ...state.pendingImages.map((i) => `[Imagem: ${i.name}]`),
    ...state.pendingAttachments.map((a) => `[${a.kind.toUpperCase()}: ${a.name}]`),
  ].join(" ");

  state.pendingImages = [];
  state.pendingAttachments = [];
  renderAttachments();
  input.value = "";
  input.style.height = "auto";

  const displayText = text ? (attSummary ? `${text}\n\n${attSummary}` : text) : attSummary || "(Anexo enviado)";
  const userMsgObj = { id: "", role: "user", content: displayText, created_at: Date.now() / 1000 };
  const userRow = appendMessageUI(userMsgObj);

  // Live assistant container
  const box = $("messagesContainer");
  const row = document.createElement("div");
  row.className = "msg-row assistant";
  row.innerHTML = `
    <span class="msg-role-tag">LocalGravity | ${escapeHtml(model)}</span>
    <div class="msg-bubble">
      <div class="live-think"></div>
      <div class="live-tools"></div>
      <div class="md-body live-content"></div>
    </div>
  `;
  box.appendChild(row);
  box.scrollTop = box.scrollHeight;

  const liveThinkEl = row.querySelector(".live-think");
  const liveToolsEl = row.querySelector(".live-tools");
  const liveContentEl = row.querySelector(".live-content");

  let accThink = "";
  let accContent = "";
  const toolEls = {};

  setStreamingUI(true, "Conectando a LLM...");

  try {
    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        conversation_id: state.currentConvId,
        message:
          text ||
          ($("promptModeSelect")?.value === "photo"
            ? "Descreva detalhadamente todos os elementos visiveis nesta imagem."
            : "Analise os arquivos/imagens anexados."),
        model,
        workspace: state.workspace,
        images,
        attachments,
        execution_mode: $("modeSelect").value,
        prompt_mode: $("promptModeSelect")?.value || "standard",
        behavior_id: $("behaviorSelect")?.value || "",
      }),
    });

    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() || "";

      for (const chunk of chunks) {
        let evType = "message";
        let dataStr = "";
        for (const line of chunk.split("\n")) {
          if (line.startsWith("event:")) evType = line.slice(6).trim();
          else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
        }
        if (!dataStr) continue;
        const payload = JSON.parse(dataStr);
        if (payload.run_id) state.currentRunId = payload.run_id;

        if (evType === "user_saved" && payload.message) {
          userMsgObj.id = payload.message.id;
          userRow.dataset.msgId = payload.message.id;
        } else if (evType === "status") {
          $("statusText").textContent = payload.message;
        } else if (evType === "thinking_delta") {
          $("statusText").textContent = "Processando resposta...";
        } else if (evType === "content_delta") {
          accContent += payload.delta;
          liveContentEl.innerHTML = renderMarkdown(accContent);
        } else if (evType === "tool_start") {
          $("statusText").textContent = `Executando ferramenta: ${payload.name}...`;
          const det = document.createElement("details");
          det.className = "tool-card";
          det.innerHTML = `
            <summary><span>Ferramenta: ${escapeHtml(payload.name)}</span><span class="tool-badge running">EXECUTANDO</span></summary>
            <div class="tool-body">ARGS: ${escapeHtml(JSON.stringify(payload.arguments, null, 2))}</div>
          `;
          liveToolsEl.appendChild(det);
          toolEls[payload.id] = det;
        } else if (evType === "tool_result") {
          const det = toolEls[payload.id];
          if (det) {
            const badge = det.querySelector(".tool-badge");
            badge.className = "tool-badge " + (payload.ok ? "ok" : "err");
            badge.textContent = payload.ok ? "OK" : "ERRO";
            det.querySelector(".tool-body").textContent =
              `ARGS: ${JSON.stringify(payload.arguments, null, 2)}\n\nSAIDA:\n${payload.output}`;
          }
          if (payload.ok && payload.saved_path) {
            const mediaHtml = renderGeneratedMediaHtml(payload);
            if (mediaHtml) {
              const wrap = document.createElement("div");
              wrap.innerHTML = mediaHtml;
              liveToolsEl.appendChild(wrap.firstElementChild);
            }
          }
          if (["write_file", "edit_file", "delete_path", "move_or_copy", "download_file", "generate_image", "generate_video", "generate_audio"].includes(payload.name)) {
            browseFiles(state.currentBrowseDir);
          }
          if (payload.name === "create_skill") refreshSkills();
          if (payload.name === "create_behavior") refreshBehaviors();
          registerConversationToolRecord(payload);
        } else if (evType === "behaviors_updated") {
          refreshBehaviors(payload.behavior_id || null);
        } else if (evType === "approval_required") {
          const card = document.createElement("div");
          card.className = "approval-card";
          card.innerHTML = `
            <div><strong>Aprovacao necessaria:</strong> <code>${escapeHtml(payload.tool)}</code></div>
            <div class="tool-body">${escapeHtml(JSON.stringify(payload.arguments, null, 2))}</div>
            <div class="approval-actions">
              <button class="primary-btn">Aprovar</button>
              <button class="danger-btn">Recusar</button>
            </div>
          `;
          const [btnOk, btnNo] = card.querySelectorAll("button");
          btnOk.onclick = async () => {
            await api("/api/chat/approve", { method: "POST", body: JSON.stringify({ approval_id: payload.approval_id, approved: true }) });
            card.remove();
          };
          btnNo.onclick = async () => {
            await api("/api/chat/approve", { method: "POST", body: JSON.stringify({ approval_id: payload.approval_id, approved: false }) });
            card.remove();
          };
          liveToolsEl.appendChild(card);
        } else if (evType === "conversation_updated") {
          refreshConversations();
        } else if (evType === "error") {
          liveContentEl.innerHTML += `<p style="color:#fca5a5;"><strong>Erro:</strong> ${escapeHtml(payload.message)}</p>`;
          const bubble = row.querySelector(".msg-bubble");
          if (!bubble.querySelector(".msg-actions")) {
            bubble.appendChild(
              buildMessageActionsBar(
                { id: "", role: "assistant", content: liveContentEl.textContent || payload.message, rating: 0, tool_calls: [] },
                userMsgObj.content,
                userMsgObj.id
              )
            );
          }
        } else if (evType === "done") {
          if (payload.message && payload.message.content && !accContent) {
            liveContentEl.innerHTML = renderMarkdown(payload.message.content);
          }
          const savedMsg = payload.message || { id: "", role: "assistant", content: accContent, tool_calls: [] };
          savedMsg.rating = 0;
          const bubble = row.querySelector(".msg-bubble");
          if (!bubble.querySelector(".msg-actions")) {
            bubble.appendChild(buildMessageActionsBar(savedMsg, userMsgObj.content, userMsgObj.id));
          }
          refreshConversations();
        }
        box.scrollTop = box.scrollHeight;
      }
    }
  } catch (e) {
    liveContentEl.innerHTML += `<p style="color:#fca5a5;">Erro de conexao: ${escapeHtml(e.message)}</p>`;
  } finally {
    setStreamingUI(false);
    state.currentRunId = null;
  }
}

function setStreamingUI(active, statusText = "") {
  state.isStreaming = active;
  $("statusBar").classList.toggle("hidden", !active);
  if (statusText) $("statusText").textContent = statusText;
  $("btnStop").classList.toggle("hidden", !active);
  $("btnSend").classList.toggle("hidden", active);
}

// ---------------------------------------------------------------------------
// File Explorer & Editor
// ---------------------------------------------------------------------------

async function browseFiles(dirPath) {
  try {
    const data = await api(`/api/files/tree?path=${encodeURIComponent(dirPath)}`);
    state.currentBrowseDir = data.path;
    $("currentDirPath").textContent = data.path;
    $("currentDirPath").title = data.path;

    const list = $("fileList");
    list.innerHTML = "";
    data.items.forEach((it) => {
      const row = document.createElement("div");
      row.className = "list-item";
      row.innerHTML = `
        <span class="list-item-title">${it.is_dir ? "[DIR] " : ""}${escapeHtml(it.name)}</span>
      `;
      row.onclick = () => {
        if (it.is_dir) browseFiles(it.path);
        else openFileInEditor(it.path);
      };
      list.appendChild(row);
    });
  } catch (e) {
    $("fileList").innerHTML = `<div class="muted-label">${escapeHtml(e.message)}</div>`;
  }
}

async function openFileInEditor(path) {
  try {
    const data = await api(`/api/files/read?path=${encodeURIComponent(path)}`);
    const tabId = `file:${data.path}`;
    const existing = state.openTabs.find((t) => t.id === tabId);
    if (existing) {
      existing.content = data.content;
    } else {
      state.openTabs.push({ id: tabId, type: "file", title: data.name, path: data.path, content: data.content });
    }
    $("inspectorPanel").classList.remove("hidden");
    switchInspectorTab("editor");
    activateTab(tabId);
  } catch (e) {
    alert("Nao foi possivel abrir o arquivo no editor: " + e.message);
  }
}

// ---------------------------------------------------------------------------
// Skills
// ---------------------------------------------------------------------------

async function refreshSkills() {
  const skills = await api("/api/skills");
  const el = $("skillList");
  el.innerHTML = "";
  skills.forEach((s) => {
    const card = document.createElement("div");
    card.className = "skill-item";
    card.innerHTML = `
      <div class="skill-head">
        <span class="skill-name">${escapeHtml(s.name)}</span>
        <input type="checkbox" ${s.enabled ? "checked" : ""} title="Ativar ou desativar skill" />
      </div>
      <div class="skill-desc">${escapeHtml(s.description)}</div>
    `;
    card.querySelector(".skill-name").onclick = () => openFileInEditor(s.path);
    card.querySelector("input").onchange = async (e) => {
      await api(`/api/skills/${encodeURIComponent(s.id)}/toggle`, {
        method: "POST",
        body: JSON.stringify({ enabled: e.target.checked }),
      });
    };
    el.appendChild(card);
  });
}

// ---------------------------------------------------------------------------
// Attachments
// ---------------------------------------------------------------------------

function renderAttachments() {
  const bar = $("attachmentsBar");
  if (!state.pendingImages.length && !state.pendingAttachments.length) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    return;
  }
  bar.classList.remove("hidden");
  const imgChips = state.pendingImages.map(
    (img, i) => `
      <span class="att-chip">
        <img src="data:image/jpeg;base64,${img.b64}" />
        <span class="att-badge">IMG</span>
        <span>${escapeHtml(img.name)}</span>
        <button class="mini-btn" onclick="removeImageAttachment(${i})">X</button>
      </span>
    `
  );
  const fileChips = state.pendingAttachments.map(
    (att, i) => `
      <span class="att-chip">
        <span class="att-badge">${escapeHtml(att.kind || "ARQ")}</span>
        <span>${escapeHtml(att.name)}</span>
        <button class="mini-btn" onclick="removeFileAttachment(${i})">X</button>
      </span>
    `
  );
  bar.innerHTML = [...fileChips, ...imgChips].join("");
}

window.removeImageAttachment = function (idx) {
  state.pendingImages.splice(idx, 1);
  renderAttachments();
};

window.removeFileAttachment = function (idx) {
  state.pendingAttachments.splice(idx, 1);
  renderAttachments();
};

async function uploadAndExtractFile(file) {
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch("/api/attachments/extract", { method: "POST", body: fd });
  if (!res.ok) throw new Error(await res.text());
  const data = await res.json();
  state.pendingAttachments.push({ name: data.name, kind: data.kind || "file", text: data.text || "", size: data.size || 0 });
  renderAttachments();
}

async function extractVideoKeyframes(file, maxFrames = 4) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const video = document.createElement("video");
    video.muted = true;
    video.preload = "auto";
    video.src = url;
    video.onloadedmetadata = async () => {
      try {
        const dur = Math.max(video.duration || 1, 0.5);
        const canvas = document.createElement("canvas");
        const scale = Math.min(1, 960 / Math.max(video.videoWidth || 960, video.videoHeight || 540));
        canvas.width = Math.max(160, Math.round((video.videoWidth || 640) * scale));
        canvas.height = Math.max(90, Math.round((video.videoHeight || 360) * scale));
        const ctx = canvas.getContext("2d");
        const frames = [];
        for (let i = 0; i < maxFrames; i++) {
          const t = Math.min(dur - 0.1, (dur / (maxFrames + 1)) * (i + 1));
          await new Promise((resSeek) => {
            video.onseeked = () => resSeek();
            video.currentTime = Math.max(0, t);
          });
          ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
          const b64 = canvas.toDataURL("image/jpeg", 0.82).split(",")[1];
          frames.push({ name: `${file.name} (${t.toFixed(1)}s)`, b64 });
        }
        URL.revokeObjectURL(url);
        resolve(frames);
      } catch (e) {
        URL.revokeObjectURL(url);
        reject(e);
      }
    };
    video.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("Nao foi possivel decodificar este video no WebView."));
    };
  });
}

// ---------------------------------------------------------------------------
// UI Events
// ---------------------------------------------------------------------------

function switchInspectorTab(tab) {
  document.querySelectorAll(".insp-tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".insp-panel").forEach((p) => p.classList.toggle("active", p.id === `insp-${tab}`));
}

async function applyOllamaUrlAndTest() {
  const url = normalizeOllamaUrl($("cfgOllamaUrl").value);
  $("cfgOllamaUrl").value = url;
  $("urlStatusMsg").textContent = `Conectando em ${url}...`;
  await api("/api/settings", { method: "POST", body: JSON.stringify({ ollama_url: url }) });
  const res = await api("/api/ollama/start", { method: "POST" });
  await Promise.all([refreshModels(), refreshHardware(), refreshMultiModelPlan()]);
  $("urlStatusMsg").textContent = res.ok ? `Conectado com sucesso em ${url}` : res.message;
}

function bindEvents() {
  // Sidebar tabs
  document.querySelectorAll(".side-tab").forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll(".side-tab").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".side-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
    };
  });

  // Inspector tabs
  document.querySelectorAll(".insp-tab").forEach((btn) => {
    btn.onclick = () => {
      switchInspectorTab(btn.dataset.tab);
      if (btn.dataset.tab === "ollama") refreshOllamaLogs();
    };
  });

  $("btnToggleInspector").onclick = () => {
    $("inspectorPanel").classList.toggle("hidden");
    $("btnToggleInspector").classList.toggle("active");
  };

  // Design Menu Popover (Theme Dark/Light + Font sizes)
  $("btnDesignMenu").onclick = (e) => {
    e.stopPropagation();
    $("designPopover").classList.toggle("hidden");
    $("btnDesignMenu").classList.toggle("active", !$("designPopover").classList.contains("hidden"));
  };
  document.addEventListener("click", (e) => {
    const pop = $("designPopover");
    if (pop && !pop.classList.contains("hidden") && !e.target.closest(".design-menu-anchor")) {
      pop.classList.add("hidden");
      $("btnDesignMenu").classList.remove("active");
    }
  });
  const getCurrentDesign = () => ({
    theme: document.documentElement.getAttribute("data-theme") || "dark",
    uiFont: Number($("rngUiFont").value) || 13.5,
    codeFont: Number($("rngCodeFont").value) || 12.5,
  });
  $("btnThemeDark").onclick = () => applyDesignPrefs({ ...getCurrentDesign(), theme: "dark" });
  $("btnThemeLight").onclick = () => applyDesignPrefs({ ...getCurrentDesign(), theme: "light" });
  $("rngUiFont").oninput = () => applyDesignPrefs({ ...getCurrentDesign(), uiFont: Number($("rngUiFont").value) });
  $("rngCodeFont").oninput = () => applyDesignPrefs({ ...getCurrentDesign(), codeFont: Number($("rngCodeFont").value) });
  $("btnResetDesign").onclick = () => applyDesignPrefs({ ...DESIGN_DEFAULTS });

  // Expand inspector & toggle conversation files/tasks sidebar
  $("btnExpandInspector").onclick = () => {
    const expanded = $("inspectorPanel").classList.toggle("expanded");
    $("btnExpandInspector").textContent = expanded ? "Restaurar" : "Expandir";
  };
  $("btnToggleConvSidebar").onclick = () => {
    $("convActivitySidebar").classList.toggle("hidden");
  };
  $("btnReloadFile").onclick = () => {
    if (state.editingFilePath) openFileInEditor(state.editingFilePath);
  };
  $("editorTextarea").addEventListener("input", () => {
    const tab = state.openTabs.find((t) => t.id === state.activeTabId && t.type === "file");
    if (tab) tab.content = $("editorTextarea").value;
  });

  $("hwPill").onclick = () => {
    $("inspectorPanel").classList.remove("hidden");
    switchInspectorTab("hardware");
    refreshHardware();
  };

  // Pick Workspace via native Windows dialog (pywebview) or prompt fallback
  $("btnPickWorkspace").onclick = async () => {
    let picked = null;
    if (window.pywebview && window.pywebview.api && window.pywebview.api.pick_folder) {
      picked = await window.pywebview.api.pick_folder();
    } else {
      picked = prompt("Informe o caminho completo da pasta de trabalho:", state.workspace);
    }
    if (picked) {
      state.workspace = picked;
      await api("/api/settings", { method: "POST", body: JSON.stringify({ workspace: picked }) });
      $("workspaceLabel").textContent = picked.split(/[\\/]/).pop() || picked;
      $("workspaceLabel").title = picked;
      browseFiles(picked);
    }
  };

  $("btnStartOllama").onclick = async () => {
    $("btnStartOllama").textContent = "Conectando...";
    try {
      const res = await api("/api/ollama/start", { method: "POST" });
      await refreshModels();
      await refreshHardware();
      if (!res.ok) alert(res.message);
    } finally {
      $("btnStartOllama").textContent = "Conectar";
    }
  };

  $("btnUnloadModel").onclick = async () => {
    const btn = $("btnUnloadModel");
    btn.disabled = true;
    btn.textContent = "Descarregando...";
    try {
      const res = await api("/api/models/unload", {
        method: "POST",
        body: JSON.stringify({ model: $("modelSelect").value || null }),
        timeoutMs: 15000,
      });
      await refreshHardware();
      btn.textContent = res.ok ? "Memoria Liberada" : "Erro";
      if (!res.ok) alert(res.message);
      setTimeout(() => {
        btn.textContent = "Desligar Modelo";
      }, 1800);
    } catch (e) {
      btn.textContent = "Desligar Modelo";
      alert("Erro ao descarregar modelo: " + e.message);
    } finally {
      btn.disabled = false;
    }
  };

  $("btnResetLocalUrl").onclick = async () => {
    $("cfgOllamaUrl").value = "http://127.0.0.1:11434";
    await applyOllamaUrlAndTest();
  };

  $("btnTestOllamaUrl").onclick = applyOllamaUrlAndTest;

  $("modelSelect").onchange = async () => {
    await api("/api/settings", { method: "POST", body: JSON.stringify({ default_model: $("modelSelect").value }) });
  };

  $("modeSelect").onchange = async () => {
    await api("/api/settings", { method: "POST", body: JSON.stringify({ execution_mode: $("modeSelect").value }) });
  };

  $("promptModeSelect").onchange = async () => {
    await api("/api/settings", { method: "POST", body: JSON.stringify({ prompt_mode: $("promptModeSelect").value }) });
  };

  $("behaviorSelect").onchange = async () => {
    const bid = $("behaviorSelect").value || "";
    state.settings = await api("/api/settings", { method: "POST", body: JSON.stringify({ active_behavior_id: bid }) });
    refreshBehaviors(bid);
  };
  $("btnRenameActiveBehavior").onclick = () => {
    const bid = $("behaviorSelect")?.value || "";
    if (bid) renameBehaviorById(bid);
  };
  $("btnDeleteActiveBehavior").onclick = () => {
    const bid = $("behaviorSelect")?.value || "";
    if (bid) deleteBehaviorById(bid);
  };

  // Behaviors Modal (+ Novo / Escolher Arquivo / Criar em streaming sem limite de tamanho)
  $("btnNewBehavior").onclick = () => openBehaviorModal(null);
  $("btnCancelBehavior").onclick = () => $("behaviorModal").classList.add("hidden");
  $("btnPickBehaviorFile").onclick = async () => {
    let picked = null;
    if (window.pywebview && window.pywebview.api && window.pywebview.api.pick_file) {
      picked = await window.pywebview.api.pick_file();
    } else {
      picked = prompt("Informe o caminho completo do arquivo de conversa:", $("behFilePathInput").value || state.workspace);
    }
    if (picked) $("behFilePathInput").value = picked;
  };
  $("btnConfirmBehavior").onclick = async () => {
    const name = $("behNameInput").value.trim();
    const file_path = $("behFilePathInput").value.trim();
    const description = $("behDescInput").value.trim();
    const instructions = $("behInstrInput").value.trim();
    if (!name) {
      $("behCreateStatus").textContent = "Informe o nome do comportamento.";
      return;
    }
    const btn = $("btnConfirmBehavior");
    btn.disabled = true;
    try {
      const fileChanged = file_path && file_path !== (state.editingBehaviorOrigFile || "");
      if (state.editingBehaviorId && !fileChanged) {
        $("behCreateStatus").textContent = "Salvando alteracoes...";
        await api(`/api/behaviors/${encodeURIComponent(state.editingBehaviorId)}`, {
          method: "PUT",
          body: JSON.stringify({ name, description, instructions }),
        });
        await refreshBehaviors(state.editingBehaviorId);
        $("behaviorModal").classList.add("hidden");
        return;
      }
      if (!file_path && !instructions) {
        $("behCreateStatus").textContent = "Informe um arquivo de conversa ou escreva as instrucoes do comportamento.";
        return;
      }
      $("behCreateStatus").textContent = file_path
        ? "Iniciando leitura integral do arquivo sem limite de tamanho..."
        : "Salvando comportamento...";
      const resp = await fetch("/api/behaviors/create", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          file_path,
          description,
          instructions,
          workspace: state.workspace,
          model: $("modelSelect")?.value || "",
        }),
      });
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      let createdId = null;
      let errMsg = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop() || "";
        for (const l of lines) {
          if (!l.startsWith("data:")) continue;
          try {
            const obj = JSON.parse(l.slice(5));
            if (obj.status) $("behCreateStatus").textContent = obj.status;
            if (obj.error) errMsg = obj.error;
            if (obj.done && obj.ok && obj.behavior) createdId = obj.behavior.id;
          } catch (_) {}
        }
      }
      if (errMsg) {
        $("behCreateStatus").textContent = "Erro: " + errMsg;
      } else if (createdId) {
        state.settings = await api("/api/settings", { method: "POST", body: JSON.stringify({ active_behavior_id: createdId }) });
        await refreshBehaviors(createdId);
        $("behaviorModal").classList.add("hidden");
      }
    } catch (e) {
      $("behCreateStatus").textContent = "Erro: " + e.message;
    } finally {
      btn.disabled = false;
    }
  };

  $("btnNewChat").onclick = createNewChat;
  $("btnSend").onclick = sendMessage;
  $("btnStop").onclick = async () => {
    if (state.currentRunId) await api(`/api/chat/cancel/${state.currentRunId}`, { method: "POST" });
  };

  $("btnSlashMenu").onclick = () => {
    const menu = $("slashMenu");
    if (menu.classList.contains("hidden")) renderSlashMenu("");
    else menu.classList.add("hidden");
  };

  $("promptInput").addEventListener("keydown", (e) => {
    const menu = $("slashMenu");
    if (!menu.classList.contains("hidden")) {
      const items = [...menu.querySelectorAll(".slash-item")];
      let idx = items.findIndex((i) => i.classList.contains("active"));
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (idx >= 0) items[idx].classList.remove("active");
        items[(idx + 1) % items.length]?.classList.add("active");
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        if (idx >= 0) items[idx].classList.remove("active");
        items[(idx - 1 + items.length) % items.length]?.classList.add("active");
        return;
      }
      if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) {
        const active = menu.querySelector(".slash-item.active");
        if (active) {
          e.preventDefault();
          insertSlashCommand(active.dataset.cmd);
          return;
        }
      }
      if (e.key === "Escape") {
        menu.classList.add("hidden");
        return;
      }
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  });
  $("promptInput").addEventListener("input", () => {
    const el = $("promptInput");
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 170) + "px";
    const m = el.value.match(/(?:^|\s)(\/[a-zA-Z0-9_-]*)$/);
    if (m) renderSlashMenu(m[1]);
    else $("slashMenu").classList.add("hidden");
  });

  // + Anexar Popover Menu (Files, Images, Audio, Video keyframes, Screenshot)
  const closeAttachMenu = () => {
    $("attachPopover")?.classList.add("hidden");
    $("btnAttachMenu")?.classList.remove("active");
  };
  $("btnAttachMenu").onclick = (e) => {
    e.stopPropagation();
    const pop = $("attachPopover");
    pop.classList.toggle("hidden");
    $("btnAttachMenu").classList.toggle("active", !pop.classList.contains("hidden"));
  };
  document.addEventListener("click", (e) => {
    const pop = $("attachPopover");
    if (pop && !pop.classList.contains("hidden") && !e.target.closest(".attach-menu-anchor")) {
      closeAttachMenu();
    }
  });

  $("optAttachFiles").onclick = () => {
    closeAttachMenu();
    $("docFileInput").click();
  };
  $("optAttachImages").onclick = () => {
    closeAttachMenu();
    $("imageFileInput").click();
  };
  $("optAttachAudio").onclick = () => {
    closeAttachMenu();
    $("audioFileInput").click();
  };
  $("optAttachVideo").onclick = () => {
    closeAttachMenu();
    $("videoFileInput").click();
  };
  $("optAttachScreenshot").onclick = () => {
    closeAttachMenu();
    $("promptInput").value = "/tela Tire um screenshot da minha tela agora e analise o que esta aparecendo.";
    sendMessage();
  };

  $("imageFileInput").onchange = (e) => {
    Array.from(e.target.files || []).forEach((file) => {
      const reader = new FileReader();
      reader.onload = () => {
        const b64 = String(reader.result).split(",")[1];
        state.pendingImages.push({ name: file.name, b64 });
        renderAttachments();
      };
      reader.readAsDataURL(file);
    });
    e.target.value = "";
  };

  $("docFileInput").onchange = async (e) => {
    for (const file of Array.from(e.target.files || [])) {
      try {
        await uploadAndExtractFile(file);
      } catch (err) {
        alert("Erro ao anexar arquivo: " + err.message);
      }
    }
    e.target.value = "";
  };

  $("audioFileInput").onchange = async (e) => {
    for (const file of Array.from(e.target.files || [])) {
      try {
        await uploadAndExtractFile(file);
      } catch (err) {
        alert("Erro ao anexar audio: " + err.message);
      }
    }
    e.target.value = "";
  };

  $("videoFileInput").onchange = async (e) => {
    const file = (e.target.files || [])[0];
    if (file) {
      try {
        $("statusBar").classList.remove("hidden");
        $("statusText").textContent = `Extraindo quadros-chave de ${file.name}...`;
        const frames = await extractVideoKeyframes(file, 4);
        frames.forEach((f) => state.pendingImages.push(f));
        renderAttachments();
      } catch (err) {
        alert("Erro ao extrair quadros do video: " + err.message);
      } finally {
        if (!state.isStreaming) $("statusBar").classList.add("hidden");
      }
    }
    e.target.value = "";
  };

  // File explorer buttons
  $("btnFileUp").onclick = () => {
    const parts = state.currentBrowseDir.replace(/[\\/]+$/, "").split(/[\\/]/);
    if (parts.length > 1) {
      parts.pop();
      const parent = parts.length === 1 ? parts[0] + "\\" : parts.join("\\");
      browseFiles(parent);
    }
  };
  $("btnFileRefresh").onclick = () => browseFiles(state.currentBrowseDir);

  // Editor buttons
  $("btnSaveFile").onclick = async () => {
    if (!state.editingFilePath) return;
    await api("/api/files/write", {
      method: "POST",
      body: JSON.stringify({ path: state.editingFilePath, content: $("editorTextarea").value }),
    });
    $("btnSaveFile").textContent = "Salvo";
    setTimeout(() => ($("btnSaveFile").textContent = "Salvar"), 1200);
  };
  $("btnSendFileToChat").onclick = () => {
    if (!state.editingFilePath) return;
    $("promptInput").value += ` Leia e analise o arquivo "${state.editingFilePath}" `;
    $("promptInput").focus();
  };

  // Terminal
  $("btnClearTerm").onclick = () => ($("termOutput").textContent = "");
  $("termInput").addEventListener("keydown", async (e) => {
    if (e.key !== "Enter") return;
    const cmd = $("termInput").value.trim();
    if (!cmd) return;
    $("termInput").value = "";
    const out = $("termOutput");
    out.textContent += `\nPS ${state.workspace}> ${cmd}\n`;
    const res = await api("/api/terminal/run", {
      method: "POST",
      body: JSON.stringify({ command: cmd, cwd: state.workspace }),
    });
    out.textContent += (res.output || res.error || "") + "\n";
    out.scrollTop = out.scrollHeight;
  });

  // Cluster / Multi-Server Controls
  if ($("cfgClusterParallel")) {
    $("cfgClusterParallel").onchange = async (e) => {
      try {
        const res = await api("/api/servers/parallel", {
          method: "POST",
          body: JSON.stringify({ enabled: e.target.checked }),
          timeoutMs: 12000,
        });
        if (res.cluster) renderClusterServers(res.cluster);
        await Promise.all([refreshHardware(), refreshMultiModelPlan()]);
        $("urlStatusMsg").textContent = e.target.checked
          ? "Execucao paralela entre servidores ativada."
          : "Execucao paralela entre servidores desativada.";
      } catch (err) {
        $("urlStatusMsg").textContent = "Erro ao alterar modo paralelo: " + err.message;
      }
    };
  }

  if ($("btnToggleAddServer")) {
    $("btnToggleAddServer").onclick = () => {
      const box = $("addServerBox");
      if (!box) return;
      if (!box.classList.contains("hidden") && !$("srvEditId").value) {
        box.classList.add("hidden");
      } else {
        openServerForm(null);
      }
    };
  }

  if ($("btnCancelNewServer")) {
    $("btnCancelNewServer").onclick = () => {
      $("addServerBox")?.classList.add("hidden");
    };
  }

  if ($("btnTestNewServer")) {
    $("btnTestNewServer").onclick = async () => {
      const rawUrl = ($("srvUrlInput")?.value || "").trim();
      if (!rawUrl) {
        $("srvFormStatus").textContent = "Informe o IP ou endereco do servidor para testar.";
        return;
      }
      const normUrl = normalizeOllamaUrl(rawUrl);
      $("srvUrlInput").value = normUrl;
      $("srvFormStatus").textContent = `Testando conexao em ${normUrl}...`;
      const btn = $("btnTestNewServer");
      btn.disabled = true;
      try {
        const res = await api("/api/servers/test", {
          method: "POST",
          body: JSON.stringify({ url: normUrl }),
          timeoutMs: 10000,
        });
        const info = res.server || {};
        if (res.ok) {
          // Auto-fill hardware specs if remote LocalGravity telemetry was detected
          if (info.telemetry_live) {
            if (info.vram_gb > 0) $("srvVramInput").value = info.vram_gb;
            if (info.gpu_count > 0) $("srvGpuCountInput").value = info.gpu_count;
            if (info.ram_gb > 0) $("srvRamInput").value = info.ram_gb;
            if (info.cpu_threads > 0) $("srvCpuThreadsInput").value = info.cpu_threads;
          }
          const liveNote = info.telemetry_live ? " | Hardware detectado ao vivo!" : "";
          $("srvFormStatus").textContent = `Conectado (${info.latency_ms}ms | ${info.models_count} modelos${liveNote}).`;
        } else {
          $("srvFormStatus").textContent = `Nao foi possivel conectar: ${info.error || "verifique IP, porta 11434 e OLLAMA_HOST=0.0.0.0"}`;
        }
      } catch (err) {
        $("srvFormStatus").textContent = "Erro ao testar rota: " + err.message;
      } finally {
        btn.disabled = false;
      }
    };
  }

  if ($("btnSaveNewServer")) {
    $("btnSaveNewServer").onclick = async () => {
      const rawUrl = ($("srvUrlInput")?.value || "").trim();
      if (!rawUrl) {
        $("srvFormStatus").textContent = "Informe o IP ou endereco de rede do servidor.";
        return;
      }
      const normUrl = normalizeOllamaUrl(rawUrl);
      const name = ($("srvNameInput")?.value || "").trim() || normUrl;
      const editId = ($("srvEditId")?.value || "").trim();
      const specs = {
        vram_gb: Number($("srvVramInput")?.value || 0),
        gpu_count: Number($("srvGpuCountInput")?.value || 0),
        ram_gb: Number($("srvRamInput")?.value || 0),
        cpu_threads: Number($("srvCpuThreadsInput")?.value || 0),
      };
      const btn = $("btnSaveNewServer");
      btn.disabled = true;
      $("srvFormStatus").textContent = "Salvando e sincronizando especificacoes do cluster...";
      try {
        const res = await api("/api/servers", {
          method: "POST",
          body: JSON.stringify({ id: editId, name, url: normUrl, enabled: true, specs }),
          timeoutMs: 15000,
        });
        $("addServerBox")?.classList.add("hidden");
        if (res.cluster) renderClusterServers(res.cluster);
        await Promise.all([refreshHardware(), refreshModels(), refreshMultiModelPlan()]);
        const srv = res.server || {};
        $("urlStatusMsg").textContent = srv.online
          ? `Servidor "${name}" conectado (${srv.models_count || 0} modelos) e somado ao cluster.`
          : `Servidor "${name}" salvo (atualmente offline; sera somado automaticamente assim que responder).`;
      } catch (err) {
        $("srvFormStatus").textContent = "Erro ao salvar servidor: " + err.message;
      } finally {
        btn.disabled = false;
      }
    };
  }

  // Hardware Settings save
  $("btnSaveSettings").onclick = async () => {
    const url = normalizeOllamaUrl($("cfgOllamaUrl").value);
    $("cfgOllamaUrl").value = url;
    const updated = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        ollama_url: url,
        num_ctx: Number($("cfgNumCtx").value),
        num_gpu: Number($("cfgNumGpu").value),
        num_thread: Number($("cfgNumThread").value),
        temperature: Number($("cfgTemp").value),
        max_steps: Number($("cfgMaxSteps").value),
        kv_cache_type: $("cfgKvCache").value,
        multi_model_enabled: $("cfgMultiEnabled").checked,
        multi_model_strategy: $("cfgMultiStrategy")?.value || "auto",
        max_loaded_models: Number($("cfgMaxLoadedModels")?.value || 0),
        max_subtasks: Number($("cfgMaxSubtasks")?.value || 3),
        coder_model: $("cfgCoderModel").value,
        vision_model: $("cfgVisionModel").value,
        research_model: $("cfgResearchModel").value,
        planner_model: $("cfgPlannerModel")?.value || "",
      }),
    });
    state.settings = updated;
    await refreshModels();
    await refreshMultiModelPlan();
    $("btnSaveSettings").textContent = "Configuracoes Salvas";
    setTimeout(() => ($("btnSaveSettings").textContent = "Salvar Configuracoes"), 1500);
  };

  $("btnSaveMultiModel").onclick = async () => {
    const btn = $("btnSaveMultiModel");
    btn.disabled = true;
    btn.textContent = "Aplicando Multi-Modelo...";
    if ($("mmApplyStatus")) $("mmApplyStatus").textContent = "Calculando politica de VRAM e aplicando configuracoes...";
    try {
      const res = await api("/api/multi-model/apply", {
        method: "POST",
        body: JSON.stringify({
          multi_model_enabled: $("cfgMultiEnabled").checked,
          multi_model_strategy: $("cfgMultiStrategy")?.value || "auto",
          max_loaded_models: Number($("cfgMaxLoadedModels")?.value || 0),
          max_subtasks: Number($("cfgMaxSubtasks")?.value || 3),
          coder_model: $("cfgCoderModel").value,
          vision_model: $("cfgVisionModel").value,
          research_model: $("cfgResearchModel").value,
          planner_model: $("cfgPlannerModel")?.value || "",
        }),
        timeoutMs: 30000,
      });
      if (res.settings) state.settings = res.settings;
      await refreshMultiModelPlan();
      await refreshHardware();
      if ($("mmApplyStatus")) {
        $("mmApplyStatus").textContent = res.ollama_restarted
          ? `Aplicado e Ollama sincronizado: ${res.message}`
          : `Aplicado: ${res.message}`;
      }
      btn.textContent = "Multi-Modelo Aplicado";
      setTimeout(() => (btn.textContent = "Salvar e Aplicar Multi-Modelo"), 1800);
    } catch (e) {
      if ($("mmApplyStatus")) $("mmApplyStatus").textContent = "Erro ao aplicar: " + e.message;
      btn.textContent = "Salvar e Aplicar Multi-Modelo";
    } finally {
      btn.disabled = false;
    }
  };

  $("btnSaveMediaModels").onclick = async () => {
    const updated = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        image_gen_model: $("cfgImageGenModel").value,
        video_gen_model: $("cfgVideoGenModel").value,
        audio_gen_model: $("cfgAudioGenModel").value,
      }),
    });
    state.settings = updated;
    $("btnSaveMediaModels").textContent = "Modelos de Midia Salvos";
    setTimeout(() => ($("btnSaveMediaModels").textContent = "Salvar Modelos de Midia"), 1500);
  };

  // Dynamic Ollama Model Tips (?) Panel
  $("btnModelTips").onclick = () => {
    const panel = $("modelTipsPanel");
    const opening = panel.classList.contains("hidden");
    panel.classList.toggle("hidden");
    $("btnModelTips").classList.toggle("active", opening);
    if (opening) {
      if (state.modelRecommendations) renderModelTips();
      else loadModelRecommendations(false);
    }
  };
  $("btnCloseModelTips").onclick = () => {
    $("modelTipsPanel").classList.add("hidden");
    $("btnModelTips").classList.remove("active");
  };
  $("btnRefreshModelTips").onclick = () => loadModelRecommendations(true);
  document.querySelectorAll(".tips-tab").forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll(".tips-tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.activeTipsCat = btn.dataset.cat || "popular";
      if ($("ollamaSearchFilter")) {
        $("ollamaSearchFilter").value = state.activeTipsCat === "popular" ? "all" : state.activeTipsCat;
      }
      renderModelTips();
    };
  });
  $("btnSearchOllamaModels").onclick = runOllamaLibrarySearch;
  $("ollamaSearchFilter").onchange = runOllamaLibrarySearch;
  $("ollamaSearchInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runOllamaLibrarySearch();
    }
  });

  // Pull Ollama model
  $("btnPullModel").onclick = async () => {
    const model = $("pullModelInput").value.trim();
    if (!model) return;
    const btn = $("btnPullModel");
    btn.disabled = true;
    btn.textContent = "Baixando...";
    $("pullStatus").textContent = `Baixando ${model} no Ollama...`;
    try {
      const resp = await fetch("/api/models/pull", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model }),
      });
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop() || "";
        for (const l of lines) {
          if (!l.startsWith("data:")) continue;
          try {
            const obj = JSON.parse(l.slice(5));
            if (obj.error) {
              $("pullStatus").textContent = "Erro: " + obj.error;
            } else if (obj.total && obj.completed) {
              const pct = Math.min(100, Math.round((obj.completed / obj.total) * 100));
              $("pullStatus").textContent = `${obj.status}: ${pct}%`;
            } else if (obj.status) {
              $("pullStatus").textContent = obj.status;
            }
          } catch (_) {}
        }
      }
      await refreshModels();
    } catch (e) {
      $("pullStatus").textContent = "Erro no download: " + e.message;
    } finally {
      btn.disabled = false;
      btn.textContent = "Baixar";
    }
  };

  // Update ALL installed Ollama models
  $("btnUpdateAllModels").onclick = async () => {
    const btn = $("btnUpdateAllModels");
    btn.disabled = true;
    btn.textContent = "Atualizando modelos...";
    $("pullStatus").textContent = "Verificando atualizacoes de todos os modelos instalados...";
    try {
      const resp = await fetch("/api/models/update-all", { method: "POST" });
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        for (const l of dec.decode(value).split("\n")) {
          if (!l.startsWith("data:")) continue;
          try {
            const obj = JSON.parse(l.slice(5));
            const prefix = obj.model ? `[${obj.index}/${obj.total_models} ${obj.model}] ` : "";
            if (obj.total && obj.completed) {
              const pct = Math.round((obj.completed / obj.total) * 100);
              $("pullStatus").textContent = `${prefix}${obj.status}: ${pct}%`;
            } else if (obj.status) {
              $("pullStatus").textContent = `${prefix}${obj.status}`;
            } else if (obj.error) {
              $("pullStatus").textContent = "Erro: " + obj.error;
            }
          } catch (_) {}
        }
      }
      await refreshModels();
    } catch (e) {
      $("pullStatus").textContent = "Erro ao atualizar modelos: " + e.message;
    } finally {
      btn.disabled = false;
      btn.textContent = "Atualizar Todos os Modelos Instalados";
    }
  };

  // External Ollama library link
  $("linkOllamaLibrary").onclick = async (e) => {
    e.preventDefault();
    await api("/api/open-url", { method: "POST", body: JSON.stringify({ url: "https://ollama.com/library" }) });
  };

  // Ollama Live Log controls
  $("btnToggleOllamaLog").onclick = () => {
    ollamaLogPaused = !ollamaLogPaused;
    $("btnToggleOllamaLog").textContent = ollamaLogPaused ? "Retomar" : "Pausar";
  };
  $("btnRefreshOllamaLog").onclick = () => {
    const prev = ollamaLogPaused;
    ollamaLogPaused = false;
    refreshOllamaLogs().finally(() => (ollamaLogPaused = prev));
  };
  $("btnClearOllamaLog").onclick = async () => {
    await api("/api/ollama/logs/clear", { method: "POST" });
    $("ollamaLogOutput").textContent = "Log limpo.";
  };

  const handleStopOllama = async (btn) => {
    const prev = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Encerrando...";
    try {
      const res = await api("/api/ollama/stop", { method: "POST", timeoutMs: 12000 });
      await Promise.all([refreshModels(), refreshHardware(), refreshOllamaLogs()]);
      if ($("urlStatusMsg")) $("urlStatusMsg").textContent = res.message || "Ollama encerrado.";
      btn.textContent = "Encerrado";
      setTimeout(() => (btn.textContent = prev), 1800);
    } catch (e) {
      btn.textContent = prev;
      alert("Erro ao encerrar Ollama: " + e.message);
    } finally {
      btn.disabled = false;
    }
  };
  $("btnStopOllamaLog").onclick = () => handleStopOllama($("btnStopOllamaLog"));
  $("btnStopOllamaHw").onclick = () => handleStopOllama($("btnStopOllamaHw"));

  // New Skill modal
  $("btnNewSkill").onclick = () => $("skillModal").classList.remove("hidden");
  $("btnCancelSkill").onclick = () => $("skillModal").classList.add("hidden");
  $("btnConfirmSkill").onclick = async () => {
    const skill_id = $("newSkillId").value.trim();
    const name = $("newSkillName").value.trim();
    const description = $("newSkillDesc").value.trim();
    const instructions = $("newSkillInstr").value.trim();
    if (!skill_id || !name) return alert("Preencha ID e Nome.");
    await api("/api/skills", {
      method: "POST",
      body: JSON.stringify({ skill_id, name, description, instructions }),
    });
    $("skillModal").classList.add("hidden");
    refreshSkills();
  };
}

init();
