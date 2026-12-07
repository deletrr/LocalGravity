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
  hfModels: [],
  modelRecommendations: null,
  activeTipsCat: "image",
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

  // Track files touched in this conversation
  if (["write_file", "edit_file", "read_file", "download_file"].includes(tname)) {
    const rawPath = args.path || args.destination || "";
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
    const running = (data.running_models || []).map((m) => `${m.name} (${m.size_vram_gb}GB VRAM)`).join(" | ");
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
  refreshModels().then(() => debugLog("refreshModels() ok")).catch((e) => debugLog("refreshModels() ERRO: " + e.message));
  refreshHfModels().then(() => debugLog("refreshHfModels() ok")).catch((e) => debugLog("refreshHfModels() ERRO: " + e.message));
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

  $("cfgOllamaUrl").value = cfg.ollama_url || "http://127.0.0.1:11434";
  $("cfgNumCtx").value = cfg.num_ctx || 16384;
  $("cfgNumGpu").value = cfg.num_gpu ?? 999;
  $("cfgNumThread").value = cfg.num_thread || 16;
  $("cfgTemp").value = cfg.temperature ?? 0.3;
  $("cfgMaxSteps").value = cfg.max_steps || 20;
  $("cfgKvCache").value = cfg.kv_cache_type || "q8_0";
  $("cfgMultiEnabled").checked = cfg.multi_model_enabled !== false;
  if ($("cfgHfToken")) $("cfgHfToken").value = cfg.hf_token || "";
}

function populateMediaModelSelects() {
  const mediaSpecs = [
    { id: "cfgImageGenModel", key: "image_gen_model", cat: "image" },
    { id: "cfgVideoGenModel", key: "video_gen_model", cat: "video" },
    { id: "cfgAudioGenModel", key: "audio_gen_model", cat: "audio" },
  ];
  mediaSpecs.forEach(({ id, key, cat }) => {
    const sel = $(id);
    if (!sel) return;
    const saved = state.settings[key] || "";
    sel.innerHTML = "";

    const noneOpt = document.createElement("option");
    noneOpt.value = "";
    noneOpt.textContent = "Nenhum configurado";
    sel.appendChild(noneOpt);

    // Matching HF models first, then other HF models
    const sortedHf = [...(state.hfModels || [])].sort((a, b) => (a.category === cat ? -1 : 1) - (b.category === cat ? -1 : 1));
    sortedHf.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = `hf:${m.repo_id}`;
      const sizeTxt = m.size_mb > 0 ? ` - ${m.size_mb} MB` : "";
      opt.textContent = `[HF ${m.category}] ${m.repo_id}${sizeTxt}`;
      sel.appendChild(opt);
    });

    (state.ollamaModels || []).forEach((m) => {
      const opt = document.createElement("option");
      opt.value = `ollama:${m.name}`;
      opt.textContent = `[Ollama] ${m.name} (${m.size_gb} GB)`;
      sel.appendChild(opt);
    });

    if (saved) {
      const exists = [...sel.options].some((o) => o.value === saved);
      if (!exists) {
        const custom = document.createElement("option");
        custom.value = saved;
        custom.textContent = saved;
        sel.appendChild(custom);
      }
      sel.value = saved;
    }
  });
}

async function refreshHfModels() {
  try {
    const data = await api("/api/hf/installed");
    state.hfModels = data.models || [];
    populateMediaModelSelects();
    const box = $("hfInstalledList");
    if (!box) return;
    if (!state.hfModels.length) {
      box.innerHTML = '<div class="muted-label">Nenhum modelo Hugging Face instalado localmente ainda.</div>';
      return;
    }
    box.innerHTML = state.hfModels
      .map((m) => {
        const sizeLabel = m.size_mb > 0 ? `${m.size_mb} MB` : "cache HF";
        const removeBtn =
          m.origin === "localgravity"
            ? `<button class="mini-btn unload-btn" onclick="deleteHfModel('${escapeHtml(m.slug)}')">Remover</button>`
            : "";
        return `
          <div class="hf-inst-item">
            <div class="hf-inst-meta">
              <span class="hf-inst-name" title="${escapeHtml(m.repo_id)}">${escapeHtml(m.repo_id)}</span>
              <span class="hf-inst-sub">${escapeHtml(m.category)} | ${sizeLabel}</span>
            </div>
            <div class="btn-row">
              <button class="mini-btn" onclick="assignHfMediaModel('${escapeHtml(m.repo_id)}', '${escapeHtml(m.category)}')">Usar</button>
              ${removeBtn}
            </div>
          </div>
        `;
      })
      .join("");
  } catch (_) {}
}

window.assignHfMediaModel = async function (repoId, cat) {
  const map = { image: "cfgImageGenModel", video: "cfgVideoGenModel", audio: "cfgAudioGenModel" };
  const keyMap = { image: "image_gen_model", video: "video_gen_model", audio: "audio_gen_model" };
  const targetId = map[cat] || "cfgImageGenModel";
  const key = keyMap[cat] || "image_gen_model";
  const val = `hf:${repoId}`;
  if ($(targetId)) $(targetId).value = val;
  const updated = await api("/api/settings", { method: "POST", body: JSON.stringify({ [key]: val }) });
  state.settings = updated;
  populateMediaModelSelects();
};

window.deleteHfModel = async function (slug) {
  if (!confirm("Remover os arquivos locais deste modelo Hugging Face?")) return;
  try {
    await api(`/api/hf/installed/${encodeURIComponent(slug)}`, { method: "DELETE" });
    await refreshHfModels();
  } catch (e) {
    alert("Erro ao remover modelo: " + e.message);
  }
};

async function loadModelRecommendations(force = false) {
  const listEl = $("modelTipsList");
  const metaEl = $("modelTipsMeta");
  if (!listEl) return;
  listEl.innerHTML = '<div class="muted-label">Consultando tendencias ao vivo no Hugging Face e Ollama...</div>';
  try {
    const data = await api(`/api/models/recommendations?force=${force ? "true" : "false"}`, { timeoutMs: 18000 });
    state.modelRecommendations = data;
    const ts = formatMsgTimestamp(data.updated_at);
    const srcTxt = data.source_status === "live" ? "ao vivo" : data.source_status === "partial" ? "parcial" : "offline";
    if (metaEl) metaEl.textContent = `Dicas (${srcTxt}) - ${ts.short} | Clique para preencher`;
    renderModelTips();
  } catch (e) {
    listEl.innerHTML = `<div class="muted-label">Nao foi possivel atualizar dicas: ${escapeHtml(e.message)}</div>`;
  }
}

function renderModelTips() {
  const listEl = $("modelTipsList");
  if (!listEl || !state.modelRecommendations) return;
  const cat = state.activeTipsCat || "image";
  const items = (state.modelRecommendations.categories || {})[cat] || [];
  if (!items.length) {
    listEl.innerHTML = '<div class="muted-label">Nenhuma recomendacao disponivel nesta categoria.</div>';
    return;
  }
  listEl.innerHTML = "";
  items.forEach((item) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tip-model-item";
    const badge = item.source === "ollama" ? "Ollama" : item.source === "huggingface_ollama" ? "HF->Ollama" : "HuggingFace";
    btn.innerHTML = `
      <div class="tip-model-head">
        <span class="tip-model-id">${escapeHtml(item.id)}</span>
        <span class="tip-model-badge">${badge}</span>
      </div>
      <div class="tip-model-note">${escapeHtml(item.note || "")}</div>
    `;
    btn.onclick = () => {
      const mode = item.install_mode || (cat === "ollama" ? "ollama" : cat === "hf_gguf" ? "ollama_hf" : "hf_local");
      $("pullSourceSelect").value = mode;
      updatePullSourceUI();
      if (mode === "hf_local" && $("hfCategorySelect")) {
        $("hfCategorySelect").value = item.category || "auto";
      }
      $("pullModelInput").value = item.id;
      $("pullModelInput").focus();
      $("pullStatus").textContent = `Selecionado: ${item.id}. Clique em Instalar para baixar.`;
    };
    listEl.appendChild(btn);
  });
}

function updatePullSourceUI() {
  const src = $("pullSourceSelect")?.value || "ollama";
  const hfBox = $("hfExtraFields");
  const inp = $("pullModelInput");
  if (hfBox) hfBox.classList.toggle("hidden", src !== "hf_local");
  if (inp) {
    if (src === "ollama") inp.placeholder = "ex: qwen3.5:9b, gemma4:12b, deepseek-r1:14b";
    else if (src === "ollama_hf") inp.placeholder = "ex: bartowski/Qwen2.5-7B-Instruct-GGUF:Q4_K_M";
    else inp.placeholder = "ex: stabilityai/sdxl-turbo, Wan-AI/Wan2.1-T2V-1.3B-Diffusers";
  }
}

function populateSpecialistSelects(models) {
  const specs = [
    { id: "cfgCoderModel", key: "coder_model" },
    { id: "cfgVisionModel", key: "vision_model" },
    { id: "cfgResearchModel", key: "research_model" },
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
      opt.textContent = `${m.name} (${m.size_gb} GB)`;
      sel.appendChild(opt);
    });
    populateSpecialistSelects(data.models);
    populateMediaModelSelects();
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

async function refreshHardware() {
  if (hwRefreshing) return;
  hwRefreshing = true;
  try {
    const hw = await api("/api/hardware");
    const dot = $("ollamaDot");
    const wasOffline = dot.classList.contains("offline");
    dot.className = "status-dot " + (hw.ollama_running ? "online" : "offline");
    if (hw.ollama_running && (wasOffline || !$("modelSelect").value)) {
      refreshModels();
    }

    const vramStr = hw.gpus.length
      ? `VRAM ${hw.used_vram_gb.toFixed(1)}/${hw.total_vram_gb.toFixed(0)}GB (${hw.gpus.length}x GPU)`
      : "CPU Only";
    $("hwSummary").textContent = `${vramStr} | CPU ${Math.round(hw.cpu_percent)}% | RAM ${hw.ram_used_gb.toFixed(1)}/${hw.ram_total_gb.toFixed(0)}GB`;

    const gpuVendorLabel = (rawName) => {
      const n = String(rawName || "").toLowerCase();
      if (n.includes("nvidia") || n.includes("geforce") || n.includes("rtx") || n.includes("gtx")) return "NVIDIA";
      if (n.includes("amd") || n.includes("radeon")) return "AMD";
      if (n.includes("intel") || n.includes("arc")) return "Intel";
      return "GPU";
    };
    const cards = [];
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
          <span>CPU (${hw.cpu_cores_physical}C / ${hw.cpu_cores_logical}T)</span>
          <span>${hw.cpu_percent.toFixed(0)}%</span>
        </div>
        <div class="hw-bar-track"><div class="hw-bar-fill" style="width:${hw.cpu_percent}%"></div></div>
      </div>
      <div class="hw-bar-card">
        <div class="hw-bar-head">
          <span>Memoria RAM</span>
          <span>${hw.ram_used_gb.toFixed(1)} / ${hw.ram_total_gb.toFixed(1)} GB (${hw.ram_percent.toFixed(0)}%)</span>
        </div>
        <div class="hw-bar-track"><div class="hw-bar-fill" style="width:${hw.ram_percent}%"></div></div>
      </div>
    `);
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
          if (["write_file", "edit_file", "delete_path", "move_or_copy", "download_file"].includes(payload.name)) {
            browseFiles(state.currentBrowseDir);
          }
          if (payload.name === "create_skill") refreshSkills();
          registerConversationToolRecord(payload);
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
  await refreshModels();
  await refreshHardware();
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
        coder_model: $("cfgCoderModel").value,
        vision_model: $("cfgVisionModel").value,
        research_model: $("cfgResearchModel").value,
      }),
    });
    state.settings = updated;
    await refreshModels();
    $("btnSaveSettings").textContent = "Configuracoes Salvas";
    setTimeout(() => ($("btnSaveSettings").textContent = "Salvar Configuracoes"), 1500);
  };

  $("btnSaveMultiModel").onclick = async () => {
    const updated = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        multi_model_enabled: $("cfgMultiEnabled").checked,
        coder_model: $("cfgCoderModel").value,
        vision_model: $("cfgVisionModel").value,
        research_model: $("cfgResearchModel").value,
      }),
    });
    state.settings = updated;
    $("btnSaveMultiModel").textContent = "Multi-Modelo Salvo";
    setTimeout(() => ($("btnSaveMultiModel").textContent = "Salvar Multi-Modelo"), 1500);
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

  // Dynamic Model Tips (?) Panel (Hugging Face + Ollama live trending)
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
      state.activeTipsCat = btn.dataset.cat || "image";
      renderModelTips();
    };
  });

  $("pullSourceSelect").onchange = updatePullSourceUI;
  updatePullSourceUI();

  // Install / Pull Model (Ollama, Hugging Face GGUF -> Ollama, or Hugging Face Local Media/Diffusers)
  $("btnPullModel").onclick = async () => {
    const rawModel = $("pullModelInput").value.trim();
    if (!rawModel) return;
    const src = $("pullSourceSelect")?.value || "ollama";
    const btn = $("btnPullModel");
    btn.disabled = true;
    btn.textContent = "Baixando...";

    try {
      let resp;
      if (src === "hf_local") {
        const hfToken = ($("cfgHfToken")?.value || "").trim();
        if (hfToken && hfToken !== state.settings.hf_token) {
          state.settings = await api("/api/settings", { method: "POST", body: JSON.stringify({ hf_token: hfToken }) });
        }
        const category = $("hfCategorySelect")?.value || "auto";
        $("pullStatus").textContent = `Iniciando download Hugging Face: ${rawModel}...`;
        resp = await fetch("/api/hf/download", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ repo_id: rawModel, category, hf_token: hfToken }),
        });
      } else {
        let model = rawModel;
        if (src === "ollama_hf" && !model.toLowerCase().startsWith("hf.co/") && !model.toLowerCase().includes("huggingface.co/")) {
          model = `hf.co/${model}`;
        }
        $("pullStatus").textContent = `Baixando ${model} no Ollama...`;
        resp = await fetch("/api/models/pull", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ model }),
        });
      }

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
      if (src === "hf_local") await refreshHfModels();
      else await refreshModels();
    } catch (e) {
      $("pullStatus").textContent = "Erro no download: " + e.message;
    } finally {
      btn.disabled = false;
      btn.textContent = "Instalar";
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

  // External Ollama & Hugging Face library links
  $("linkOllamaLibrary").onclick = async (e) => {
    e.preventDefault();
    await api("/api/open-url", { method: "POST", body: JSON.stringify({ url: "https://ollama.com/library" }) });
  };
  $("linkHuggingFaceHub").onclick = async (e) => {
    e.preventDefault();
    await api("/api/open-url", { method: "POST", body: JSON.stringify({ url: "https://huggingface.co/models" }) });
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
