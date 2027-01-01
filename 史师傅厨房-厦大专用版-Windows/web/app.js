
// ==================== Unified Theme-Aware Dialog (replaces native confirm/prompt) ====================
window.DocuLabDialog = (() => {
  let activeResolve = null;

  function _open({ mode, title, message, defaultValue = "", okText = "确定", cancelText = "取消" }) {
    const backdrop = document.getElementById("doculabDialogModal");
    const titleEl = document.getElementById("dlDialogTitle");
    const msgEl = document.getElementById("dlDialogMsg");
    const inpEl = document.getElementById("dlDialogInput");
    const okBtn = document.getElementById("dlDialogOk");
    const cancelBtn = document.getElementById("dlDialogCancel");
    if (!backdrop || !msgEl || !okBtn || !cancelBtn) {
      return Promise.resolve(mode === "prompt" ? window.prompt(message, defaultValue) : window.confirm(message));
    }
    if (activeResolve) {
      const prev = activeResolve;
      activeResolve = null;
      prev(mode === "prompt" ? null : false);
    }
    if (titleEl) titleEl.textContent = title || (mode === "prompt" ? "请输入" : "确认操作");
    msgEl.textContent = message || "";
    okBtn.textContent = okText;
    cancelBtn.textContent = cancelText;
    if (mode === "prompt") {
      inpEl.classList.remove("hidden");
      inpEl.value = defaultValue == null ? "" : String(defaultValue);
    } else {
      inpEl.classList.add("hidden");
      inpEl.value = "";
    }
    backdrop.classList.remove("hidden");

    return new Promise((resolve) => {
      activeResolve = resolve;
      const cleanup = (val) => {
        backdrop.classList.add("hidden");
        okBtn.removeEventListener("click", onOk);
        cancelBtn.removeEventListener("click", onCancel);
        backdrop.removeEventListener("click", onBackdrop);
        document.removeEventListener("keydown", onKey, true);
        if (activeResolve === resolve) activeResolve = null;
        resolve(val);
      };
      const onOk = () => cleanup(mode === "prompt" ? inpEl.value : true);
      const onCancel = () => cleanup(mode === "prompt" ? null : false);
      const onBackdrop = (e) => { if (e.target === backdrop) onCancel(); };
      const onKey = (e) => {
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onCancel(); }
        else if (e.key === "Enter" && (mode === "prompt" || document.activeElement === okBtn)) {
          e.preventDefault(); e.stopPropagation(); onOk();
        }
      };
      okBtn.addEventListener("click", onOk);
      cancelBtn.addEventListener("click", onCancel);
      backdrop.addEventListener("click", onBackdrop);
      document.addEventListener("keydown", onKey, true);
      setTimeout(() => {
        if (mode === "prompt") { inpEl.focus(); inpEl.select(); }
        else okBtn.focus();
      }, 20);
    });
  }

  return {
    confirm(message, opts = {}) {
      return _open({ mode: "confirm", message, ...opts });
    },
    prompt(message, defaultValue = "", opts = {}) {
      return _open({ mode: "prompt", message, defaultValue, ...opts });
    },
  };
})();

document.addEventListener("click", (e) => {
  const menu = document.getElementById("obsMoreExportMenu");
  if (!menu || !menu.open) return;
  if (!menu.contains(e.target) || e.target.closest(".obs-more-item")) {
    menu.open = false;
  }
});

/* =========================================================
   DocuLab v2.8 — Cross-Platform Frontend Controller
   ========================================================= */

const state = {
  providers: [],
  settings: {},
  projects: [],
  documents: [],
  currentProjectId: null,
  currentDocId: null,
  currentDoc: null,
  selectedProviderId: "minicpm",
  selectedProjectEditId: null,
  viewMode: "side",
  activeSegIndex: 0,
  viewer: {
    zoom: 1,
    rotate: 0,
    highContrast: false,
    isPdf: false,
    pdfDoc: null,
    pdfPage: 1,
    pdfTotal: 1,
    pdfScrollMode: (() => { try { return localStorage.getItem("ss_pdf_scroll_mode") !== "0"; } catch (_) { return true; } })(),
    pdfScrollObserver: null,
    pdfScrollPages: new Map(),
    pdfProgrammaticScrollUntil: 0,
    loadedDocId: null,
    loadToken: 0,
    renderTask: null,
  },
};

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

async function api(path, options = {}) {
  let res;
  try {
    res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
  } catch (err) {
    if (err && err.name === "AbortError") throw err;
    setServiceUI(false);
    throw new Error("无法连接本地服务，请双击「启动_厦大专用版.bat」重新启动后刷新页面。");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
  return data;
}

function toast(msg, type = "info", durationMs = null) {
  const container = $("#toastContainer");
  if (!container) return;
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.setAttribute("role", type === "error" ? "alert" : "status");

  const dot = document.createElement("span");
  dot.className = "toast-dot";
  const text = document.createElement("span");
  text.className = "toast-msg";
  text.textContent = String(msg || "");
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close";
  closeBtn.title = "关闭通知";
  closeBtn.setAttribute("aria-label", "关闭通知");
  closeBtn.textContent = "×";

  el.appendChild(dot);
  el.appendChild(text);
  el.appendChild(closeBtn);
  container.appendChild(el);

  const defaultMs = type === "error" ? 10000 : 4200;
  const ttl = typeof durationMs === "number" ? durationMs : defaultMs;
  let timer = null;
  let closed = false;

  const dismiss = () => {
    if (closed) return;
    closed = true;
    if (timer) clearTimeout(timer);
    el.classList.add("toast-leaving");
    setTimeout(() => el.remove(), 220);
  };
  const arm = (ms) => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(dismiss, ms);
  };

  closeBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    dismiss();
  });
  el.addEventListener("mouseenter", () => {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
  });
  el.addEventListener("mouseleave", () => {
    if (!closed) arm(2500);
  });

  arm(ttl);
}

const _aiTaskStack = [];
let _aiTaskSeq = 0;

function renderAiTaskCapsule() {
  const cap = $("#aiTaskCapsule");
  if (!cap) return;
  if (!_aiTaskStack.length) {
    cap.classList.add("hidden");
    document.body.classList.remove("has-ai-task");
    return;
  }
  const top = _aiTaskStack[_aiTaskStack.length - 1];
  const textEl = $("#aiTaskCapsuleText");
  const badgeEl = $("#aiTaskCapsuleBadge");
  if (textEl) textEl.textContent = top.label;
  if (badgeEl) {
    if (_aiTaskStack.length > 1) {
      badgeEl.textContent = `共 ${_aiTaskStack.length} 项`;
      badgeEl.classList.remove("hidden");
    } else {
      badgeEl.classList.add("hidden");
    }
  }
  cap.dataset.docId = top.docId || "";
  cap.classList.remove("hidden");
  document.body.classList.add("has-ai-task");
}

function beginAiTask(label, docId = null, isPrefetch = false) {
  const id = ++_aiTaskSeq;
  _aiTaskStack.push({ id, label: label || "正在处理...", docId: docId || null, isPrefetch: Boolean(isPrefetch) });
  renderAiTaskCapsule();
  return id;
}

function endAiTask(id) {
  const idx = _aiTaskStack.findIndex((t) => t.id === id);
  let wasPrefetch = false;
  if (idx >= 0) {
    wasPrefetch = Boolean(_aiTaskStack[idx].isPrefetch);
    _aiTaskStack.splice(idx, 1);
  }
  renderAiTaskCapsule();
  if (!wasPrefetch && _aiTaskStack.length === 0 && typeof scheduleSilentNextPagePrefetch === "function") {
    scheduleSilentNextPagePrefetch(1500);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const cap = $("#aiTaskCapsule");
  if (cap) {
    cap.addEventListener("click", () => {
      const targetId = cap.dataset.docId;
      if (targetId && String(state.currentDocId) !== String(targetId)) {
        if (typeof selectDocument === "function") selectDocument(Number(targetId) || targetId);
      }
    });
  }
});

function showLoading(text = "正在处理...") {
  $("#loadingText").textContent = text;
  $("#loadingOverlay").classList.remove("hidden");
}

function hideLoading() {
  $("#loadingOverlay").classList.add("hidden");
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function setServiceUI(running) {
  const b = $("#serviceStatusBadge");
  if (b) b.innerHTML = running ? `<span class="status-dot on"></span>运行中` : `<span class="status-dot"></span>已停止`;
}

// ---------------- Navigation ----------------
function switchView(viewName) {
  if (viewName !== "writer" && window.DocuLabWriter && typeof window.DocuLabWriter.flushSave === "function") {
    window.DocuLabWriter.flushSave();
  }
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === viewName));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${viewName}`));
  if (viewName === "writer" && window.DocuLabWriter) window.DocuLabWriter.onViewActivated(state.currentProjectId);
  if (viewName === "obsidian") refreshObsidianPreview();
  if (viewName === "projects") renderProjectsView();
  if (viewName === "providers") renderProvidersView();
}

// ---------------- Init ----------------
function applyTheme(theme) {
  const valid = ["blue", "sage", "warm", "dark"].includes(theme) ? theme : "blue";
  if (valid === "blue") delete document.body.dataset.theme;
  else document.body.dataset.theme = valid;
  $$(".theme-btn").forEach((b) => b.classList.toggle("active", b.dataset.theme === valid));
  try { localStorage.setItem("ss_ui_theme", valid); } catch (_) {}
}

let _restoringSession = false;
let _lastSessionSaveTimer = null;
let _lastSessionServerKey = "";

function buildLastSessionPayload() {
  if (!state.currentProjectId) return null;
  return {
    projectId: state.currentProjectId,
    docId: state.currentDocId || null,
    segIndex: typeof state.activeSegIndex === "number" ? state.activeSegIndex : 0,
    pdfPage: state.viewer.isPdf ? (state.viewer.pdfPage || 1) : 1,
    ts: Date.now(),
  };
}

function flushLastSessionToServer(payload, useKeepalive = false) {
  if (!payload || !payload.projectId) return;
  const key = `${payload.projectId}|${payload.docId || ""}|${payload.segIndex}|${payload.pdfPage}`;
  if (!useKeepalive && key === _lastSessionServerKey) return;
  _lastSessionServerKey = key;
  try {
    const serialized = JSON.stringify(payload);
    if (state.settings) state.settings.last_session = serialized;
    fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ last_session: serialized }),
      keepalive: Boolean(useKeepalive),
    }).catch(() => {});
  } catch (_) {}
}

function saveLastSession(immediate = false) {
  if (_restoringSession) return;
  try {
    const payload = buildLastSessionPayload();
    if (!payload) return;
    const serialized = JSON.stringify(payload);
    localStorage.setItem("ss_last_session", serialized);
    if (state.settings) state.settings.last_session = serialized;
    if (immediate) {
      if (_lastSessionSaveTimer) {
        clearTimeout(_lastSessionSaveTimer);
        _lastSessionSaveTimer = null;
      }
      flushLastSessionToServer(payload, true);
    } else {
      if (_lastSessionSaveTimer) clearTimeout(_lastSessionSaveTimer);
      _lastSessionSaveTimer = setTimeout(() => {
        _lastSessionSaveTimer = null;
        flushLastSessionToServer(payload, false);
      }, 450);
    }
  } catch (_) {}
}

function pickBestLastSession() {
  let localSess = null;
  let serverSess = null;
  try {
    localSess = JSON.parse(localStorage.getItem("ss_last_session") || "null");
  } catch (_) {}
  try {
    if (state.settings && state.settings.last_session) {
      serverSess = typeof state.settings.last_session === "string"
        ? JSON.parse(state.settings.last_session)
        : state.settings.last_session;
    }
  } catch (_) {}
  const validLocal = localSess && localSess.projectId ? localSess : null;
  const validServer = serverSess && serverSess.projectId ? serverSess : null;
  if (validLocal && validServer) {
    return (Number(validServer.ts) || 0) >= (Number(validLocal.ts) || 0) ? validServer : validLocal;
  }
  return validServer || validLocal || null;
}

// First-run choices must be explicit: an untouched database also contains two defaults.
async function askForCampusKey() {
  const campus = state.providers.find(p => p.id === "xmu");
  const settings = state.settings;
  if (campus?.api_key || (settings.xmu_ocr_chosen === "1" && settings.xmu_translate_chosen === "1")) return;
  const dialog = $("#campusWelcome"), key = $("#campusKey");
  const ocr = $("#campusOcr"), trans = $("#campusModel");
  const bind = $("#campusStart"), skip = $("#campusSkip");
  const save = $("#campusSave"), test = $("#campusTest"), status = $("#campusStatus");
  const providers = state.providers;
  const options = (select, kind) => {
    const isOcr = kind === "ocr";
    const preferred = isOcr ? "minicpm" : "xmu";
    const rank = p => p.id === preferred ? 0 : isProviderReady(p) ? 1 : 2;
    const rows = [];
    for (const p of [...providers].sort((a, b) => rank(a) - rank(b))) {
      if (!isOcr && isOcrOnlyProvider(p)) continue;
      const group = document.createElement("optgroup");
      group.label = p.name;
      const models = (p.models || []).filter(m => !isOcr || m.vision);
      if (!models.length) continue;
      if (p.id === "xmu") models.sort((a,b) => Number(b.id.endsWith("-local")) - Number(a.id.endsWith("-local")));
      for (const m of models) {
        const label = p.id === "xmu" ? (m.id.endsWith("-local") ? "厦大校内" : m.id === "deepseek-v4.1-flash" ? "厦大云端" : "厦大") : p.name;
        const needsSetup = !isProviderReady(p) && p.id !== "xmu";
        const title = p.id === "minicpm" ? "MiniCPM-OCR 1.0 · 本机识别" : label + " · " + m.id;
        group.append(new Option(title + (needsSetup ? "（待配置）" : ""), String(rows.length)));
        rows.push({p, m});
      }
      select.append(group);
    }
    const old = rows.findIndex(({p,m}) => p.id === settings[kind + "_provider_id"] && m.id === settings[kind + "_model_id"]);
    if (old >= 0 && (settings["xmu_" + kind + "_chosen"] === "1" ||
        (isOcr && settings.ocr_provider_id !== "openai"))) select.value = String(old);
    return () => rows[Number(select.value)];
  };
  const selectedOcr = options(ocr, "ocr"), selectedTrans = options(trans, "translate");
  const refresh = () => {
    const engine = selectedOcr().p, translator = selectedTrans().p;
    const notes = [];
    if (engine.id === "minicpm") notes.push("MiniCPM 无需密钥。已附带权重，首次识别需联网安装组件，之后可离线使用。");
    if (translator.id === "xmu" && !bind.checked) notes.push("已选厦大模型，可稍后绑定密钥再翻译。");
    if ([engine, translator].some(p => p.id !== "xmu" && !isProviderReady(p))) {
      notes.push("待配置的模型须在「平台设置」中启用并填写连接信息。");
    }
    if (bind.checked && translator.id !== "xmu") notes.push("测试仅验证厦大密钥，不改变所选翻译模型。");
    $("#campusHint").textContent = notes.join("");
    $("#campusCredentials").hidden = test.hidden = !bind.checked;
    key.required = bind.checked;
    if (!bind.checked) key.value = "";
    save.textContent = bind.checked ? "仅保存并进入" : "保存选择并进入";
    save.classList.toggle("btn-primary", !bind.checked);
    save.classList.toggle("btn-soft", bind.checked);
    status.textContent = "";
  };
  bind.onchange = () => { refresh(); if (bind.checked) key.focus(); };
  skip.onchange = ocr.onchange = trans.onchange = refresh;
  refresh();
  let busy = false;
  const closed = new Promise(resolve => dialog.addEventListener("close", () => {
    key.value = "";
    resolve(dialog.returnValue);
  }, { once: true }));
  dialog.oncancel = e => { if (busy) e.preventDefault(); };
  dialog.onkeydown = e => e.stopPropagation();
  $("#campusBind").onsubmit = async e => {
    e.preventDefault();
    if (busy) return;
    if (bind.checked && !key.value.trim()) {
      status.textContent = "请填写个人 API Key，或选择「暂不绑定」。";
      key.focus();
      return;
    }
    const engine = selectedOcr(), translator = selectedTrans();
    const verify = bind.checked && e.submitter === test;
    const body = {
      ocr_provider_id: engine.p.id, ocr_model_id: engine.m.id,
      translate_provider_id: translator.p.id, translate_model_id: translator.m.id,
      bind_key: bind.checked, test: verify,
    };
    if (bind.checked) body.api_key = key.value.trim();
    busy = true;
    const controls = [skip, bind, ocr, trans, save, test, key];
    controls.forEach(el => el.disabled = true);
    status.textContent = verify ? "正在连接南强智枢…" : "正在保存选择…";
    try {
      const result = await api("/api/xmu/setup", {method: "POST", body: JSON.stringify(body)});
      dialog.close(result.tested ? "tested" : bind.checked ? "bound" : "saved");
    } catch (error) {
      status.textContent = error.message;
    } finally {
      busy = false;
      controls.forEach(el => el.disabled = false);
    }
  };
  dialog.showModal();
  const action = await closed;
  if (action) {
    await Promise.all([loadProviders(), loadSettings()]);
    toast(action === "tested" ? "模型已保存，厦大密钥测试通过。" :
          action === "bound" ? "模型和厦大密钥已保存，尚未测试连接。" : "已保存 OCR 引擎和翻译与研读模型。", "success");
  }
}

async function initApp() {
  try {
    const cachedTheme = localStorage.getItem("ss_ui_theme");
    if (cachedTheme) applyTheme(cachedTheme);
  } catch (_) {}
  bindEvents();
  initResizableSplitters();
  initCropTool();
  initCitationAndBibTools();
  try {
    const [healthData] = await Promise.all([
      fetch("/api/health", { cache: "no-store" }).then((r) => r.json()).catch(() => null),
      loadProviders(),
      loadSettings(),
      loadProjects(),
    ]);
    setServiceUI(true);
    if (state.settings.ui_theme) applyTheme(state.settings.ui_theme);
    await askForCampusKey();
    if (healthData && healthData.version) {
      const verStr = `厦大专用版 ${healthData.version.split("-")[0]}`;
      if ($("#settingsVerBadge")) $("#settingsVerBadge").textContent = verStr;
      if ($("#btnAppVersion")) $("#btnAppVersion").textContent = verStr;
      if ($("#aboutVersionText")) $("#aboutVersionText").textContent = verStr;
      if (healthData.developer && $("#aboutDeveloperText")) $("#aboutDeveloperText").textContent = healthData.developer;
      if (healthData.release_date && $("#aboutReleaseDateText")) $("#aboutReleaseDateText").textContent = `Release Date: ${healthData.release_date}`;
    }
  } catch (e) {
    toast(e.message, "error");
    return;
  }
  if (state.settings.ui_theme) applyTheme(state.settings.ui_theme);
  const lastSess = pickBestLastSession();
  if (state.projects.length) {
    const matchedProj = lastSess && state.projects.find((p) => p.id === lastSess.projectId);
    state.currentProjectId = matchedProj ? matchedProj.id : state.projects[0].id;
    state.selectedProjectEditId = state.currentProjectId;
  }
  renderProjectSelect();
  let restoredDoc = false;
  let restoredPdfPage = 1;
  _restoringSession = true;
  try {
    if (lastSess && lastSess.projectId === state.currentProjectId && lastSess.docId) {
      restoredPdfPage = Math.max(1, Number(lastSess.pdfPage) || 1);
      await loadDocuments(lastSess.docId, {
        targetSegIndex: typeof lastSess.segIndex === "number" ? lastSess.segIndex : undefined,
        targetPdfPage: restoredPdfPage,
      });
      restoredDoc = Boolean(state.currentDoc && state.currentDoc.id === lastSess.docId);
    } else {
      await loadDocuments();
    }
  } finally {
    _restoringSession = false;
  }
  if (restoredDoc && state.currentDoc) {
    saveLastSession(false);
    const rawTitle = (state.currentDoc.title || state.currentDoc.filename || "未命名文献").trim();
    const shortTitle = rawTitle.length > 24 ? `${rawTitle.slice(0, 24)}…` : rawTitle;
    const pageHint = state.viewer.isPdf && restoredPdfPage > 1 ? ` · 第 ${restoredPdfPage} 页` : "";
    toast(`已回到上次阅读位置：《${shortTitle}》${pageHint}`, "info", 3200);
  }
  updateSidebarModelStatus();
  populateObsidianConfig();
  populateNetworkConfig();
  applyAppBranding();
  if (typeof loadStorageInfo === "function") loadStorageInfo();

  // Periodic health check
  setInterval(async () => {
    try {
      const r = await fetch("/api/health", { cache: "no-store" });
      if (r.ok) {
        const d = await r.json().catch(() => ({}));
        setServiceUI(d.active !== false);
      } else setServiceUI(false);
    } catch (_) {
      setServiceUI(false);
    }
  }, 6000);
}

async function loadProviders() {
  const data = await api("/api/providers");
  state.providers = data.providers || [];
  if (!state.providers.find((p) => p.id === state.selectedProviderId) && state.providers.length) {
    state.selectedProviderId = state.providers[0].id;
  }
}

async function loadSettings() {
  const data = await api("/api/settings");
  state.settings = data.settings || {};
}

async function loadProjects() {
  const data = await api("/api/projects");
  state.projects = data.projects || [];
}

async function loadDocuments(preferredDocId = null, selectOpts = {}) {
  const q = state.currentProjectId ? `?project_id=${encodeURIComponent(state.currentProjectId)}&summary=1` : "?summary=1";
  const data = await api(`/api/documents${q}`);
  state.documents = data.documents || [];
  renderDocSelect();
  if (state.documents.length) {
    const wanted = preferredDocId || state.currentDocId;
    const target = state.documents.find((d) => d.id === wanted) || state.documents[0];
    await selectDocument(target.id, selectOpts);
  } else {
    state.currentDocId = null;
    state.currentDoc = null;
    renderCurrentDocument();
    saveLastSession();
  }
}

function isProviderReady(p) {
  if (!p) return false;
  if (!p.enabled) return false;
  if (p.id === "ollama" || p.id === "minicpm") return true;
  if (p.api_type === "mineru" && p.base_url && !p.base_url.toLowerCase().includes("mineru.net")) return true;
  if (p.api_type === "paddleocr" && p.base_url && !p.base_url.toLowerCase().includes("aistudio-app.com") && !p.base_url.toLowerCase().includes("/ocr/jobs")) return Boolean(p.base_url.trim());
  return Boolean(p.has_api_key || (p.api_key && p.api_key.trim()));
}

function isOcrOnlyProvider(p) {
  return p && (p.api_type === "minicpm" || p.api_type === "paddleocr" || p.api_type === "mineru");
}

const modelPickerState = {
  openKind: null,
  expandedProviders: { ocr: new Set(), trans: new Set() },
};

function closeModelPickers() {
  modelPickerState.openKind = null;
  ["#ocrModelPickerPanel", "#transModelPickerPanel"].forEach((s) => { if ($(s)) $(s).classList.add("hidden"); });
  ["#ocrModelPickerBtn", "#transModelPickerBtn"].forEach((s) => { if ($(s)) $(s).classList.remove("open"); });
}

function getVerifiedModelGroups(kind) {
  const readyProviders = state.providers.filter(isProviderReady);
  const groups = [];
  readyProviders.forEach((p) => {
    if (kind === "trans" && isOcrOnlyProvider(p)) return;
    const verifiedModels = (p.models || []).filter((m) => Boolean(m && m.verified && (kind !== "ocr" || p.id !== "xmu" || m.vision)));
    if (verifiedModels.length) groups.push({ provider: p, models: verifiedModels });
  });
  return groups;
}

function renderSidebarModelPicker(kind) {
  const isOcr = kind === "ocr";
  const labelEl = $(isOcr ? "#ocrModelPickerLabel" : "#transModelPickerLabel");
  const btnEl = $(isOcr ? "#ocrModelPickerBtn" : "#transModelPickerBtn");
  const panelEl = $(isOcr ? "#ocrModelPickerPanel" : "#transModelPickerPanel");
  if (!labelEl || !panelEl) return;

  const curPid = isOcr ? (state.settings.ocr_provider_id || "") : (state.settings.translate_provider_id || "");
  const curMid = isOcr ? (state.settings.ocr_model_id || "") : (state.settings.translate_model_id || "");
  const curProv = state.providers.find((p) => p.id === curPid);
  const groups = getVerifiedModelGroups(kind);

  if (curMid) {
    labelEl.textContent = curMid;
    if (btnEl) btnEl.title = `${curProv ? curProv.name + " · " : ""}${curMid}（点击切换已测通模型）`;
  } else {
    labelEl.textContent = groups.length ? "选择已测通模型" : "未测通（点设置）";
    if (btnEl) btnEl.title = "前往模型服务设置测试或勾选模型";
  }

  const expSet = modelPickerState.expandedProviders[kind];
  if (curPid && groups.some((g) => g.provider.id === curPid)) expSet.add(curPid);
  if (expSet.size === 0 && groups.length > 0 && groups.length <= 3) {
    groups.forEach((g) => expSet.add(g.provider.id));
  }

  const titleText = isOcr ? "已测通 · 视觉识别 (OCR)" : "已测通 · 翻译与研读";
  let bodyHtml = "";
  if (!groups.length) {
    bodyHtml = `<div class="hint-text" style="padding:14px 10px;text-align:center;margin:0;">暂无已测通模型。<br/>请在「模型设置」中点击「测试连接并自动保存」或手动勾选模型。</div>`;
  } else {
    bodyHtml = groups.map(({ provider: p, models }) => {
      const isExp = expSet.has(p.id);
      const itemsHtml = models.map((m) => {
        const activeCls = (p.id === curPid && m.id === curMid) ? " active" : "";
        return `<button type="button" class="doc-picker-item${activeCls}" data-kind="${kind}" data-pid="${escapeHtml(p.id)}" data-mid="${escapeHtml(m.id)}" title="${escapeHtml(p.name)} · ${escapeHtml(m.id)}"><span class="doc-picker-item-title">${escapeHtml(m.id)}</span>${m.vision ? `<span class="vision-tag">视觉</span>` : ""}</button>`;
      }).join("");
      return `
        <div class="doc-picker-folder-group">
          <button type="button" class="doc-picker-folder-head" data-kind="${kind}" data-prov-group="${escapeHtml(p.id)}">
            <span class="doc-picker-folder-arrow">${isExp ? "▾" : "▸"}</span>
            <span class="doc-picker-folder-name">${escapeHtml(p.name)}</span>
            <span class="doc-picker-folder-meta">${models.length} 个</span>
          </button>
          <div class="doc-picker-folder-children${isExp ? "" : " hidden"}">${itemsHtml}</div>
        </div>`;
    }).join("");
  }

  panelEl.innerHTML = `
    <div class="model-picker-head"><span>${titleText}</span></div>
    <div class="model-picker-list">${bodyHtml}</div>
    <div class="model-picker-foot"><button type="button" class="model-picker-foot-btn" data-go-providers="1">前往模型服务设置测试 / 勾选更多模型 →</button></div>
  `;
}

function openModelPicker(kind) {
  closeDocPicker();
  if (modelPickerState.openKind === kind) { closeModelPickers(); return; }
  closeModelPickers();
  modelPickerState.openKind = kind;
  renderSidebarModelPicker(kind);
  const btn = $(kind === "ocr" ? "#ocrModelPickerBtn" : "#transModelPickerBtn");
  const panel = $(kind === "ocr" ? "#ocrModelPickerPanel" : "#transModelPickerPanel");
  if (!btn || !panel) return;
  btn.classList.add("open");
  panel.classList.remove("hidden");
  const rect = btn.getBoundingClientRect();
  const left = Math.min(rect.right + 8, window.innerWidth - 296);
  const bottom = Math.max(12, window.innerHeight - rect.bottom);
  panel.style.left = `${Math.max(8, left)}px`;
  panel.style.bottom = `${bottom}px`;
  panel.style.top = "auto";
}

function canTranslateLocalOcr() {
  const trans = state.providers.find(p => p.id === state.settings.translate_provider_id);
  if (!isProviderReady(trans)) return false;
  if (state.settings.strict_offline_mode !== "1") return true;
  try {
    return ["localhost", "127.0.0.1", "[::1]"].includes(new URL(trans.base_url).hostname);
  } catch (_) { return false; }
}

window.addEventListener("doculab:offline", ({ detail }) => {
  state.settings.strict_offline_mode = detail ? "1" : "0";
  if (state.providers.length) updateSidebarModelStatus();
});

function updateSidebarModelStatus() {
  renderSidebarModelPicker("ocr");
  renderSidebarModelPicker("trans");
  const local = state.settings.ocr_provider_id === "minicpm";
  const button = $("#btnOcrAndTranslate");
  if (button) {
    const offline = local && !canTranslateLocalOcr();
    button.lastChild.textContent = offline ? "本机识别原文" : "一键识别并翻译";
    button.title = offline ? "使用 MiniCPM 离线识别本页" : "一键识别并对照翻译当前页";
  }
  const prompt = $("#docSourcePromptInput");
  if (prompt) prompt.closest(".param-source-prompt-row").classList.toggle("hidden", local);
  const prefetch = $("#chkPrefetchNextPage");
  if (prefetch) prefetch.closest("label").classList.toggle("hidden", local);
}

// ---------------- Image Optimization for High-Accuracy OCR ----------------
function getOcrImageCompressionParams(docTypeOverride = null) {
  const dt = String(
    docTypeOverride ||
    ($("#docTypeSelect") && $("#docTypeSelect").value) ||
    (state.currentDoc && state.currentDoc.doc_type) ||
    "handwritten"
  ).trim();
  // v3.6.5: 印刷体/古籍名录采用 1600px / 0.85 轻量高清压缩，体积减半、提速显著且不损识别精度；
  // 手写体、混排与历史图像保留 2200px / 0.92 全高清分辨率，完整保留细小眉批、花押与连笔字迹。
  if (dt === "print") {
    return { maxDim: 1600, quality: 0.85, pdfScale: 1.55 };
  }
  return { maxDim: 2200, quality: 0.92, pdfScale: 1.9 };
}

async function captureOptimizedImageForOcr(docTypeOverride = null) {
  const { maxDim, quality } = getOcrImageCompressionParams(docTypeOverride);
  if (state.viewer.isPdf) {
    const canvas = await ensureActivePdfCanvas();
    if (!canvas || !canvas.width) return null;
    if (Math.max(canvas.width, canvas.height) > maxDim) {
      const ratio = maxDim / Math.max(canvas.width, canvas.height);
      const out = document.createElement("canvas");
      out.width = Math.round(canvas.width * ratio);
      out.height = Math.round(canvas.height * ratio);
      out.getContext("2d").drawImage(canvas, 0, 0, out.width, out.height);
      return { b64: out.toDataURL("image/jpeg", quality).split(",")[1], mime: "image/jpeg" };
    }
    return { b64: canvas.toDataURL("image/jpeg", quality).split(",")[1], mime: "image/jpeg" };
  }
  const img = $("#docImage");
  if (!img || img.classList.contains("hidden") || !img.naturalWidth) return null;

  let w = img.naturalWidth;
  let h = img.naturalHeight;
  if (Math.max(w, h) > maxDim) {
    const ratio = maxDim / Math.max(w, h);
    w = Math.round(w * ratio);
    h = Math.round(h * ratio);
  }
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d");
  if (state.viewer.highContrast) {
    ctx.filter = "contrast(1.45) brightness(1.05) grayscale(0.4)";
  }
  ctx.drawImage(img, 0, 0, w, h);
  return { b64: canvas.toDataURL("image/jpeg", quality).split(",")[1], mime: "image/jpeg" };
}

// ---------------- Workbench Rendering ----------------
function renderProjectSelect() {
  $("#projectSelect").innerHTML = state.projects
    .map((p) => `<option value="${p.id}" ${p.id === state.currentProjectId ? "selected" : ""}>${escapeHtml(p.name)}</option>`)
    .join("");
}

const docPickerState = { open: false, search: "", expandedFolders: new Set() };

function getCurrentProjectObj() {
  return (state.projects || []).find((p) => p.id === state.currentProjectId) || null;
}

function getDocFilenameFolder(doc) {
  if (!doc) return "";
  const raw = String(doc.filename || "").replace(/\\/g, "/").trim();
  if (!raw || !raw.includes("/")) return "";
  const parts = raw.split("/").filter(Boolean);
  if (parts.length < 2) return "";
  return parts.slice(0, -1).join("/");
}

function getDocFolderName(doc) {
  if (!doc) return "";
  const cf = String(doc.custom_folder || "").trim();
  if (cf === "__ROOT__") return "";
  if (cf) return cf;
  return getDocFilenameFolder(doc);
}

function getAllProjectFolders() {
  const seen = new Set();
  const list = [];
  const proj = getCurrentProjectObj();
  if (proj && Array.isArray(proj.custom_folders)) {
    for (const f of proj.custom_folders) {
      const s = String(f || "").trim();
      if (s && !seen.has(s)) { seen.add(s); list.push(s); }
    }
  }
  for (const d of (state.documents || [])) {
    const f = getDocFolderName(d);
    if (f && !seen.has(f)) { seen.add(f); list.push(f); }
  }
  return list;
}

function syncProjectInState(updatedProj) {
  if (!updatedProj || !updatedProj.id) return;
  const idx = (state.projects || []).findIndex((p) => p.id === updatedProj.id);
  if (idx >= 0) state.projects[idx] = { ...state.projects[idx], ...updatedProj };
}

async function createDocFolderInteractive() {
  const pid = state.currentProjectId;
  if (!pid) return toast("请先选择一个研究项目", "error");
  const raw = await window.DocuLabDialog.prompt("请输入新分类名称（如：冷战科技史、核心专著、一手档案）：", "");
  if (raw === null) return;
  const name = raw.replace(/\\/g, "/").trim().replace(/^\/+|\/+$/g, "");
  if (!name || name === "__ROOT__") return toast("分类名称不能为空", "error");
  try {
    const res = await api(`/api/projects/${encodeURIComponent(pid)}/folders`, {
      method: "POST",
      body: JSON.stringify({ name }),
    });
    if (res && res.project) syncProjectInState(res.project);
    docPickerState.expandedFolders.add(name);
    renderDocSelect();
    toast(`已新建分类「${name}」，可将文献直接拖拽至此归类`, "success");
    return name;
  } catch (e) {
    toast(`新建分类失败：${e.message}`, "error");
    return "";
  }
}

async function renameDocFolderInteractive(oldName) {
  const pid = state.currentProjectId;
  if (!pid || !oldName) return;
  const raw = await window.DocuLabDialog.prompt(`重命名分类「${oldName}」为：`, oldName);
  if (raw === null) return;
  const newName = raw.replace(/\\/g, "/").trim().replace(/^\/+|\/+$/g, "");
  if (!newName || newName === "__ROOT__" || newName === oldName) return;
  try {
    const res = await api(`/api/projects/${encodeURIComponent(pid)}/folders`, {
      method: "PUT",
      body: JSON.stringify({ old_name: oldName, new_name: newName }),
    });
    if (res && res.project) syncProjectInState(res.project);
    for (const d of (state.documents || [])) {
      if (getDocFolderName(d) === oldName) d.custom_folder = newName;
    }
    if (state.currentDoc && getDocFolderName(state.currentDoc) === oldName) {
      state.currentDoc.custom_folder = newName;
    }
    if (docPickerState.expandedFolders.has(oldName)) {
      docPickerState.expandedFolders.delete(oldName);
      docPickerState.expandedFolders.add(newName);
    }
    renderDocSelect();
    toast(`已将分类「${oldName}」重命名为「${newName}」`, "success");
  } catch (e) {
    toast(`重命名失败：${e.message}`, "error");
  }
}

async function dissolveDocFolderInteractive(folderName) {
  const pid = state.currentProjectId;
  if (!pid || !folderName) return;
  const ok = await window.DocuLabDialog.confirm(`确定解散分类「${folderName}」吗？\n其中的文献不会被删除，将全部移回「书籍与单篇文献」。`);
  if (!ok) return;
  try {
    const res = await api(`/api/projects/${encodeURIComponent(pid)}/folders/dissolve`, {
      method: "POST",
      body: JSON.stringify({ name: folderName }),
    });
    if (res && res.project) syncProjectInState(res.project);
    for (const d of (state.documents || [])) {
      if (getDocFolderName(d) === folderName) {
        d.custom_folder = getDocFilenameFolder(d) ? "__ROOT__" : "";
      }
    }
    if (state.currentDoc && getDocFolderName(state.currentDoc) === folderName) {
      state.currentDoc.custom_folder = getDocFilenameFolder(state.currentDoc) ? "__ROOT__" : "";
    }
    docPickerState.expandedFolders.delete(folderName);
    renderDocSelect();
    toast(`已解散分类「${folderName}」，相关文献已移回「书籍与单篇文献」`, "success");
  } catch (e) {
    toast(`解散分类失败：${e.message}`, "error");
  }
}

async function moveDocToFolder(docId, targetFolder) {
  const docObj = (state.documents || []).find((d) => d.id === docId);
  if (!docObj) return;
  const curFolder = getDocFolderName(docObj);
  const cleanTarget = targetFolder === "__ROOT__" ? "" : String(targetFolder || "").trim();
  if (curFolder === cleanTarget) return;
  const nextCustomFolder = cleanTarget
    ? cleanTarget
    : (getDocFilenameFolder(docObj) ? "__ROOT__" : "");
  try {
    const res = await api(`/api/documents/${encodeURIComponent(docId)}`, {
      method: "PUT",
      body: JSON.stringify({ custom_folder: nextCustomFolder }),
    });
    const updated = (res && res.document) || null;
    docObj.custom_folder = updated ? (updated.custom_folder || "") : nextCustomFolder;
    if (state.currentDoc && state.currentDoc.id === docId) {
      state.currentDoc.custom_folder = docObj.custom_folder;
    }
    if (cleanTarget) docPickerState.expandedFolders.add(cleanTarget);
    renderDocSelect();
    toast(
      cleanTarget
        ? `已将「${docObj.title}」归入分类「${cleanTarget}」`
        : `已将「${docObj.title}」移回「书籍与单篇文献」`,
      "success"
    );
  } catch (e) {
    toast(`移动文献失败：${e.message}`, "error");
  }
}

function isDocProcessed(doc) {
  return Boolean(doc && (doc.is_processed || (typeof doc.segment_count === "number" && doc.segment_count > 0) || (Array.isArray(doc.segments) && doc.segments.length > 0)));
}

function getDocDisplayIconSvg(doc) {
  if (!doc) return `<svg class="ui-ic ui-ic-xs"><use href="#ic-file"/></svg>`;
  const cat = (doc.bib && doc.bib.category) ? String(doc.bib.category).toLowerCase() : "";
  if (cat === "book") return `<svg class="ui-ic ui-ic-xs"><use href="#ic-book"/></svg>`;
  if (cat === "visual") return `<svg class="ui-ic ui-ic-xs"><use href="#ic-image"/></svg>`;
  const fn = String(doc.filename || "").toLowerCase();
  const mime = String(doc.mime_type || "").toLowerCase();
  if (mime.includes("pdf") || fn.endsWith(".pdf") || fn.endsWith(".epub") || fn.endsWith(".mobi")) return `<svg class="ui-ic ui-ic-xs"><use href="#ic-book"/></svg>`;
  if (mime.startsWith("image/") || /\.(png|jpe?g|webp|gif|bmp|tiff?)$/.test(fn)) return `<svg class="ui-ic ui-ic-xs"><use href="#ic-image"/></svg>`;
  return `<svg class="ui-ic ui-ic-xs"><use href="#ic-file"/></svg>`;
}

function closeDocPicker() {
  docPickerState.open = false;
  if ($("#docPickerPanel")) $("#docPickerPanel").classList.add("hidden");
  if ($("#docPickerBtn")) $("#docPickerBtn").classList.remove("open");
}

function openDocPicker() {
  closeModelPickers();
  docPickerState.open = true;
  if ($("#docPickerPanel")) $("#docPickerPanel").classList.remove("hidden");
  if ($("#docPickerBtn")) $("#docPickerBtn").classList.add("open");
  renderDocSelect();
  const searchEl = $("#docPickerSearch");
  if (searchEl) {
    searchEl.value = docPickerState.search || "";
    setTimeout(() => searchEl.focus(), 20);
  }
  const activeEl = $("#docPickerList .doc-picker-item.active");
  if (activeEl) activeEl.scrollIntoView({ block: "nearest" });
}

function renderDocSelect() {
  const labelEl = $("#docPickerLabel");
  const btnEl = $("#docPickerBtn");
  const listEl = $("#docPickerList");
  if (!labelEl || !listEl) return;

  const proj = getCurrentProjectObj();
  const savedFolders = (proj && Array.isArray(proj.custom_folders)) ? proj.custom_folders.filter((x) => String(x || "").trim()) : [];

  if (!state.documents.length && !savedFolders.length) {
    labelEl.textContent = "（当前项目暂无文献）";
    if (btnEl) btnEl.title = "当前项目暂无文献";
    listEl.innerHTML = `<div class="hint-text" style="padding:14px;text-align:center;">当前项目暂无文献，点击「导入文件」或「导入文件夹」开始</div>`;
    return;
  }

  const cur = state.documents.find((d) => d.id === state.currentDocId) || state.documents[0];
  if (cur) {
    const curFolder = getDocFolderName(cur);
    const doneMark = isDocProcessed(cur) ? " ✓" : "";
    labelEl.textContent = curFolder ? `${curFolder} / ${cur.title}${doneMark}` : `${cur.title}${doneMark}`;
    if (btnEl) btnEl.title = `${curFolder ? `${curFolder} / ` : ""}${cur.title}（点击切换文献，支持拖拽归类，右键可归类、转移或删除）`;
  } else {
    labelEl.textContent = "（当前项目暂无文献）";
  }

  const kw = (docPickerState.search || "").trim().toLowerCase();
  const standalone = [];
  const folderMap = new Map();

  // Pre-seed persistent custom folders so empty folders always stay visible across refreshes
  for (const sf of savedFolders) {
    const cleanSf = String(sf || "").trim();
    if (!cleanSf) continue;
    if (!kw || cleanSf.toLowerCase().includes(kw)) {
      if (!folderMap.has(cleanSf)) folderMap.set(cleanSf, []);
    }
  }

  for (const d of state.documents) {
    const folder = getDocFolderName(d);
    if (kw) {
      const hay = `${d.title || ""} ${d.filename || ""} ${folder}`.toLowerCase();
      if (!hay.includes(kw)) continue;
    }
    if (folder) {
      if (!folderMap.has(folder)) folderMap.set(folder, []);
      folderMap.get(folder).push(d);
    } else {
      standalone.push(d);
    }
  }

  if (!standalone.length && !folderMap.size) {
    listEl.innerHTML = `<div class="hint-text" style="padding:14px;text-align:center;">未找到包含「${escapeHtml(docPickerState.search)}」的文献或分类</div>`;
    return;
  }

  const renderItem = (d) => {
    const done = isDocProcessed(d);
    const activeCls = d.id === state.currentDocId ? " active" : "";
    return `<button type="button" class="doc-picker-item${activeCls}" draggable="true" data-docid="${escapeHtml(d.id)}" title="${escapeHtml(d.title)}（可拖拽至分类，右键可归类、转移或删除）"><span class="doc-picker-item-title">${getDocDisplayIconSvg(d)} ${escapeHtml(d.title)}</span>${done ? `<span class="doc-picker-done">已处理</span>` : ""}</button>`;
  };

  const htmlParts = [];
  if (standalone.length || folderMap.size) {
    htmlParts.push(`<div class="doc-picker-root-zone doc-picker-drop-target" data-drop-folder="__ROOT__">`);
    if (folderMap.size) {
      htmlParts.push(`<div class="doc-picker-sec-title" title="可将分类中的文献拖拽回此处">书籍与单篇文献（${standalone.length}）</div>`);
    }
    if (standalone.length) {
      standalone.forEach((d) => htmlParts.push(renderItem(d)));
    } else if (folderMap.size) {
      htmlParts.push(`<div class="doc-picker-folder-empty">可将分类中的文献拖拽回此处</div>`);
    }
    htmlParts.push(`</div>`);
  }
  if (folderMap.size) {
    htmlParts.push(`<div class="doc-picker-sec-title">文件夹与自定义分类（${folderMap.size} 组）</div>`);
    for (const [folderName, docs] of folderMap.entries()) {
      const doneCnt = docs.filter(isDocProcessed).length;
      const isExpanded = Boolean(kw) || docPickerState.expandedFolders.has(folderName);
      htmlParts.push(`
        <div class="doc-picker-folder-group doc-picker-drop-target" data-drop-folder="${escapeHtml(folderName)}">
          <div class="doc-picker-folder-head-wrap">
            <button type="button" class="doc-picker-folder-head" data-folder="${escapeHtml(folderName)}" title="点击展开或收起「${escapeHtml(folderName)}」，支持直接拖入文献">
              <span class="doc-picker-folder-arrow">${isExpanded ? "▾" : "▸"}</span>
              <span class="doc-picker-folder-name"><svg class="ui-ic ui-ic-xs"><use href="#ic-folder"/></svg>${escapeHtml(folderName)}</span>
              <span class="doc-picker-folder-meta">${docs.length} 项${doneCnt ? ` · 已处理 ${doneCnt}` : ""}</span>
            </button>
            <div class="doc-picker-folder-actions">
              <button type="button" class="doc-picker-folder-act-btn btn-folder-rename" data-folder="${escapeHtml(folderName)}" title="重命名分类">✎</button>
              <button type="button" class="doc-picker-folder-act-btn danger btn-folder-dissolve" data-folder="${escapeHtml(folderName)}" title="解散分类（文献移回书籍与单篇文献，不删除文献）">✕</button>
            </div>
          </div>
          <div class="doc-picker-folder-children${isExpanded ? "" : " hidden"}">
            ${docs.length ? docs.map(renderItem).join("") : `<div class="doc-picker-folder-empty">空分类，可将文献拖拽至此</div>`}
          </div>
        </div>`);
    }
  }
  listEl.innerHTML = htmlParts.join("");
}

async function selectDocument(docId, opts = {}) {
  state.currentDocId = docId;
  const data = await api(`/api/documents/${encodeURIComponent(docId)}`);
  state.currentDoc = data.document;
  const folder = getDocFolderName(state.currentDoc);
  if (folder) docPickerState.expandedFolders.add(folder);
  const segs = (state.currentDoc && state.currentDoc.segments) || [];
  if (typeof opts.targetSegIndex === "number" && segs.length) {
    state.activeSegIndex = Math.max(0, Math.min(opts.targetSegIndex, segs.length - 1));
  } else {
    state.activeSegIndex = segs.length ? segs.length - 1 : 0;
  }
  renderDocSelect();
  renderCurrentDocument(opts);
  saveLastSession();
  if (typeof scheduleSilentNextPagePrefetch === "function") scheduleSilentNextPagePrefetch();
}

function renderCurrentDocument(opts = {}) {
  const doc = state.currentDoc;
  if (!doc) {
    resetViewerTransform();
    showEmptyViewer();
    $("#docTitleInput").value = "";
    $("#docEraInput").value = "";
    $("#docCitationInput").value = "";
    $("#docNotesInput").value = "";
    if ($("#activeSegNoteInput")) $("#activeSegNoteInput").value = "";
    if ($("#pageNoteBadge")) $("#pageNoteBadge").textContent = "";
    if ($("#userNoteBadge")) $("#userNoteBadge").textContent = "";
    if ($("#pageNavBar")) $("#pageNavBar").classList.add("hidden");
    $("#summaryStrip").classList.add("hidden");
    $("#segmentsContainer").innerHTML = `<div class="empty-drop" style="margin:auto;"><div class="drop-icon">✨</div><div class="drop-title">暂无文献</div><div class="drop-sub">点击左上角「导入文献 / 扫描件」开始识别与翻译</div></div>`;
    $("#qaMessages").innerHTML = "";
    return;
  }

  $("#docTitleInput").value = doc.title || "";
  $("#docEraInput").value = doc.era || "";
  $("#docCitationInput").value = doc.source_citation || "";
  $("#docTypeSelect").value = doc.doc_type || "handwritten";
  const cleanSrcLang = /^(mineru|paddleocr)/i.test(String(doc.source_lang || "").trim()) ? "自动识别" : (doc.source_lang || "自动识别");
  setSelectOrAdd("#sourceLangSelect", cleanSrcLang);
  setSelectOrAdd("#targetLangSelect", doc.target_lang || "简体中文");

  const keepViewer = !!(opts.preserveViewer && state.viewer.loadedDocId === doc.id);
  if (!keepViewer) {
    resetViewerTransform();
    if (doc.has_file) {
      const fileUrl = `/api/documents/${encodeURIComponent(doc.id)}/file?t=${doc.updated_at || Date.now()}`;
      const isPdf = (doc.mime_type || "").includes("pdf") || (doc.filename || "").toLowerCase().endsWith(".pdf");
      const isImg = (doc.mime_type || "").startsWith("image/") || /\.(png|jpe?g|webp|gif|bmp|tiff?)$/i.test(doc.filename || "");
      if (isPdf) {
        const initPdfPage = opts.targetPdfPage || 1;
        state.viewer.isPdf = true;
        state.viewer.pdfPage = initPdfPage;
        state.viewer.loadedDocId = doc.id;
        const _docSegs = (doc && doc.segments) || [];
        const _matchIdx = _docSegs.findIndex((s) => getSegPdfPage(s) === initPdfPage);
        state.activeSegIndex = _matchIdx >= 0 ? _matchIdx : -1;
        loadPdfInViewer(fileUrl, initPdfPage);
      } else if (isImg) {
        clearPdfScrollStack();
        state.viewer.isPdf = false;
        state.viewer.pdfDoc = null;
        state.viewer.loadedDocId = doc.id;
        $("#pdfCanvas").classList.add("hidden");
        $("#emptyViewer").classList.add("hidden");
        const img = $("#docImage");
        img.src = fileUrl;
        img.classList.remove("hidden");
        updateViewerPageControls();
      } else showEmptyViewer();
    } else {
      showEmptyViewer();
    }
  } else {
    updateViewerPageControls();
  }

  renderSummaryAndEntities();
  renderSegments();
  renderQaHistory();
}

function sortDocsByNaturalName(list) {
  return [...(list || [])].sort((a, b) => {
    const na = (a && (a.filename || a.title || "")) || "";
    const nb = (b && (b.filename || b.title || "")) || "";
    return na.localeCompare(nb, undefined, { numeric: true, sensitivity: "base" });
  });
}

function getCurrentFolderSiblings(doc = state.currentDoc) {
  const folder = getDocFolderName(doc);
  if (!folder) return { folder: "", docs: [], index: -1 };
  const docs = sortDocsByNaturalName(state.documents.filter((d) => getDocFolderName(d) === folder));
  const index = doc ? docs.findIndex((d) => d.id === doc.id) : -1;
  return { folder, docs, index };
}

function syncRightPaneToPdfPage(pageNum) {
  if (!state.currentDoc || !state.viewer.isPdf) return;
  if (typeof scheduleSilentNextPagePrefetch === "function") {
    scheduleSilentNextPagePrefetch(2200);
  }
  const segs = state.currentDoc.segments || [];
  const matchIdx = segs.findIndex((s) => getSegPdfPage(s) === pageNum);
  if (matchIdx >= 0) {
    if (state.activeSegIndex !== matchIdx) {
      syncActiveSegmentToState();
      state.activeSegIndex = matchIdx;
    }
    renderSegments();
  } else {
    if (state.activeSegIndex >= 0) syncActiveSegmentToState();
    state.activeSegIndex = -1;
    renderSegments();
  }
  if (typeof scheduleSilentNextPagePrefetch === "function") scheduleSilentNextPagePrefetch();
}

async function jumpToPdfPageAndSync(nextPage) {
  const clamped = Math.max(1, Math.min(Number(nextPage) || 1, state.viewer.pdfTotal || 1));
  await renderPdfPage(clamped);
  syncRightPaneToPdfPage(clamped);
}

async function jumpToFolderImage(oneBasedIdx) {
  const sib = getCurrentFolderSiblings(state.currentDoc);
  if (sib.docs.length <= 1) return;
  const targetIdx = Math.max(0, Math.min(Number(oneBasedIdx) - 1, sib.docs.length - 1));
  if (targetIdx === sib.index) return;
  await selectDocument(sib.docs[targetIdx].id);
}

function updateViewerPageControls() {
  const scrollBtn = $("#btnPdfScrollMode");
  if (scrollBtn) {
    const showScroll = Boolean(state.viewer.isPdf && (state.viewer.pdfTotal || 1) > 1);
    scrollBtn.classList.toggle("hidden", !showScroll);
    scrollBtn.classList.toggle("active", Boolean(state.viewer.pdfScrollMode));
    scrollBtn.title = state.viewer.pdfScrollMode ? "当前：连续滚动（点击切换为单页浏览）" : "当前：单页浏览（点击切换为连续滚动）";
  }
  renderPageNavBar();
}

function clearPdfScrollStack() {
  if (state.viewer.pdfScrollObserver) {
    try { state.viewer.pdfScrollObserver.disconnect(); } catch (_) {}
    state.viewer.pdfScrollObserver = null;
  }
  for (const entry of state.viewer.pdfScrollPages.values()) {
    if (entry.renderTask) { try { entry.renderTask.cancel(); } catch (_) {} }
  }
  state.viewer.pdfScrollPages.clear();
  const stack = $("#pdfScrollStack");
  if (stack) {
    stack.innerHTML = "";
    stack.classList.add("hidden");
  }
  if ($("#dropZone")) $("#dropZone").classList.remove("is-pdf-scroll");
}

function isPdfContinuousActive() {
  return Boolean(state.viewer.isPdf && state.viewer.pdfScrollMode && state.viewer.pdfTotal > 1 && $("#pdfScrollStack") && !$("#pdfScrollStack").classList.contains("hidden"));
}

async function ensurePdfScrollPageRendered(pageNum) {
  const entry = state.viewer.pdfScrollPages.get(pageNum);
  if (!entry || !state.viewer.pdfDoc) return null;
  if (entry.rendered && entry.canvas.width > 0) return entry.canvas;
  if (entry.rendering) {
    for (let i = 0; i < 60 && entry.rendering; i++) await new Promise((r) => setTimeout(r, 80));
    return entry.canvas;
  }
  entry.rendering = true;
  try {
    const page = await state.viewer.pdfDoc.getPage(pageNum);
    const vp = page.getViewport({ scale: 1.9 });
    entry.canvas.width = vp.width;
    entry.canvas.height = vp.height;
    entry.wrap.style.aspectRatio = `${vp.width} / ${vp.height}`;
    if (entry.placeholder) entry.placeholder.classList.add("hidden");
    entry.canvas.classList.remove("hidden");
    const task = page.render({ canvasContext: entry.canvas.getContext("2d"), viewport: vp });
    entry.renderTask = task;
    await task.promise;
    entry.rendered = true;
    entry.lastUsed = Date.now();
    const renderedList = Array.from(state.viewer.pdfScrollPages.entries()).filter(([, v]) => v.rendered);
    if (renderedList.length > 24) {
      const curP = state.viewer.pdfPage || 1;
      renderedList.sort((a, b) => Math.abs(b[0] - curP) - Math.abs(a[0] - curP));
      for (let k = 0; k < renderedList.length - 20; k++) {
        const [, victim] = renderedList[k];
        if (!victim.rendering) {
          victim.rendered = false;
          victim.canvas.width = 0;
          victim.canvas.height = 0;
          victim.canvas.classList.add("hidden");
          if (victim.placeholder) victim.placeholder.classList.remove("hidden");
        }
      }
    }
    return entry.canvas;
  } catch (e) {
    if (!(e && e.name === "RenderingCancelledException")) {
      // keep placeholder silently
    }
    return entry.canvas;
  } finally {
    entry.rendering = false;
    entry.renderTask = null;
  }
}

async function ensureActivePdfCanvas() {
  if (!state.viewer.isPdf) return null;
  if (isPdfContinuousActive()) {
    return ensurePdfScrollPageRendered(state.viewer.pdfPage || 1);
  }
  return $("#pdfCanvas");
}

function highlightCurrentScrollPage(pageNum) {
  for (const [p, entry] of state.viewer.pdfScrollPages.entries()) {
    entry.wrap.classList.toggle("is-current-page", p === pageNum);
  }
}

function scrollToPdfPage(pageNum, behavior = "smooth", opts = {}) {
  const entry = state.viewer.pdfScrollPages.get(pageNum);
  const dz = $("#dropZone");
  if (!entry || !dz) return;
  const guardMs = Number(opts.guardMs) || 700;
  state.viewer.pdfProgrammaticScrollUntil = Math.max(state.viewer.pdfProgrammaticScrollUntil || 0, Date.now() + guardMs);
  const topOffset = Math.max(0, entry.wrap.offsetTop - 10);
  dz.scrollTo({ top: topOffset, behavior });
  state.viewer.pdfPage = pageNum;
  highlightCurrentScrollPage(pageNum);
  updateViewerPageControls();
  if (!opts.silent) saveLastSession();
  ensurePdfScrollPageRendered(pageNum);
  if (pageNum > 1) ensurePdfScrollPageRendered(pageNum - 1);
  if (pageNum < state.viewer.pdfTotal) ensurePdfScrollPageRendered(pageNum + 1);
  if (!opts.silent && typeof scheduleSilentNextPagePrefetch === "function") {
    scheduleSilentNextPagePrefetch(2000);
  }
}

async function buildPdfScrollStack(pdfDoc, initialPage = 1) {
  clearPdfScrollStack();
  const stack = $("#pdfScrollStack");
  const dz = $("#dropZone");
  if (!stack || !dz) return;
  const firstPage = await pdfDoc.getPage(1);
  const vp1 = firstPage.getViewport({ scale: 1.9 });
  const defaultAspect = `${vp1.width} / ${vp1.height}`;

  const frag = document.createDocumentFragment();
  for (let p = 1; p <= pdfDoc.numPages; p++) {
    const wrap = document.createElement("div");
    wrap.className = "pdf-scroll-page";
    wrap.dataset.page = String(p);
    wrap.style.aspectRatio = defaultAspect;

    const badge = document.createElement("span");
    badge.className = "pdf-scroll-badge";
    badge.textContent = `第 ${p} 页`;

    const ph = document.createElement("div");
    ph.className = "pdf-scroll-placeholder";
    ph.textContent = `第 ${p} 页加载中...`;

    const canvas = document.createElement("canvas");
    canvas.className = "pdf-scroll-canvas hidden";

    wrap.appendChild(badge);
    wrap.appendChild(ph);
    wrap.appendChild(canvas);
    frag.appendChild(wrap);
    state.viewer.pdfScrollPages.set(p, { wrap, canvas, placeholder: ph, rendered: false, rendering: false, renderTask: null });
  }
  stack.appendChild(frag);
  stack.classList.remove("hidden");
  dz.classList.add("is-pdf-scroll");
  $("#pdfCanvas").classList.add("hidden");

  const observer = new IntersectionObserver((entries) => {
    for (const ent of entries) {
      if (ent.isIntersecting) {
        const pNum = Number(ent.target.dataset.page || 0);
        if (pNum >= 1) ensurePdfScrollPageRendered(pNum);
      }
    }
  }, { root: dz, rootMargin: "900px 0px" });
  state.viewer.pdfScrollObserver = observer;
  for (const entry of state.viewer.pdfScrollPages.values()) observer.observe(entry.wrap);

  applyViewerTransform();
  state.viewer.userManualScrolled = false;
  const myLoadToken = state.viewer.loadToken;
  const guardMs = initialPage > 1 ? 1500 : 800;
  scrollToPdfPage(initialPage, "auto", { silent: true, guardMs });
  if (initialPage > 1) {
    const realign = () => {
      if (state.viewer.loadToken !== myLoadToken || state.viewer.userManualScrolled) return;
      if (!isPdfContinuousActive()) return;
      const entry = state.viewer.pdfScrollPages.get(initialPage);
      if (!entry) return;
      const targetTop = Math.max(0, entry.wrap.offsetTop - 10);
      if (Math.abs(dz.scrollTop - targetTop) > 12) {
        state.viewer.pdfProgrammaticScrollUntil = Math.max(state.viewer.pdfProgrammaticScrollUntil || 0, Date.now() + 800);
        dz.scrollTo({ top: targetTop, behavior: "auto" });
      }
      state.viewer.pdfPage = initialPage;
      highlightCurrentScrollPage(initialPage);
      updateViewerPageControls();
    };
    requestAnimationFrame(() => requestAnimationFrame(realign));
    setTimeout(realign, 220);
  }
}

function showEmptyViewer() {
  clearPdfScrollStack();
  state.viewer.isPdf = false;
  state.viewer.pdfDoc = null;
  state.viewer.loadedDocId = null;
  if ($("#btnPdfScrollMode")) $("#btnPdfScrollMode").classList.add("hidden");
  $("#pdfCanvas").classList.add("hidden");
  $("#docImage").classList.add("hidden");
  $("#emptyViewer").classList.remove("hidden");
}

function setSelectOrAdd(sel, val) {
  const el = $(sel);
  if (!el || !val) return;
  if (!Array.from(el.options).some((o) => o.value === val)) {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = val;
    el.appendChild(opt);
  }
  el.value = val;
}

async function waitForPdfJs(maxWaitMs = 5000) {
  if (window.pdfjsLib) return true;
  const start = Date.now();
  while (Date.now() - start < maxWaitMs) {
    await new Promise((r) => setTimeout(r, 150));
    if (window.pdfjsLib) return true;
  }
  return Boolean(window.pdfjsLib);
}

async function openPdfDocumentSafe(url) {
  if (window.pdfjsLib && window.pdfjsLib.GlobalWorkerOptions) {
    window.pdfjsLib.GlobalWorkerOptions.workerSrc = "/vendor/pdf.worker.min.js";
  }
  const rangeOpts = { url, rangeChunkSize: 1048576, disableAutoFetch: true, disableStream: false };
  try {
    return await window.pdfjsLib.getDocument(rangeOpts).promise;
  } catch (_) {
    try {
      return await window.pdfjsLib.getDocument({ ...rangeOpts, disableWorker: true }).promise;
    } catch (__) {
      return await window.pdfjsLib.getDocument({ url, disableWorker: true }).promise;
    }
  }
}

async function mountCurrentPdfInViewer(initialPage = 1) {
  const pdfDoc = state.viewer.pdfDoc;
  if (!pdfDoc) return;
  const targetPage = Math.max(1, Math.min(Number(initialPage) || 1, pdfDoc.numPages));
  state.viewer.pdfPage = targetPage;
  $("#emptyViewer").classList.add("hidden");
  $("#docImage").classList.add("hidden");
  if (state.viewer.pdfScrollMode && pdfDoc.numPages > 1) {
    await buildPdfScrollStack(pdfDoc, targetPage);
  } else {
    clearPdfScrollStack();
    $("#pdfCanvas").classList.remove("hidden");
    await renderPdfPage(targetPage);
  }
  updateViewerPageControls();
  syncRightPaneToPdfPage(targetPage);
}

async function loadPdfInViewer(url, initialPage = 1) {
  const myToken = ++state.viewer.loadToken;
  const ready = await waitForPdfJs(5000);
  if (myToken !== state.viewer.loadToken) return;
  if (!ready || !window.pdfjsLib) {
    toast("本地 PDF 引擎未就绪，请刷新页面重试", "error");
    showEmptyViewer();
    return;
  }
  try {
    const pdfDoc = await openPdfDocumentSafe(url);
    if (myToken !== state.viewer.loadToken) return;
    state.viewer.isPdf = true;
    state.viewer.pdfDoc = pdfDoc;
    state.viewer.pdfTotal = pdfDoc.numPages;
    await mountCurrentPdfInViewer(initialPage);
    if (state.currentDoc) {
      const curId = state.currentDoc.id;
      setTimeout(() => sniffPdfBibInBackground(curId, pdfDoc), 150);
    }
  } catch (e) {
    if (myToken !== state.viewer.loadToken) return;
    if (e && e.name === "RenderingCancelledException") return;
    toast(`PDF 渲染失败：${e.message || e}`, "error");
    showEmptyViewer();
  }
}

async function renderPdfPage(pageNum) {
  if (!state.viewer.pdfDoc) return;
  if (isPdfContinuousActive()) {
    scrollToPdfPage(pageNum, "smooth");
    return;
  }
  if (state.viewer.renderTask) {
    try { state.viewer.renderTask.cancel(); } catch (_) {}
    state.viewer.renderTask = null;
  }
  const page = await state.viewer.pdfDoc.getPage(pageNum);
  const vp = page.getViewport({ scale: 1.9 });
  const canvas = $("#pdfCanvas");
  canvas.width = vp.width;
  canvas.height = vp.height;
  const task = page.render({ canvasContext: canvas.getContext("2d"), viewport: vp });
  state.viewer.renderTask = task;
  try {
    await task.promise;
  } catch (e) {
    if (e && e.name === "RenderingCancelledException") return;
    throw e;
  } finally {
    if (state.viewer.renderTask === task) state.viewer.renderTask = null;
  }
  state.viewer.pdfPage = pageNum;
  updateViewerPageControls();
  saveLastSession();
}

function applyViewerTransform() {
  if (isPdfContinuousActive()) {
    const stack = $("#pdfScrollStack");
    if (stack) {
      stack.style.setProperty("--pdf-zoom-pct", `${Math.round(state.viewer.zoom * 100)}%`);
      stack.classList.toggle("high-contrast", state.viewer.highContrast);
      stack.querySelectorAll(".pdf-scroll-canvas").forEach((c) => {
        c.style.transform = state.viewer.rotate ? `rotate(${state.viewer.rotate}deg)` : "";
      });
    }
  } else {
    const target = state.viewer.isPdf ? $("#pdfCanvas") : $("#docImage");
    if (target) {
      target.style.transform = `scale(${state.viewer.zoom}) rotate(${state.viewer.rotate}deg)`;
      target.classList.toggle("high-contrast", state.viewer.highContrast);
    }
  }
  $("#zoomLabel").textContent = `${Math.round(state.viewer.zoom * 100)}%`;
  $("#btnContrast").classList.toggle("active", state.viewer.highContrast);
}

function resetViewerTransform() {
  state.viewer.zoom = 1;
  state.viewer.rotate = 0;
  state.viewer.highContrast = false;
  applyViewerTransform();
}

const entityNavState = { rawVal: "", matches: [], idx: -1 };

function extractEntitySearchTerms(raw) {
  const s = String(raw || "").trim();
  if (!s) return [];
  const primary = [];
  const fallback = [];
  const parenMatch = s.match(/^([^()（）]+?)(?:\s*[（(](.+)[）)])?$/);
  const mainName = ((parenMatch && parenMatch[1]) || s).trim();
  const inner = ((parenMatch && parenMatch[2]) || "").trim();
  if (mainName) primary.push(mainName);
  if (mainName.includes("/")) {
    mainName.split("/").map((x) => x.trim()).filter((x) => x.length >= 2).forEach((x) => primary.push(x));
  }
  if (inner) {
    const aliasM = inner.match(/(?:亦作|亦见|多作|简称|即)\s*([^;；)）]+)/);
    if (aliasM && aliasM[1]) {
      aliasM[1].split(/[、,，/]/).map((x) => x.replace(/\[\?\]/g, "").trim()).filter((x) => x.length >= 2).forEach((x) => primary.push(x));
    }
    // Plain bilingual translation inside parens without explanatory keywords
    if (!/[;；:：]|亦作|亦见|多作|文本|总统|部长|参议员|众议员|大使|将军|海军|陆军|空军/.test(inner) && inner.length >= 2 && inner.length <= 36) {
      primary.push(inner);
    }
  }
  // Fallback: distinctive surname or first part before comma (e.g., "Robert S. McNamara" -> "McNamara", "Norfolk, Virginia" -> "Norfolk")
  if (mainName.includes(",")) {
    const head = mainName.split(",")[0].trim();
    if (head.length >= 3) fallback.push(head);
  }
  const words = mainName.replace(/,/g, " ").split(/\s+/).filter((w) => w.length >= 4 && !/^(Jr\.?|Sr\.?|III|Dept\.?|Corp\.?|Inc\.?|The|United|States|Secretary|President|Admiral|General|Captain|Major|Colonel)$/i.test(w));
  if (words.length >= 2) {
    const last = words[words.length - 1].replace(/[.,]+$/, "");
    if (last.length >= 4) fallback.push(last);
  }
  const dedup = (arr) => Array.from(new Set(arr.filter(Boolean)));
  return { primary: dedup(primary), fallback: dedup(fallback) };
}

function findEntityOccurrences(rawEntity) {
  const segs = (state.currentDoc && state.currentDoc.segments) || [];
  if (!segs.length) return [];
  const { primary, fallback } = extractEntitySearchTerms(rawEntity);
  const scanWithTerms = (terms) => {
    const hits = [];
    if (!terms.length) return hits;
    const lowTerms = terms.map((t) => t.toLowerCase()).sort((a, b) => b.length - a.length);
    segs.forEach((seg, segIdx) => {
      const fields = [
        { key: "original", label: "原文", text: seg.original || "" },
        { key: "translation", label: "译文", text: seg.translation || "" },
        { key: "note", label: "校注", text: seg.note || "" },
        { key: "user_note", label: "笔记", text: seg.user_note || "" },
      ];
      fields.forEach((f) => {
        if (!f.text) return;
        const lowText = f.text.toLowerCase();
        for (const t of lowTerms) {
          let pos = 0;
          let foundInField = false;
          while ((pos = lowText.indexOf(t, pos)) !== -1) {
            hits.push({
              segIdx,
              pdfPage: getSegPdfPage(seg),
              pageLabel: getSegLabel(seg, segIdx),
              field: f.key,
              fieldLabel: f.label,
              start: pos,
              end: pos + t.length,
              term: f.text.slice(pos, pos + t.length),
            });
            foundInField = true;
            pos += Math.max(1, t.length);
          }
          if (foundInField) break;
        }
      });
    });
    return hits;
  };
  const exactHits = scanWithTerms(primary);
  return exactHits.length ? exactHits : scanWithTerms(fallback);
}

function scrollTextareaToMatch(ta, start, end) {
  if (!ta) return;
  if (ta.classList.contains("hidden")) {
    const col = ta.closest(".seg-col");
    if (col && typeof setColumnEditMode === "function") setColumnEditMode(col, true);
    else ta.classList.remove("hidden");
  }
  ta.focus({ preventScroll: true });
  try { ta.setSelectionRange(start, end); } catch (_) {}
  const before = (ta.value || "").slice(0, start);
  const totalLen = Math.max(1, (ta.value || "").length);
  const ratio = before.length / totalLen;
  ta.scrollTop = Math.max(0, Math.round(ta.scrollHeight * ratio - ta.clientHeight * 0.35));
}

async function jumpToEntityMatch(matchIdx) {
  const matches = entityNavState.matches || [];
  if (!matches.length) return;
  const idx = ((matchIdx % matches.length) + matches.length) % matches.length;
  entityNavState.idx = idx;
  const m = matches[idx];
  const jumpBar = $("#entityJumpBar");
  const jumpInfo = $("#entityJumpInfo");
  if (jumpBar) jumpBar.classList.remove("hidden");
  if (jumpInfo) {
    const shortName = entityNavState.rawVal.split(/[（(]/)[0].trim() || entityNavState.rawVal;
    jumpInfo.textContent = `📍「${shortName}」：第 ${idx + 1} / ${matches.length} 处（${m.pageLabel} · ${m.fieldLabel}）`;
  }
  // Auto-collapse big entity list after jumping so reading pane has maximum space
  if (($("#entityChips") && $("#entityChips").children.length > 8)) {
    $("#entityChips").classList.add("hidden");
    const btn = $("#btnToggleEntities");
    if (btn) btn.textContent = `🏷️ 展开实体 (${btn.dataset.count || ""}) ▾`;
  }
  await switchToSegment(m.segIdx, { syncPdf: true });
  requestAnimationFrame(() => {
    let ta = null;
    if (m.field === "original") ta = $("#segmentsContainer .seg-orig-input");
    else if (m.field === "translation") ta = $("#segmentsContainer .seg-trans-input");
    else if (m.field === "note") ta = $("#activeSegNoteInput");
    else if (m.field === "user_note") ta = $("#docNotesInput");
    scrollTextareaToMatch(ta, m.start, m.end);
  });
}

function clearEntityJumpBar() {
  entityNavState.rawVal = "";
  entityNavState.matches = [];
  entityNavState.idx = -1;
  if ($("#entityJumpBar")) $("#entityJumpBar").classList.add("hidden");
  $$("#entityChips .entity-chip.active-entity").forEach((el) => el.classList.remove("active-entity"));
}

function renderSummaryAndEntities(forceExpand = false) {
  const doc = state.currentDoc;
  if (!doc) return;
  clearEntityJumpBar();
  $("#docSummaryDisplay").textContent = doc.summary ? `提要：${doc.summary}` : "";
  const ent = doc.entities || {};
  const chips = [];
  (ent.people || []).forEach((x) => chips.push(`<span class="entity-chip chip-people" data-val="${escapeHtml(x)}" title="点击定位该实体在档案中的位置（多次点击依次查看）">👤 ${escapeHtml(x)}</span>`));
  (ent.places || []).forEach((x) => chips.push(`<span class="entity-chip chip-places" data-val="${escapeHtml(x)}" title="点击定位该实体在档案中的位置（多次点击依次查看）">📍 ${escapeHtml(x)}</span>`));
  (ent.dates || []).forEach((x) => chips.push(`<span class="entity-chip chip-dates" data-val="${escapeHtml(x)}" title="点击定位该实体在档案中的位置（多次点击依次查看）">📅 ${escapeHtml(x)}</span>`));
  (ent.organizations || []).forEach((x) => chips.push(`<span class="entity-chip chip-orgs" data-val="${escapeHtml(x)}" title="点击定位该实体在档案中的位置（多次点击依次查看）">🏛️ ${escapeHtml(x)}</span>`));
  (ent.terms || []).forEach((x) => chips.push(`<span class="entity-chip chip-terms" data-val="${escapeHtml(x)}" title="点击定位该实体在档案中的位置（多次点击依次查看）">🔖 ${escapeHtml(x)}</span>`));

  const chipsEl = $("#entityChips");
  const toggleBtn = $("#btnToggleEntities");
  chipsEl.innerHTML = chips.join("");
  if (chips.length) {
    // Auto-collapse when > 8 entities so long archives never crowd out the parallel reading view
    const shouldExpand = forceExpand || chips.length <= 8;
    chipsEl.classList.toggle("hidden", !shouldExpand);
    toggleBtn.classList.remove("hidden");
    toggleBtn.dataset.count = String(chips.length);
    toggleBtn.textContent = shouldExpand ? `🏷️ 收起实体 (${chips.length}) ▴` : `🏷️ 展开实体 (${chips.length}) ▾`;
  } else {
    chipsEl.classList.add("hidden");
    toggleBtn.classList.add("hidden");
  }
  $("#summaryStrip").classList.toggle("hidden", !doc.summary && !chips.length);
}

function getSegPdfPage(seg) {
  if (!seg) return null;
  if (seg.pdf_page && Number(seg.pdf_page) > 0) return Number(seg.pdf_page);
  const m = String(seg.source_ref || "").match(/第\s*(\d+)\s*(?:\/\s*\d+\s*)?页/);
  return m ? Number(m[1]) : null;
}

function getSegLabel(seg, idx) {
  if (seg && seg.custom_label) return seg.custom_label;
  if (seg && seg.is_custom) return `新增第 ${idx + 1} 页`;
  const p = getSegPdfPage(seg);
  return p ? `PDF 第 ${p} 页` : `第 ${idx + 1} 页`;
}

function syncActiveSegmentToState() {
  if (!state.currentDoc) return;
  const segs = state.currentDoc.segments || [];
  if (!segs.length) {
    if ($("#docNotesInput")) state.currentDoc.notes = $("#docNotesInput").value;
    return;
  }
  if (state.activeSegIndex < 0 || state.activeSegIndex >= segs.length) return;
  const idx = state.activeSegIndex;
  const seg = segs[idx];
  const card = $("#segmentsContainer .segment-card");
  if (card && Number(card.dataset.index) === idx) {
    const origEl = card.querySelector(".seg-orig-input");
    const transEl = card.querySelector(".seg-trans-input");
    if (origEl) seg.original = origEl.value;
    if (transEl) seg.translation = transEl.value;
  }
  if ($("#activeSegNoteInput")) seg.note = $("#activeSegNoteInput").value;
  if ($("#docNotesInput")) seg.user_note = $("#docNotesInput").value;
}

function renderPageGridPopover() {
  const cellsEl = $("#pageGridCells");
  if (!cellsEl) return;
  const segs = (state.currentDoc && state.currentDoc.segments) || [];
  const activeFilterBtn = $("#pageGridFilters .pg-filter-btn.active");
  const filter = activeFilterBtn ? activeFilterBtn.dataset.pgFilter : "all";
  const rows = [];

  if (state.viewer.isPdf && (state.viewer.pdfTotal || 0) > 0) {
    const total = state.viewer.pdfTotal;
    const byPage = new Map();
    const customSegs = [];
    segs.forEach((seg, idx) => {
      const p = getSegPdfPage(seg);
      if (p && !seg.is_custom && !byPage.has(p)) byPage.set(p, { seg, idx });
      else customSegs.push({ seg, idx });
    });
    const curPdfPage = state.viewer.pdfPage || 1;
    for (let p = 1; p <= total; p++) {
      const entry = byPage.get(p);
      const processed = Boolean(entry);
      const hasTrans = processed && Boolean((entry.seg.translation || "").trim());
      const hasNote = processed && Boolean((entry.seg.user_note || "").trim());
      if (filter === "noted" && !hasNote) continue;
      if (filter === "untranslated" && (!processed || hasTrans)) continue;
      if (filter === "unprocessed" && processed) continue;
      const isActive = processed ? (entry.idx === state.activeSegIndex && p === curPdfPage) : (p === curPdfPage);
      const statusText = !processed ? "未识别（点击查看扫描件）" : `${hasTrans ? "已译" : "已识别未译"}${hasNote ? " · 含笔记" : ""}`;
      const titleAttr = `PDF 第 ${p} 页 · ${statusText}`;
      const dataAttrs = processed ? `data-idx="${entry.idx}" data-pdf-page="${p}"` : `data-pdf-page="${p}"`;
      rows.push(
        `<button type="button" class="pg-cell ${processed ? "" : "pg-cell-unprocessed"} ${isActive ? "active" : ""}" ${dataAttrs} title="${escapeHtml(titleAttr)}">` +
        `<span>${p}</span>` +
        `<span class="pg-dots">${hasTrans ? '<i class="pg-dot translated"></i>' : ""}${hasNote ? '<i class="pg-dot noted"></i>' : ""}</span>` +
        `</button>`
      );
    }
    customSegs.forEach(({ seg, idx }) => {
      const hasTrans = Boolean((seg.translation || "").trim());
      const hasNote = Boolean((seg.user_note || "").trim());
      if (filter === "noted" && !hasNote) return;
      if (filter === "untranslated" && hasTrans) return;
      if (filter === "unprocessed") return;
      const titleAttr = `${getSegLabel(seg, idx)}${hasTrans ? " · 已译" : " · 未译"}${hasNote ? " · 含笔记" : ""}`;
      rows.push(
        `<button type="button" class="pg-cell ${idx === state.activeSegIndex ? "active" : ""}" data-idx="${idx}" title="${escapeHtml(titleAttr)}">` +
        `<span>+${idx + 1}</span>` +
        `<span class="pg-dots">${hasTrans ? '<i class="pg-dot translated"></i>' : ""}${hasNote ? '<i class="pg-dot noted"></i>' : ""}</span>` +
        `</button>`
      );
    });
  } else {
    const sib = getCurrentFolderSiblings(state.currentDoc);
    if (state.currentDoc && state.currentDoc.has_file && sib.docs.length > 1 && sib.index >= 0) {
      sib.docs.forEach((d, i) => {
        const dSegs = Array.isArray(d.segments) ? d.segments : [];
        const processed = dSegs.length > 0;
        const hasTrans = processed && dSegs.some((s) => Boolean((s && s.translation || "").trim()));
        const hasNote = Boolean((d.notes || "").trim()) || (processed && dSegs.some((s) => Boolean((s && s.user_note || "").trim())));
        if (filter === "noted" && !hasNote) return;
        if (filter === "untranslated" && (!processed || hasTrans)) return;
        if (filter === "unprocessed" && processed) return;
        const statusText = !processed ? "未识别" : `${hasTrans ? "已译" : "已识别未译"}${hasNote ? " · 含笔记" : ""}`;
        const titleAttr = `第 ${i + 1} 张 · ${d.title} · ${statusText}`;
        rows.push(
          `<button type="button" class="pg-cell ${processed ? "" : "pg-cell-unprocessed"} ${i === sib.index ? "active" : ""}" data-doc-id="${escapeHtml(d.id)}" title="${escapeHtml(titleAttr)}">` +
          `<span>${i + 1}</span>` +
          `<span class="pg-dots">${hasTrans ? '<i class="pg-dot translated"></i>' : ""}${hasNote ? '<i class="pg-dot noted"></i>' : ""}</span>` +
          `</button>`
        );
      });
    } else {
      segs.forEach((seg, idx) => {
        const hasTrans = Boolean((seg.translation || "").trim());
        const hasNote = Boolean((seg.user_note || "").trim());
        if (filter === "noted" && !hasNote) return;
        if (filter === "untranslated" && hasTrans) return;
        if (filter === "unprocessed") return;
        const pdfPage = getSegPdfPage(seg);
        const numLabel = pdfPage ? String(pdfPage) : String(idx + 1);
        const titleAttr = `${getSegLabel(seg, idx)}${hasTrans ? " · 已译" : " · 未译"}${hasNote ? " · 含笔记" : ""}`;
        rows.push(
          `<button type="button" class="pg-cell ${idx === state.activeSegIndex ? "active" : ""}" data-idx="${idx}" title="${escapeHtml(titleAttr)}">` +
          `<span>${escapeHtml(numLabel)}</span>` +
          `<span class="pg-dots">${hasTrans ? '<i class="pg-dot translated"></i>' : ""}${hasNote ? '<i class="pg-dot noted"></i>' : ""}</span>` +
          `</button>`
        );
      });
    }
  }

  cellsEl.innerHTML = rows.length
    ? rows.join("")
    : `<div style="grid-column:1/-1;text-align:center;color:var(--text-muted);font-size:12px;padding:12px 0;">当前筛选条件下暂无页面</div>`;
}

function renderPageNavBar() {
  const nav = $("#pageNavBar");
  const pillsEl = $("#pageNavPills");
  const inp = $("#pdfPageInput");
  const tot = $("#pdfTotalInfo");
  const prevBtn = $("#btnPrevSeg");
  const nextBtn = $("#btnNextSeg");
  const gridLbl = $("#pageGridCurrentLabel");
  if (!nav) return;

  const segs = (state.currentDoc && state.currentDoc.segments) || [];
  const sib = getCurrentFolderSiblings(state.currentDoc);
  const isPdf = Boolean(state.viewer.isPdf);
  const isFolderMulti = Boolean(!isPdf && state.currentDoc && state.currentDoc.has_file && sib.docs.length > 1 && sib.index >= 0);

  if (!isPdf && !isFolderMulti && !segs.length) {
    nav.classList.add("hidden");
    if (pillsEl) pillsEl.innerHTML = "";
    return;
  }

  nav.classList.remove("hidden");

  if (isPdf) {
    const p = state.viewer.pdfPage || 1;
    const total = state.viewer.pdfTotal || 1;
    if (inp) { inp.value = String(p); inp.max = String(total); inp.title = "输入 PDF 页码按回车直达"; }
    if (tot) tot.textContent = String(total);
    if (prevBtn) { prevBtn.disabled = p <= 1; prevBtn.title = "上一页 (Alt+←)"; }
    if (nextBtn) { nextBtn.disabled = p >= total; nextBtn.title = "下一页 (Alt+→)"; }
    if (gridLbl) gridLbl.textContent = `PDF 第 ${p} / ${total} 页`;
  } else if (isFolderMulti) {
    const cur = sib.index + 1;
    const total = sib.docs.length;
    if (inp) { inp.value = String(cur); inp.max = String(total); inp.title = `文件夹「${sib.folder}」序号，输入数字回车直达`; }
    if (tot) tot.textContent = String(total);
    if (prevBtn) { prevBtn.disabled = sib.index <= 0; prevBtn.title = sib.index > 0 ? `上一张：${sib.docs[sib.index - 1].title} (Alt+←)` : "已是第一张"; }
    if (nextBtn) { nextBtn.disabled = sib.index >= total - 1; nextBtn.title = sib.index < total - 1 ? `下一张：${sib.docs[sib.index + 1].title} (Alt+→)` : "已是最后一张"; }
    if (gridLbl) gridLbl.textContent = `${cur} / ${total}`;
  } else {
    const cur = state.activeSegIndex + 1;
    const total = segs.length;
    if (inp) { inp.value = String(cur); inp.max = String(total); inp.title = "输入页码按回车直达"; }
    if (tot) tot.textContent = String(total);
    if (prevBtn) { prevBtn.disabled = state.activeSegIndex <= 0; prevBtn.title = "上一页 (Alt+←)"; }
    if (nextBtn) { nextBtn.disabled = state.activeSegIndex >= total - 1; nextBtn.title = "下一页 (Alt+→)"; }
    if (gridLbl) gridLbl.textContent = `第 ${cur} / ${total} 页`;
  }

  if (pillsEl) pillsEl.innerHTML = "";
  if ($("#pageGridPopover") && !$("#pageGridPopover").classList.contains("hidden")) {
    renderPageGridPopover();
  }
}

async function switchToSegment(idx, opts = {}) {
  const { syncPdf = true } = opts;
  if (!state.currentDoc) return;
  const segs = state.currentDoc.segments || [];
  if (!segs.length) return;
  syncActiveSegmentToState();
  const targetIdx = Math.max(0, Math.min(idx, segs.length - 1));
  state.activeSegIndex = targetIdx;
  renderSegments();
  saveLastSession();
  if (syncPdf && state.viewer.isPdf && state.viewer.pdfDoc) {
    const p = getSegPdfPage(segs[targetIdx]);
    if (p && p >= 1 && p <= state.viewer.pdfTotal && p !== state.viewer.pdfPage) {
      await renderPdfPage(p);
    }
  }
}


// ---------------- v3.8.0: Scan Highlight Sync & Dual-Engine Variant Proofreading ----------------
let _locateTimer = null;

function clearSourceLocateHighlight() {
  const el = $("#ocrLocateHighlight");
  if (el) el.classList.add("hidden");
}

function _normMatchStr(s) {
  return String(s || "").toLowerCase().replace(/[\s\p{P}\p{S}]+/gu, "");
}

function _bigramSim(a, b) {
  if (!a || !b) return 0;
  if (b.includes(a)) return 1.0;
  if (a.includes(b) && b.length >= 4) return 0.9;
  const makeGrams = (str) => {
    const m = new Map();
    if (str.length < 2) { m.set(str, 1); return m; }
    for (let i = 0; i < str.length - 1; i++) {
      const g = str.slice(i, i + 2);
      m.set(g, (m.get(g) || 0) + 1);
    }
    return m;
  };
  const ga = makeGrams(a);
  const gb = makeGrams(b);
  let hit = 0;
  let totalA = 0;
  ga.forEach((cnt, g) => {
    totalA += cnt;
    if (gb.has(g)) hit += Math.min(cnt, gb.get(g));
  });
  return totalA ? hit / totalA : 0;
}

function _getActiveScanMediaEl(seg) {
  const dropZone = $("#dropZone");
  if (!dropZone) return null;
  if (state.viewer && state.viewer.isPdf) {
    const stack = $("#pdfScrollStack");
    if (stack && !stack.classList.contains("hidden")) {
      const pn = (seg && seg.pdf_page) || state.viewer.pdfPage || 1;
      const pgCanvas = stack.querySelector(`[data-page="${pn}"] canvas`);
      if (pgCanvas && pgCanvas.getBoundingClientRect().width > 10) return pgCanvas;
    }
    const single = $("#pdfCanvas");
    if (single && !single.classList.contains("hidden") && single.getBoundingClientRect().width > 10) return single;
    return null;
  }
  const img = $("#docImage");
  if (img && !img.classList.contains("hidden") && img.getBoundingClientRect().width > 10) return img;
  return null;
}

function locateTextOnSource(queryText, seg, selStart = -1, selEnd = -1) {
  const q = String(queryText || "").trim();
  if (q.length < 2 || !seg) {
    clearSourceLocateHighlight();
    return;
  }
  const dropZone = $("#dropZone");
  const hl = $("#ocrLocateHighlight");
  const tag = $("#ocrLocateTag");
  const media = _getActiveScanMediaEl(seg);
  if (!dropZone || !hl || !media) {
    clearSourceLocateHighlight();
    return;
  }

  const normQ = _normMatchStr(q);
  const blocks = Array.isArray(seg.ocr_blocks) ? seg.ocr_blocks.filter((b) => b && Array.isArray(b.bbox) && b.bbox.length === 4) : [];
  let box = null;
  let isApprox = false;

  if (blocks.length && normQ.length >= 2) {
    const scored = blocks.map((b) => {
      const nb = _normMatchStr(b.text);
      const exact = nb && (nb.includes(normQ) || (normQ.length >= 8 && normQ.includes(nb)));
      const score = exact ? 1.0 : _bigramSim(normQ, nb);
      return { b, score, exact };
    });
    scored.sort((x, y) => y.score - x.score);
    const top = scored[0];
    if (top && top.score >= 0.30) {
      // If selection spans multiple blocks, union all blocks with strong overlap
      const hits = scored.filter((x) => x.exact || x.score >= Math.max(0.45, top.score - 0.18)).slice(0, 4);
      let x1 = 1, y1 = 1, x2 = 0, y2 = 0;
      hits.forEach((h) => {
        x1 = Math.min(x1, h.b.bbox[0]);
        y1 = Math.min(y1, h.b.bbox[1]);
        x2 = Math.max(x2, h.b.bbox[2]);
        y2 = Math.max(y2, h.b.bbox[3]);
      });
      box = [x1, y1, x2, y2];
    }
  }

  if (!box) {
    // Graceful fallback: soft horizontal reading band by relative line position
    const full = String(seg.original || "");
    if (!full) { clearSourceLocateHighlight(); return; }
    let sIdx = selStart >= 0 ? selStart : full.indexOf(q);
    if (sIdx < 0) sIdx = full.toLowerCase().indexOf(q.toLowerCase());
    if (sIdx < 0) { clearSourceLocateHighlight(); return; }
    const eIdx = selEnd > sIdx ? selEnd : Math.min(full.length, sIdx + q.length);
    const totalLen = Math.max(1, full.length);
    const y1 = Math.max(0.02, Math.min(0.90, (sIdx / totalLen) * 0.92 + 0.03));
    const y2 = Math.max(y1 + 0.06, Math.min(0.97, (eIdx / totalLen) * 0.92 + 0.08));
    box = [0.03, y1, 0.97, y2];
    isApprox = true;
  }

  const mRect = media.getBoundingClientRect();
  const dRect = dropZone.getBoundingClientRect();
  const pad = isApprox ? 0 : 4;
  const left = (mRect.left - dRect.left) + dropZone.scrollLeft + box[0] * mRect.width - pad;
  const top = (mRect.top - dRect.top) + dropZone.scrollTop + box[1] * mRect.height - pad;
  const width = Math.max(18, (box[2] - box[0]) * mRect.width + pad * 2);
  const height = Math.max(16, (box[3] - box[1]) * mRect.height + pad * 2);

  hl.style.left = `${Math.round(left)}px`;
  hl.style.top = `${Math.round(top)}px`;
  hl.style.width = `${Math.round(width)}px`;
  hl.style.height = `${Math.round(height)}px`;
  hl.classList.toggle("is-approx", isApprox);
  if (tag) tag.textContent = isApprox ? "大致行区定位（接入 MinerU 可逐行精准框选）" : "原图精准定位";
  hl.classList.remove("hidden");

  // Smoothly scroll dropZone so highlight is centered
  const targetScrollTop = Math.max(0, top - dropZone.clientHeight * 0.35);
  const targetScrollLeft = Math.max(0, left - dropZone.clientWidth * 0.25);
  dropZone.scrollTo({ top: targetScrollTop, left: targetScrollLeft, behavior: "smooth" });
}

function _tokenizeDiff(text) {
  const tokens = [];
  const re = /\d+(?:[.,:/-]\d+)*|[A-Za-z]+(?:['’-][A-Za-z]+)*|\n+|[^\S\n]+|[\u4e00-\u9fff]|./g;
  let m;
  while ((m = re.exec(String(text || ""))) !== null) {
    tokens.push(m[0]);
  }
  return tokens;
}

function computeOcrDiff(curText, altText) {
  const a = _tokenizeDiff(curText).filter((t) => !/^[^\S\n]+$/.test(t) || t === " ");
  const b = _tokenizeDiff(altText).filter((t) => !/^[^\S\n]+$/.test(t) || t === " ");
  // Bound DP size for instant responsiveness
  const maxN = 450;
  const aa = a.slice(0, maxN);
  const bb = b.slice(0, maxN);
  const n = aa.length, m = bb.length;
  const dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      if (aa[i] === bb[j]) dp[i][j] = dp[i + 1][j + 1] + 1;
      else dp[i][j] = dp[i + 1][j] >= dp[i][j + 1] ? dp[i + 1][j] : dp[i][j + 1];
    }
  }
  const ops = [];
  let i = 0, j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && aa[i] === bb[j]) {
      ops.push({ type: "eq", text: aa[i] });
      i++; j++;
    } else if (i < n && (j >= m || dp[i + 1][j] >= dp[i][j + 1])) {
      ops.push({ type: "cur", text: aa[i] });
      i++;
    } else {
      ops.push({ type: "alt", text: bb[j] });
      j++;
    }
  }
  // Merge adjacent cur/alt into concise diff items
  const merged = [];
  let numDiffs = 0, wordDiffs = 0;
  let k = 0;
  while (k < ops.length) {
    if (ops[k].type === "eq") {
      let s = ops[k].text;
      k++;
      while (k < ops.length && ops[k].type === "eq") { s += ops[k].text; k++; }
      merged.push({ type: "eq", text: s });
    } else {
      let curBuf = "", altBuf = "";
      while (k < ops.length && ops[k].type !== "eq") {
        if (ops[k].type === "cur") curBuf += ops[k].text;
        else altBuf += ops[k].text;
        k++;
      }
      const cTrim = curBuf.trim(), aTrim = altBuf.trim();
      if (!cTrim && !aTrim) {
        merged.push({ type: "eq", text: curBuf || altBuf });
      } else {
        const isNum = /\d/.test(cTrim) || /\d/.test(aTrim);
        if (isNum) numDiffs++; else wordDiffs++;
        merged.push({ type: "diff", cur: curBuf, alt: altBuf, isNum });
      }
    }
  }
  return { items: merged, numDiffs, wordDiffs, totalDiffs: numDiffs + wordDiffs, truncated: a.length > maxN || b.length > maxN };
}

// ---------------- v3.9.0: Independent Text Annotation Layer (Bold / Highlight / Color / Word-style Comments) ----------------
function getActiveSegmentId(seg, idx) {
  return (seg && seg.id) ? String(seg.id) : `page_${(idx ?? 0) + 1}`;
}

function getSegmentFieldAnnotations(seg, idx, field) {
  const anns = (state.currentDoc && Array.isArray(state.currentDoc.annotations)) ? state.currentDoc.annotations : [];
  const segId = getActiveSegmentId(seg, idx);
  return anns.filter((a) => a && String(a.segment_id || "") === segId && String(a.field || "") === field);
}

function resolveAnnotationSpanJs(text, ann) {
  if (!text || !ann) return null;
  const n = text.length;
  const s = Math.max(0, Math.min(n, Number(ann.start_offset) || 0));
  const e = Math.max(s, Math.min(n, Number(ann.end_offset) || s));
  const anchor = String(ann.anchor_text || "");
  if (e > s && (!anchor || text.slice(s, e) === anchor)) return [s, e];
  if (!anchor) return e > s ? [s, e] : null;
  const prefix = String(ann.prefix_context || "");
  const suffix = String(ann.suffix_context || "");
  if (prefix || suffix) {
    const combo = prefix + anchor + suffix;
    const pos = text.indexOf(combo);
    if (pos >= 0) {
      const ns = pos + prefix.length;
      return [ns, ns + anchor.length];
    }
  }
  let best = null;
  let bestDist = Infinity;
  let pos = text.indexOf(anchor, 0);
  while (pos >= 0) {
    const d = Math.abs(pos - s);
    if (d < bestDist) {
      bestDist = d;
      best = [pos, pos + anchor.length];
    }
    pos = text.indexOf(anchor, pos + 1);
  }
  return best;
}

function renderAnnotatedTextHtml(text, anns) {
  const raw = String(text || "");
  if (!raw) return "";
  const resolved = [];
  for (const ann of (anns || [])) {
    const hasAny = Boolean(ann.is_bold || (ann.highlight_color || "").trim() || (ann.text_color || "").trim() || (ann.comment || "").trim());
    if (!hasAny) continue;
    const span = resolveAnnotationSpanJs(raw, ann);
    if (span && span[1] > span[0]) resolved.push({ s: span[0], e: span[1], ann });
  }
  if (!resolved.length) return escapeHtml(raw);

  const ptSet = new Set([0, raw.length]);
  for (const r of resolved) {
    ptSet.add(r.s);
    ptSet.add(r.e);
  }
  const points = Array.from(ptSet).sort((a, b) => a - b);
  const parts = [];
  for (let i = 0; i < points.length - 1; i++) {
    const ps = points[i];
    const pe = points[i + 1];
    if (pe <= ps) continue;
    const chunk = escapeHtml(raw.slice(ps, pe));
    const active = resolved.filter((r) => r.s <= ps && r.e >= pe).map((r) => r.ann);
    if (!active.length) {
      parts.push(chunk);
      continue;
    }
    const cls = ["ann-span"];
    if (active.some((a) => Boolean(a.is_bold))) cls.push("ann-bold");
    let hl = "";
    let tc = "";
    let commentAnn = null;
    for (const a of active) {
      if ((a.highlight_color || "").trim()) hl = a.highlight_color.trim();
      if ((a.text_color || "").trim()) tc = a.text_color.trim();
      if ((a.comment || "").trim()) commentAnn = a;
    }
    if (hl) cls.push(`ann-hl-${hl}`);
    if (commentAnn) cls.push("ann-has-comment");
    const safeTc = tc ? tc.replace(/[^#a-zA-Z0-9(),.%\s-]/g, "").trim() : "";
    const styleAttr = safeTc ? ` style="color:${escapeHtml(safeTc)}"` : "";
    const idsAttr = escapeHtml(active.map((a) => a.id).join(","));
    const commentAttr = commentAnn
      ? ` data-comment-ann-id="${escapeHtml(commentAnn.id)}" data-comment="${escapeHtml(commentAnn.comment)}"`
      : "";
    parts.push(`<span class="${cls.join(" ")}" data-ann-ids="${idsAttr}"${commentAttr}${styleAttr}>${chunk}</span>`);
  }
  return parts.join("");
}

function getSelectionOffsetsInRichView(richEl) {
  const sel = window.getSelection();
  if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return null;
  const range = sel.getRangeAt(0);
  if (!richEl.contains(range.startContainer) || !richEl.contains(range.endContainer)) return null;
  let start = -1;
  let end = -1;
  let offset = 0;
  const walker = document.createTreeWalker(richEl, NodeFilter.SHOW_TEXT, null);
  let node = walker.nextNode();
  while (node) {
    const len = node.nodeValue ? node.nodeValue.length : 0;
    if (node === range.startContainer) start = offset + range.startOffset;
    if (node === range.endContainer) end = offset + range.endOffset;
    offset += len;
    node = walker.nextNode();
  }
  if (start < 0 || end < 0) return null;
  if (start > end) [start, end] = [end, start];
  return { start, end };
}

function setColumnEditMode(colEl, editing) {
  if (!colEl) return;
  const richEl = colEl.querySelector(".seg-rich-view");
  const taEl = colEl.querySelector(".seg-textarea");
  const toggleBtn = colEl.querySelector(".seg-edit-toggle-btn");
  if (!richEl || !taEl) return;
  if (editing) {
    richEl.classList.add("hidden");
    taEl.classList.remove("hidden");
    if (toggleBtn) {
      toggleBtn.textContent = "✓ 完成编辑";
      toggleBtn.classList.add("is-editing");
    }
    taEl.focus();
  } else {
    syncActiveSegmentToState();
    const field = colEl.classList.contains("seg-col-orig") ? "original" : "translation";
    const segs = (state.currentDoc && state.currentDoc.segments) || [];
    const seg = segs[state.activeSegIndex];
    const txt = taEl.value || "";
    if (!txt.trim()) {
      // Keep textarea visible when empty so user can type immediately
      richEl.classList.add("hidden");
      taEl.classList.remove("hidden");
      if (toggleBtn) {
        toggleBtn.textContent = "✓ 完成编辑";
        toggleBtn.classList.add("is-editing");
      }
      return;
    }
    const anns = seg ? getSegmentFieldAnnotations(seg, state.activeSegIndex, field) : [];
    richEl.innerHTML = renderAnnotatedTextHtml(txt, anns);
    taEl.classList.add("hidden");
    richEl.classList.remove("hidden");
    if (toggleBtn) {
      toggleBtn.textContent = "✎ 编辑文本";
      toggleBtn.classList.remove("is-editing");
    }
  }
}

function refreshActiveRichViews() {
  const segs = (state.currentDoc && state.currentDoc.segments) || [];
  const seg = segs[state.activeSegIndex];
  if (!seg) return;
  const card = $("#segmentsContainer .segment-card");
  if (!card) return;
  for (const field of ["original", "translation"]) {
    const col = card.querySelector(field === "original" ? ".seg-col-orig" : ".seg-col-trans");
    if (!col) continue;
    const richEl = col.querySelector(".seg-rich-view");
    const taEl = col.querySelector(".seg-textarea");
    if (!richEl || !taEl) continue;
    const anns = getSegmentFieldAnnotations(seg, state.activeSegIndex, field);
    richEl.innerHTML = renderAnnotatedTextHtml(taEl.value || "", anns);
  }
}

function renderSegments(opts = {}) {
  const container = $("#segmentsContainer");
  container.className = `segments-container mode-${state.viewMode}`;
  const segs = (state.currentDoc && state.currentDoc.segments) || [];
  if (!segs.length) {
    state.activeSegIndex = 0;
    renderPageNavBar();
    container.innerHTML = `<div class="empty-drop" style="margin:auto;"><div class="drop-icon">🔍</div><div class="drop-title">尚无识别文本</div><div class="drop-sub">点击「✨ 一键识别并对照翻译」或「＋ 新增页面」开始</div></div>`;
    if ($("#activeSegNoteInput")) $("#activeSegNoteInput").value = "";
    if ($("#docNotesInput")) $("#docNotesInput").value = (state.currentDoc && state.currentDoc.notes) || "";
    if ($("#pageNoteBadge")) $("#pageNoteBadge").textContent = "等待识别";
    if ($("#userNoteBadge")) $("#userNoteBadge").textContent = "等待识别";
    return;
  }

  if (state.viewer.isPdf && state.activeSegIndex === -1) {
    const curPage = state.viewer.pdfPage || 1;
    const matchIdx = segs.findIndex((s) => getSegPdfPage(s) === curPage);
    if (matchIdx >= 0) {
      state.activeSegIndex = matchIdx;
    } else {
      renderPageNavBar();
      container.innerHTML = `<div class="empty-drop" style="margin:auto;text-align:center;">
        <div class="drop-icon"><svg class="ui-ic ui-ic-xl"><use href="#ic-file"/></svg></div>
        <div class="drop-title">PDF 第 ${curPage} 页尚无识别文本</div>
        <div class="drop-sub">当前左侧正在预览第 ${curPage} 页，尚未执行 OCR 或翻译。</div>
        <button type="button" class="btn btn-ai-primary btn-sm btn-quick-ocr-page" style="margin-top:12px;"><svg class="ui-ic ui-ic-sm"><use href="#ic-sparkle"/></svg>识别并翻译当前第 ${curPage} 页</button>
      </div>`;
      if ($("#activeSegNoteInput")) $("#activeSegNoteInput").value = "";
      if ($("#docNotesInput")) $("#docNotesInput").value = "";
      if ($("#pageNoteBadge")) $("#pageNoteBadge").textContent = `PDF 第 ${curPage} 页 · 未识别`;
      if ($("#userNoteBadge")) $("#userNoteBadge").textContent = `PDF 第 ${curPage} 页 · 未识别`;
      return;
    }
  }

  state.activeSegIndex = Math.max(0, Math.min(state.activeSegIndex, segs.length - 1));
  renderPageNavBar();

  const idx = state.activeSegIndex;
  const seg = segs[idx];
  const label = getSegLabel(seg, idx);
  const conf = seg.confidence || "high";
  const confText = conf === "high" ? "高置信" : conf === "medium" ? "需核对" : "字迹模糊";
  const srcRef = seg.source_ref || (state.currentDoc && state.currentDoc.filename) || "";
  clearSourceLocateHighlight();
  const hasAltOcr = Boolean((seg.alt_ocr_text || "").trim() && (seg.alt_ocr_text || "").trim() !== (seg.original || "").trim());
  const diffInfo = hasAltOcr ? computeOcrDiff(seg.original || "", seg.alt_ocr_text || "") : null;

  // Single-page focus view: show ONLY the active page so original & translation fill full height cleanly
  container.innerHTML = `
      <div class="segment-card" data-index="${idx}">
        <div class="segment-head">
          <div>
            <span class="seg-num">${escapeHtml(label)}</span>
            <span class="conf-badge conf-${conf}">${confText}</span>
            ${srcRef ? `<span class="src-badge" title="内容来源：${escapeHtml(srcRef)}">来源：${escapeHtml(srcRef)}</span>` : ""}
          </div>
          <div class="btn-row">
            ${diffInfo && diffInfo.totalDiffs > 0 ? `<button class="btn btn-xs btn-ocr-diff" id="btnToggleOcrDiff" title="展开双源 OCR 异文核校（点击差异词可在左图定位）">异文核校 (${diffInfo.totalDiffs})</button>` : ""}
            <button class="btn btn-soft btn-xs btn-polish-seg" data-index="${idx}" title="精细润色或重译本页译文">✨ 润色本页</button>
            <button class="icon-btn btn-del-seg" data-index="${idx}" title="删除此页">✕</button>
          </div>
        </div>
        ${diffInfo && diffInfo.totalDiffs > 0 ? `
        <div class="ocr-diff-panel hidden" id="ocrDiffPanel">
          <div class="ocr-diff-head">
            <div class="ocr-diff-stats">
              <span><strong>异文核校</strong>：当前（${escapeHtml(seg.ocr_engine || "当前版本")}） vs 对比底稿（${escapeHtml(seg.alt_ocr_engine || "上一版识别")}）</span>
              ${diffInfo.numDiffs ? `<span class="ocr-diff-pill num">数字异文 ${diffInfo.numDiffs} 处</span>` : ""}
              ${diffInfo.wordDiffs ? `<span class="ocr-diff-pill word">字词分歧 ${diffInfo.wordDiffs} 处</span>` : ""}
            </div>
            <div class="btn-row">
              <button type="button" class="btn btn-ghost btn-xs" id="btnAdoptAltOcr" title="与对比底稿互换原文（不丢失当前版本，可随时换回）">⇄ 切换采用对比底稿</button>
            </div>
          </div>
          <div class="ocr-diff-body" id="ocrDiffBody"></div>
        </div>` : ""}
        <div class="segment-body">
          <div class="seg-col seg-col-orig">
            <div class="seg-col-head">
              <div class="seg-col-label">原文 (Original · 保留原版面相对位置)</div>
              <button type="button" class="seg-edit-toggle-btn${(seg.original || "").trim() ? "" : " is-editing"}" data-field="original" title="切换原文阅读标注模式 / 纯文本编辑模式">${(seg.original || "").trim() ? "✎ 编辑文本" : "✓ 完成编辑"}</button>
            </div>
            <div class="seg-rich-view seg-rich-orig${(seg.original || "").trim() ? "" : " hidden"}" data-field="original">${renderAnnotatedTextHtml(seg.original || "", getSegmentFieldAnnotations(seg, idx, "original"))}</div>
            <textarea class="seg-textarea seg-orig-input${(seg.original || "").trim() ? " hidden" : ""}" placeholder="整页原文...">${escapeHtml(seg.original || "")}</textarea>
          </div>
          <div class="seg-splitter-v" title="左右拖动调整原文与译文宽窄（双击恢复等宽）"></div>
          <div class="seg-col seg-col-trans">
            <div class="seg-col-head">
              <div class="seg-col-label">译文 (Translation · 精准流畅对照)</div>
              <button type="button" class="seg-edit-toggle-btn${(seg.translation || "").trim() ? "" : " is-editing"}" data-field="translation" title="切换译文阅读标注模式 / 纯文本编辑模式">${(seg.translation || "").trim() ? "✎ 编辑文本" : "✓ 完成编辑"}</button>
            </div>
            <div class="seg-rich-view seg-rich-trans${(seg.translation || "").trim() ? "" : " hidden"}" data-field="translation">${renderAnnotatedTextHtml(seg.translation || "", getSegmentFieldAnnotations(seg, idx, "translation"))}</div>
            <textarea class="seg-textarea seg-trans-input${(seg.translation || "").trim() ? " hidden" : ""}" placeholder="整页译文...">${escapeHtml(seg.translation || "")}</textarea>
          </div>
        </div>
      </div>`;

  // Always-visible docked panels synced to the active page
  if ($("#activeSegNoteInput")) $("#activeSegNoteInput").value = seg.note || "";
  const fallbackLegacyNote = (!seg.user_note && idx === 0 && segs.length === 1 && state.currentDoc && state.currentDoc.notes) ? state.currentDoc.notes : "";
  if ($("#docNotesInput")) $("#docNotesInput").value = seg.user_note || fallbackLegacyNote;
  if ($("#pageNoteBadge")) $("#pageNoteBadge").textContent = `当前联动：${label}`;
  if ($("#userNoteBadge")) $("#userNoteBadge").textContent = `当前联动：${label}`;

  // v3.9.0: Toggle between annotated reading mode and raw text edit mode
  container.querySelectorAll(".seg-edit-toggle-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const col = btn.closest(".seg-col");
      if (!col) return;
      const isEditing = btn.classList.contains("is-editing");
      setColumnEditMode(col, !isEditing);
    });
  });

  // v3.8.0 + v3.9.0: Mouse-select on original text (both rich view & textarea) -> highlight left scan
  const origTa = container.querySelector(".seg-orig-input");
  const origRich = container.querySelector(".seg-rich-orig");
  if (origTa) {
    const triggerLocate = () => {
      clearTimeout(_locateTimer);
      _locateTimer = setTimeout(() => {
        const s = origTa.selectionStart ?? 0;
        const e = origTa.selectionEnd ?? 0;
        if (e - s >= 2) {
          const picked = origTa.value.slice(s, e);
          locateTextOnSource(picked, seg, s, e);
        } else {
          clearSourceLocateHighlight();
        }
      }, 60);
    };
    origTa.addEventListener("mouseup", triggerLocate);
    origTa.addEventListener("keyup", triggerLocate);
  }
  if (origRich) {
    const triggerRichLocate = () => {
      clearTimeout(_locateTimer);
      _locateTimer = setTimeout(() => {
        const offs = getSelectionOffsetsInRichView(origRich);
        if (offs && offs.end - offs.start >= 2) {
          const picked = (seg.original || "").slice(offs.start, offs.end);
          locateTextOnSource(picked, seg, offs.start, offs.end);
        } else {
          clearSourceLocateHighlight();
        }
      }, 60);
    };
    origRich.addEventListener("mouseup", triggerRichLocate);
  }

  // v3.8.0: Dual-engine variant proofreading panel interactions
  if (diffInfo && diffInfo.totalDiffs > 0) {
    const diffBtn = $("#btnToggleOcrDiff");
    const diffPanel = $("#ocrDiffPanel");
    const diffBody = $("#ocrDiffBody");
    const adoptBtn = $("#btnAdoptAltOcr");
    if (diffBody) {
      diffBody.innerHTML = diffInfo.items.map((it, di) => {
        if (it.type === "eq") return escapeHtml(it.text);
        const cls = it.isNum ? "diff-tok diff-tok-num" : "diff-tok diff-tok-chg";
        const curShown = it.cur ? escapeHtml(it.cur) : "∅";
        const altShown = it.alt ? `<span class="diff-tok-alt">${escapeHtml(it.alt)}</span>` : "";
        const tip = `${it.isNum ? "数字异文" : "字词分歧"} · 点击在左图定位原位`;
        return `<span class="${cls}" data-di="${di}" title="${tip}">${curShown}${altShown}</span>`;
      }).join("");
      diffBody.querySelectorAll(".diff-tok").forEach((el) => {
        el.addEventListener("click", () => {
          const di = Number(el.dataset.di);
          const it = diffInfo.items[di];
          if (!it) return;
          // Build short surrounding context (~18 chars) for rock-solid bbox matching
          const prevEq = (di > 0 && diffInfo.items[di - 1].type === "eq") ? diffInfo.items[di - 1].text.slice(-10) : "";
          const nextEq = (di + 1 < diffInfo.items.length && diffInfo.items[di + 1].type === "eq") ? diffInfo.items[di + 1].text.slice(0, 10) : "";
          const query = (prevEq + (it.cur || it.alt || "") + nextEq).trim() || (it.cur || it.alt || "");
          locateTextOnSource(query, seg);
        });
      });
    }
    if (diffBtn && diffPanel) {
      if (opts && opts.openDiff) {
        diffPanel.classList.remove("hidden");
        diffBtn.classList.add("active");
      }
      diffBtn.addEventListener("click", () => {
        const opening = diffPanel.classList.contains("hidden");
        diffPanel.classList.toggle("hidden", !opening);
        diffBtn.classList.toggle("active", opening);
      });
    }
    if (adoptBtn) {
      adoptBtn.addEventListener("click", async () => {
        const wasOpen = diffPanel && !diffPanel.classList.contains("hidden");
        const oldCur = seg.original || "";
        const oldEng = seg.ocr_engine || "当前版本";
        seg.original = seg.alt_ocr_text || "";
        seg.ocr_engine = seg.alt_ocr_engine || "对比底稿";
        seg.alt_ocr_text = oldCur;
        seg.alt_ocr_engine = oldEng;
        renderSegments({ openDiff: wasOpen });
        toast("已一键互换采用对比底稿（原版本与坐标骨架均完整保留，可随时切回）", "success");
        await saveCurrentDocument(true);
      });
    }
  }
}

function collectSegmentsFromDOM() {
  if (!state.currentDoc) return [];
  syncActiveSegmentToState();
  return (state.currentDoc.segments || []).map((seg, i) => ({
    id: seg.id || `page_${i + 1}`,
    original: seg.original || "",
    translation: seg.translation || "",
    note: seg.note || "",
    user_note: seg.user_note || "",
    pdf_page: seg.is_custom ? null : (seg.pdf_page ?? getSegPdfPage(seg)),
    is_custom: Boolean(seg.is_custom),
    custom_label: seg.custom_label || "",
    confidence: seg.confidence || "high",
    source_ref: seg.source_ref || "",
    ocr_blocks: Array.isArray(seg.ocr_blocks) ? seg.ocr_blocks : [],
    ocr_engine: seg.ocr_engine || "",
    alt_ocr_text: seg.alt_ocr_text || "",
    alt_ocr_engine: seg.alt_ocr_engine || "",
  }));
}

async function saveCurrentDocument(silent = false) {
  if (!state.currentDoc) return;
  const data = await api(`/api/documents/${encodeURIComponent(state.currentDoc.id)}`, {
    method: "PUT",
    body: JSON.stringify({
      title: $("#docTitleInput").value.trim() || "未命名文献",
      era: $("#docEraInput").value.trim(),
      source_citation: $("#docCitationInput").value.trim(),
      doc_type: $("#docTypeSelect").value,
      source_lang: $("#sourceLangSelect").value,
      target_lang: $("#targetLangSelect").value,
      segments: collectSegmentsFromDOM(),
      notes: $("#docNotesInput").value,
    }),
  });
  state.currentDoc = data.document;
  const i = state.documents.findIndex((d) => d.id === state.currentDoc.id);
  if (i >= 0) state.documents[i] = state.currentDoc;
  renderDocSelect();
  if (!silent) toast("文献校对已保存", "success");
}

// ---------------- Upload & Batch Queue ----------------
const batchCtrl = { running: false, paused: false, stopped: false, minimized: false, doneTarget: null, abortController: null };

async function batchApi(path, options = {}) {
  const ctrl = new AbortController();
  batchCtrl.abortController = ctrl;
  try {
    return await api(path, { ...options, signal: ctrl.signal });
  } finally {
    if (batchCtrl.abortController === ctrl) batchCtrl.abortController = null;
  }
}

function setBatchProgress(pct, statusText, miniText) {
  if (typeof pct === "number" && !isNaN(pct)) {
    const clamped = Math.max(0, Math.min(100, Math.round(pct)));
    if ($("#batchBarFill")) $("#batchBarFill").style.width = `${clamped}%`;
    if ($("#batchMiniPct")) $("#batchMiniPct").textContent = `${clamped}%`;
  }
  if (statusText !== undefined && statusText !== null) {
    if ($("#batchStatusText")) $("#batchStatusText").textContent = statusText;
    if ($("#batchMiniText")) $("#batchMiniText").textContent = miniText || statusText;
  }
}

function minimizeBatchToBackground(silent = false) {
  $("#batchModal").classList.add("hidden");
  if (batchCtrl.running) {
    batchCtrl.minimized = true;
    if ($("#batchMiniPill")) $("#batchMiniPill").classList.remove("hidden");
    if (!silent) toast("批量处理已转入后台运行，你可以自由阅读其他文献，完成后会小窗提示", "info");
  }
}

function reopenBatchModal() {
  batchCtrl.minimized = false;
  if ($("#batchMiniPill")) $("#batchMiniPill").classList.add("hidden");
  $("#batchModal").classList.remove("hidden");
}

function showBatchDonePopup({ ok = true, title = "", message = "", projectId = null, docId = null, onOpen = null, openLabel = "" }) {
  const pop = $("#batchDonePopup");
  if (!pop) return;
  batchCtrl.doneTarget = (docId || onOpen) ? { projectId, docId, onOpen } : null;
  if ($("#batchDoneTitle")) $("#batchDoneTitle").textContent = title || (ok ? "✅ 批量处理已完成" : "⚠️ 批量处理中断");
  if ($("#batchDoneMsg")) $("#batchDoneMsg").textContent = message || "";
  const openBtn = $("#btnBatchDoneOpen");
  if (openBtn) {
    openBtn.textContent = openLabel || "立即打开查看";
    openBtn.classList.toggle("hidden", !(docId || onOpen));
  }
  pop.classList.remove("hidden");
}

async function refreshAfterBatchSilently(batchProjectId, batchDocId) {
  try {
    if (state.currentProjectId === batchProjectId) {
      const q = `?project_id=${encodeURIComponent(state.currentProjectId)}`;
      const data = await api(`/api/documents${q}`);
      state.documents = data.documents || [];
      renderDocSelect();
      if (batchDocId && state.currentDocId === batchDocId) {
        await selectDocument(batchDocId, { preserveViewer: true, targetSegIndex: state.activeSegIndex });
      }
    }
  } catch (_) {}
}

function normalizeRelPathForDedup(raw) {
  return String(raw || "")
    .replace(/\\/g, "/")
    .replace(/^\/+/, "")
    .replace(/\/+$/, "")
    .toLowerCase();
}

function isPathSuffixDuplicate(newNorm, existNorm) {
  if (!newNorm || !existNorm) return false;
  if (newNorm === existNorm) return true;
  // Require at least one folder segment ("/") on the shorter side so bare "001.jpg" across different folders never false-matches
  if (existNorm.includes("/") && newNorm.endsWith("/" + existNorm)) return true;
  if (newNorm.includes("/") && existNorm.endsWith("/" + newNorm)) return true;
  return false;
}

async function computeBrowserFileSha256(file) {
  if (!file || !window.crypto || !window.crypto.subtle || file.size > 200 * 1024 * 1024) return "";
  try {
    const buf = await file.arrayBuffer();
    const digest = await window.crypto.subtle.digest("SHA-256", buf);
    return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
  } catch (_) {
    return "";
  }
}

async function filterDuplicateFilesForCurrentProject(files) {
  let existing = [];
  try {
    const res = await api(`/api/projects/${encodeURIComponent(state.currentProjectId)}/file-fingerprints`);
    existing = Array.isArray(res.items) ? res.items : [];
  } catch (_) {
    existing = (state.documents || []).map((d) => ({ id: d.id, filename: d.filename || "", title: d.title || "", file_size: 0 }));
  }
  if (!existing.length) return { toUpload: files, skipped: [] };

  const existNormList = existing.map((item) => ({
    ...item,
    norm: normalizeRelPathForDedup(item.filename),
  }));
  const bySize = new Map();
  for (const item of existNormList) {
    if (item.file_size > 0) {
      if (!bySize.has(item.file_size)) bySize.set(item.file_size, []);
      bySize.get(item.file_size).push(item);
    }
  }
  const serverShaCache = new Map();
  const toUpload = [];
  const skipped = [];

  for (const file of files) {
    const relName = file.webkitRelativePath || file.name;
    const newNorm = normalizeRelPathForDedup(relName);

    // Layer 1: Exact path or mutual folder+file suffix match
    let isDup = existNormList.some((ex) => isPathSuffixDuplicate(newNorm, ex.norm));

    // Layer 2: Content fingerprint (file size + SHA-256) fallback for renamed folders or prior single-file imports
    if (!isDup && file.size > 0 && bySize.has(file.size)) {
      const candidates = bySize.get(file.size);
      const localSha = await computeBrowserFileSha256(file);
      if (localSha) {
        for (const cand of candidates) {
          let srvSha = serverShaCache.get(cand.id);
          if (srvSha === undefined) {
            try {
              const r = await api(`/api/documents/${encodeURIComponent(cand.id)}/sha256`);
              srvSha = r.sha256 || "";
            } catch (_) {
              srvSha = "";
            }
            serverShaCache.set(cand.id, srvSha);
          }
          if (srvSha && srvSha === localSha) {
            isDup = true;
            break;
          }
        }
      }
    }

    if (isDup) skipped.push(file);
    else toUpload.push(file);
  }
  return { toUpload, skipped };
}

async function readJpegExifOrientation(file) {
  if (!file || !/\.jpe?g$/i.test(file.name || "") && file.type !== "image/jpeg") return 1;
  try {
    const slice = await file.slice(0, 65536).arrayBuffer();
    const view = new DataView(slice);
    if (view.byteLength < 12 || view.getUint16(0, false) !== 0xffd8) return 1;
    let offset = 2;
    while (offset + 4 < view.byteLength) {
      const marker = view.getUint16(offset, false);
      offset += 2;
      if (marker === 0xffe1) {
        if (offset + 8 > view.byteLength || view.getUint32(offset + 2, false) !== 0x45786966) return 1;
        const tiffStart = offset + 8;
        const little = view.getUint16(tiffStart, false) === 0x4949;
        const ifdOffset = view.getUint32(tiffStart + 4, little);
        const dirStart = tiffStart + ifdOffset;
        if (dirStart + 2 > view.byteLength) return 1;
        const entries = view.getUint16(dirStart, little);
        for (let i = 0; i < entries; i++) {
          const entryOff = dirStart + 2 + i * 12;
          if (entryOff + 10 > view.byteLength) break;
          if (view.getUint16(entryOff, little) === 0x0112) {
            return view.getUint16(entryOff + 8, little) || 1;
          }
        }
        return 1;
      } else if ((marker & 0xff00) !== 0xff00) {
        break;
      } else {
        const len = view.getUint16(offset, false);
        if (len < 2) break;
        offset += len;
      }
    }
  } catch (_) {}
  return 1;
}

async function normalizeImageExifIfNeeded(file) {
  const orient = await readJpegExifOrientation(file);
  if (!orient || orient <= 1) return file;
  try {
    const bmp = typeof createImageBitmap === "function" ? await createImageBitmap(file) : null;
    if (!bmp) return file;
    const c = document.createElement("canvas");
    c.width = bmp.width;
    c.height = bmp.height;
    const ctx = c.getContext("2d");
    ctx.drawImage(bmp, 0, 0);
    if (typeof bmp.close === "function") bmp.close();
    const blob = await new Promise((resolve) => c.toBlob(resolve, "image/jpeg", 0.94));
    if (!blob) return file;
    const fixed = new File([blob], file.name, { type: "image/jpeg", lastModified: file.lastModified });
    if (file.webkitRelativePath) {
      try { Object.defineProperty(fixed, "webkitRelativePath", { value: file.webkitRelativePath }); } catch (_) {}
    }
    return fixed;
  } catch (_) {
    return file;
  }
}

async function uploadSingleFileSilent(file) {
  const relName = file.webkitRelativePath || file.name;
  const uploadBlob = await normalizeImageExifIfNeeded(file);
  const params = new URLSearchParams({
    project_id: state.currentProjectId || "",
    title: file.name.replace(/\.[^.]+$/, ""),
    filename: relName,
    source_citation: relName,
    mime_type: file.type || "application/octet-stream",
    doc_type: $("#docTypeSelect").value || "handwritten",
    source_lang: $("#sourceLangSelect").value || "自动识别",
    target_lang: $("#targetLangSelect").value || "简体中文",
  });
  let res;
  try {
    res = await fetch(`/api/documents/upload-raw?${params.toString()}`, {
      method: "POST",
      headers: { "Content-Type": file.type || "application/octet-stream" },
      body: uploadBlob,
    });
  } catch (_) {
    setServiceUI(false);
    throw new Error("无法连接本地服务，请双击「启动_厦大专用版.bat」重新启动后刷新页面。");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `上传失败 (${res.status})`);
  return data;
}

async function handleFilesUpload(fileList, isFolder = false) {
  const valid = Array.from(fileList || [])
    .filter((f) => /\.(png|jpe?g|webp|gif|bmp|pdf|txt|md)$/i.test(f.name) && !f.name.startsWith("."))
    .sort((a, b) => (a.webkitRelativePath || a.name).localeCompare(b.webkitRelativePath || b.name, undefined, { numeric: true }));
  if (!valid.length) return toast("未找到支持的图片、PDF 或文本文件", "error");

  showLoading(valid.length > 1 ? `正在查重检测 ${valid.length} 份档案...` : `正在检查并导入「${valid[0].name}」...`);
  let toUpload = valid;
  let skipped = [];
  try {
    const dedup = await filterDuplicateFilesForCurrentProject(valid);
    toUpload = dedup.toUpload;
    skipped = dedup.skipped;
  } catch (_) {}

  if (!toUpload.length) {
    hideLoading();
    return toast(
      valid.length === 1
        ? `「${valid[0].name}」已存在于当前项目中，未重复导入。`
        : `所选的 ${valid.length} 份文件均已存在于当前项目中，未重复导入。`,
      "info"
    );
  }

  if (toUpload.length === 1 && !isFolder) {
    $("#loadingText").textContent = `正在导入「${toUpload[0].name}」...`;
    try {
      const data = await uploadSingleFileSilent(toUpload[0]);
      await loadDocuments(data.document.id);
      const skipNote = skipped.length ? `（已自动跳过 ${skipped.length} 份重复文件）` : "";
      toast(`已导入「${toUpload[0].name}」${skipNote}，点击「✨ 一键识别并对照翻译」即可处理`, "success");
    } catch (e) { toast(e.message, "error"); } finally { hideLoading(); }
    return;
  }

  let okCount = 0;
  let firstDocId = null;
  try {
    for (let i = 0; i < toUpload.length; i++) {
      const szMb = toUpload[i].size > 10 * 1024 * 1024 ? `（${(toUpload[i].size / (1024 * 1024)).toFixed(0)} MB）` : "";
      $("#loadingText").textContent = `正在导入 (${i + 1}/${toUpload.length})：${toUpload[i].name}${szMb}`;
      const res = await uploadSingleFileSilent(toUpload[i]);
      if (!firstDocId) firstDocId = res.document.id;
      okCount++;
    }
    await loadDocuments(firstDocId);
    const skipNote = skipped.length ? `，自动跳过 ${skipped.length} 份已导入的重复文件` : "";
    toast(`已成功导入 ${okCount} 份新档案${skipNote}！已为你打开批量防限流队列面板。`, "success");
    openBatchModal(isFolder && getDocFolderName(state.currentDoc) ? "current_folder" : "unprocessed");
  } catch (e) {
    toast(`批量导入中断：${e.message}`, "error");
  } finally {
    hideLoading();
  }
}

function appendBatchLog(msg) {
  const log = $("#batchLog");
  const line = document.createElement("div");
  line.textContent = `[${new Date().toLocaleTimeString()}] ${msg}`;
  log.appendChild(line);
  log.scrollTop = log.scrollHeight;
}

function setBatchScope(scope) {
  const curFolder = getDocFolderName(state.currentDoc);
  let target = scope || "current_doc";
  if (target === "current_folder" && !curFolder) target = state.currentDoc ? "current_doc" : "unprocessed";
  if ($("#batchScopeSelect")) $("#batchScopeSelect").value = target;
  $$("#batchScopeGrid .batch-scope-btn").forEach((b) => b.classList.toggle("active", b.dataset.scope === target));
  updateBatchModalModeUI();
}

function renderBatchMineruModelOptions(pid) {
  const modSel = $("#batchMineruModelSelect");
  if (!modSel) return;
  const prov = state.providers.find((p) => p.id === pid);
  const models = (prov && prov.models && prov.models.length)
    ? prov.models
    : (pid === "mineru_local" ? [{ id: "auto", name: "自动选档" }] : [{ id: "vlm", name: "MinerU VLM" }]);
  const curOcrMatch = (state.settings.ocr_provider_id === pid) ? (state.settings.ocr_model_id || "") : "";
  const preferred = curOcrMatch || (models.find((m) => m.verified) || models[0]).id;
  modSel.innerHTML = models
    .map((m) => `<option value="${escapeHtml(m.id)}" ${m.id === preferred ? "selected" : ""}>${escapeHtml(m.id)}</option>`)
    .join("");
}

function renderBatchMineruChannels() {
  const wrap = $("#mineruChannelWrap");
  const chSel = $("#batchMineruChannelSelect");
  if (!wrap || !chSel) return;
  const mode = ($("#pdfBatchModeSelect") && $("#pdfBatchModeSelect").value) || "vlm_pages";
  const show = mode === "async_clean_mineru" || mode === "async_clean";
  wrap.classList.toggle("hidden", !show);
  if (!show) return;
  const mineruProvs = state.providers.filter((p) => p.api_type === "mineru");
  if (!mineruProvs.length) return;
  const prevVal = chSel.value;
  const ocrPid = state.settings.ocr_provider_id || "";
  const chosen = mineruProvs.find((p) => p.id === prevVal)
    || mineruProvs.find((p) => p.id === ocrPid && isProviderReady(p))
    || mineruProvs.find((p) => p.id === "mineru_local" && isProviderReady(p))
    || mineruProvs.find((p) => isProviderReady(p))
    || mineruProvs[0];
  chSel.innerHTML = mineruProvs
    .map((p) => {
      const readyTag = isProviderReady(p) ? "已就绪" : "未配置";
      return `<option value="${escapeHtml(p.id)}" ${p.id === chosen.id ? "selected" : ""}>${escapeHtml(p.name)}（${readyTag}）</option>`;
    })
    .join("");
  renderBatchMineruModelOptions(chosen.id);
}

function renderBatchPaddleModelOptions(pid) {
  const mSel = $("#batchPaddleModelSelect");
  if (!mSel) return;
  const prov = state.providers.find((p) => p.id === pid);
  const models = (prov && prov.models && prov.models.length)
    ? prov.models
    : [{ id: "PaddleOCR-VL", name: "PaddleOCR-VL" }, { id: "PP-StructureV3", name: "PP-StructureV3" }];
  const prevVal = mSel.value;
  mSel.innerHTML = models
    .map((m) => `<option value="${escapeHtml(m.id)}" ${m.id === prevVal ? "selected" : ""}>${escapeHtml(m.name || m.id)}</option>`)
    .join("");
}

function renderBatchPaddleChannels() {
  const wrap = $("#paddleChannelWrap");
  const chSel = $("#batchPaddleChannelSelect");
  if (!wrap || !chSel) return;
  const mode = ($("#pdfBatchModeSelect") && $("#pdfBatchModeSelect").value) || "vlm_pages";
  const show = mode === "async_clean_paddle";
  wrap.classList.toggle("hidden", !show);
  if (!show) return;
  const pProvs = state.providers.filter((p) => p.api_type === "paddleocr");
  if (!pProvs.length) return;
  const prevVal = chSel.value;
  const chosen = pProvs.find((p) => p.id === prevVal)
    || pProvs.find((p) => p.id === "paddleocr_local" && isProviderReady(p))
    || pProvs.find((p) => isProviderReady(p))
    || pProvs[0];
  chSel.innerHTML = pProvs
    .map((p) => {
      const readyTag = isProviderReady(p) ? "已就绪" : "未配置";
      return `<option value="${escapeHtml(p.id)}" ${p.id === chosen.id ? "selected" : ""}>${escapeHtml(p.name)}（${readyTag}）</option>`;
    })
    .join("");
  renderBatchPaddleModelOptions(chosen.id);
}

function updateBatchModalModeUI() {
  const curFolder = getDocFolderName(state.currentDoc);
  const folderBtn = $("#btnScopeFolder");
  if (folderBtn) {
    folderBtn.disabled = !curFolder;
    folderBtn.title = curFolder
      ? `处理当前文件夹「${curFolder}」内的未处理文件`
      : "当前打开的文献不属于任何文件夹";
    if (!curFolder && $("#batchScopeSelect") && $("#batchScopeSelect").value === "current_folder") {
      $("#batchScopeSelect").value = state.currentDoc ? "current_doc" : "unprocessed";
      $$("#batchScopeGrid .batch-scope-btn").forEach((b) => b.classList.toggle("active", b.dataset.scope === $("#batchScopeSelect").value));
    }
  }
  renderBatchMineruChannels();
  renderBatchPaddleChannels();
  const modeVal = $("#pdfBatchModeSelect") ? $("#pdfBatchModeSelect").value : "vlm_pages";
  const rangeWrap = $("#batchPageRangeWrap");
  if (rangeWrap) rangeWrap.classList.toggle("hidden", modeVal !== "translate_range");
  const autoWrap = $("#batchAutoTransWrap");
  if (autoWrap) autoWrap.classList.toggle("hidden", modeVal === "translate_range");
}

function parsePageRangeSpec(spec) {
  const s = (spec || "").trim();
  if (!s) return null;
  const set = new Set();
  const parts = s.replace(/，/g, ",").replace(/[—–~至到]/g, "-").split(",");
  for (const raw of parts) {
    const p = raw.trim();
    if (!p) continue;
    const m = p.match(/^(\d+)\s*-\s*(\d+)$/);
    if (m) {
      let a = parseInt(m[1], 10);
      let b = parseInt(m[2], 10);
      if (a > b) [a, b] = [b, a];
      for (let k = a; k <= b && k <= a + 2000; k++) set.add(k);
    } else if (/^\d+$/.test(p)) {
      set.add(parseInt(p, 10));
    }
  }
  return set.size ? set : null;
}

function openBatchModal(defaultScope) {
  if (batchCtrl.running) {
    reopenBatchModal();
    return;
  }
  const curFolder = getDocFolderName(state.currentDoc);
  let initial = defaultScope || (state.currentDoc ? "current_doc" : "unprocessed");
  if (initial === "current_folder" && !curFolder) initial = "unprocessed";
  setBatchScope(initial);
  $("#batchModal").classList.remove("hidden");
}

async function extractPdfTextLayerPages(pdfDoc) {
  const pages = [];
  let totalChars = 0;
  for (let p = 1; p <= pdfDoc.numPages; p++) {
    const page = await pdfDoc.getPage(p);
    const tc = await page.getTextContent();
    const lines = [];
    let curLine = [];
    let lastY = null;
    for (const item of tc.items || []) {
      const s = item.str || "";
      const y = item.transform ? Math.round(item.transform[5]) : lastY;
      if (lastY !== null && Math.abs(y - lastY) > 6) {
        lines.push(curLine.join("").trim());
        curLine = [];
      }
      curLine.push(s);
      if (item.hasEOL) {
        lines.push(curLine.join("").trim());
        curLine = [];
      }
      lastY = y;
    }
    if (curLine.length) lines.push(curLine.join("").trim());
    const pageText = lines.filter((l) => l.length > 0).join("\n").trim();
    totalChars += pageText.length;
    if (pageText) pages.push({ pdf_page: p, original: pageText });
  }
  return { pages, totalChars };
}

async function runRateLimitedTranslationForDoc(docId, delaySec, pauseEvery, pauseSec, langOpts = {}, pageRangeSet = null, forceRetranslate = false) {
  const fresh = await api(`/api/documents/${encodeURIComponent(docId)}`);
  const doc = fresh.document;
  const segs = (doc && doc.segments) || [];
  const pending = segs
    .map((s, idx) => ({ s, idx, pageNum: getSegPdfPage(s) || (idx + 1) }))
    .filter(({ s, pageNum }) => {
      if (!(s.original || "").trim()) return false;
      if (pageRangeSet && !pageRangeSet.has(pageNum)) return false;
      if (!forceRetranslate && (s.translation || "").trim()) return false;
      return true;
    });
  if (!pending.length) {
    appendBatchLog("ℹ️ 所有页面均已有译文，无需重复翻译。");
    return;
  }
  appendBatchLog(`🌐 启动防限流逐页精译：共 ${pending.length} 页待译（自动附带上页尾句衔接与术语表）...`);
  let done = 0;
  for (let i = 0; i < pending.length; i++) {
    if (batchCtrl.stopped) break;
    while (batchCtrl.paused && !batchCtrl.stopped) {
      setBatchProgress(null, "⏸ 队列已暂停...");
      await new Promise((r) => setTimeout(r, 300));
    }
    if (batchCtrl.stopped) break;
    const { s, idx } = pending[i];
    const label = getSegLabel(s, idx);
    setBatchProgress(null, `正在精译 (${i + 1}/${pending.length})：${label}`);
    try {
      await batchApi("/api/ai/translate", {
        method: "POST",
        body: JSON.stringify({
          document_id: docId,
          segment_index: idx,
          source_lang: langOpts.source_lang || $("#sourceLangSelect").value,
          target_lang: langOpts.target_lang || $("#targetLangSelect").value,
          style: langOpts.style || $("#transStyleSelect").value,
          deep_polish: true,
        }),
      });
      done++;
      appendBatchLog(`✅ 精译完成：${label}`);
    } catch (err) {
      if (batchCtrl.stopped || (err && err.name === "AbortError")) {
        appendBatchLog(`⏹ 已中断当前精译请求（${label}）。`);
        break;
      }
      appendBatchLog(`❌ 精译失败（${label}）：${err.message}`);
    }
    setBatchProgress(Math.round(((i + 1) / pending.length) * 100));
    if (i + 1 < pending.length && !batchCtrl.stopped) {
      if ((i + 1) % pauseEvery === 0 && pauseSec > 0) {
        appendBatchLog(`🛡️ 已连续精译 ${pauseEvery} 页，自动防限流休息 ${pauseSec} 秒...`);
        await sleepWithCountdown(pauseSec, "🛡️ 防限流冷却休息中");
      } else if (delaySec > 0) {
        await sleepWithCountdown(delaySec, "⏳ 页间安全间隔中");
      }
    }
  }
  setBatchProgress(100, `🎉 逐页精译完成：共成功 ${done}/${pending.length} 页！`);
}

async function sleepWithCountdown(seconds, reasonText) {
  for (let s = seconds; s > 0; s--) {
    if (batchCtrl.stopped) return;
    while (batchCtrl.paused && !batchCtrl.stopped) {
      setBatchProgress(null, "⏸ 队列已暂停，点击「继续」恢复...");
      await new Promise((r) => setTimeout(r, 300));
    }
    if (batchCtrl.stopped) return;
    setBatchProgress(null, `${reasonText}（剩余 ${s} 秒）...`);
    await new Promise((r) => setTimeout(r, 1000));
  }
}

async function renderImageUrlToOptimizedB64(url, docTypeOverride = null) {
  const { maxDim, quality } = getOcrImageCompressionParams(docTypeOverride);
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      let w = img.naturalWidth, h = img.naturalHeight;
      if (Math.max(w, h) > maxDim) { const r = maxDim / Math.max(w, h); w = Math.round(w * r); h = Math.round(h * r); }
      const c = document.createElement("canvas"); c.width = w; c.height = h;
      const ctx = c.getContext("2d");
      if (state.viewer.highContrast) ctx.filter = "contrast(1.45) brightness(1.05) grayscale(0.4)";
      ctx.drawImage(img, 0, 0, w, h);
      resolve({ b64: c.toDataURL("image/jpeg", quality).split(",")[1], mime: "image/jpeg" });
    };
    img.onerror = () => reject(new Error("图像加载失败"));
    img.src = url;
  });
}

async function renderPdfUrlPageToB64(pdfDoc, pageNum, docTypeOverride = null) {
  const { maxDim, quality, pdfScale } = getOcrImageCompressionParams(docTypeOverride);
  const page = await pdfDoc.getPage(pageNum);
  const vp = page.getViewport({ scale: pdfScale });
  const c = document.createElement("canvas"); c.width = vp.width; c.height = vp.height;
  await page.render({ canvasContext: c.getContext("2d"), viewport: vp }).promise;
  if (Math.max(c.width, c.height) > maxDim) {
    const ratio = maxDim / Math.max(c.width, c.height);
    const out = document.createElement("canvas");
    out.width = Math.round(c.width * ratio);
    out.height = Math.round(c.height * ratio);
    out.getContext("2d").drawImage(c, 0, 0, out.width, out.height);
    return { b64: out.toDataURL("image/jpeg", quality).split(",")[1], mime: "image/jpeg" };
  }
  return { b64: c.toDataURL("image/jpeg", quality).split(",")[1], mime: "image/jpeg" };
}

async function runBatchQueue() {
  if (batchCtrl.running) return;
  const scope = $("#batchScopeSelect").value || "current_doc";
  const pdfMode = $("#pdfBatchModeSelect") ? $("#pdfBatchModeSelect").value : "vlm_pages";
  const autoTranslate = $("#batchAutoTranslateAfterClean") ? $("#batchAutoTranslateAfterClean").checked : false;
  const delaySec = Math.max(0, parseInt($("#batchDelaySec").value || "3", 10));
  const pauseEvery = Math.max(1, parseInt($("#batchPauseEvery").value || "5", 10));
  const pauseSec = Math.max(0, parseInt($("#batchPauseSec").value || "15", 10));

  // Snapshot target context upfront so user can freely switch/read other docs while batch runs in background
  const batchProjectId = state.currentProjectId;
  const batchDoc = state.currentDoc ? { ...state.currentDoc } : null;
  const batchDocId = batchDoc ? batchDoc.id : null;
  const batchPdfDoc = state.viewer.pdfDoc;
  const batchPdfTotal = Math.max(1, Number(state.viewer.pdfTotal) || 1);
  const batchLangOpts = {
    doc_type: $("#docTypeSelect").value,
    source_lang: $("#sourceLangSelect").value,
    target_lang: $("#targetLangSelect").value,
    style: $("#transStyleSelect").value,
  };

  let targetDocs = [];
  if (scope === "current_doc" || scope === "current_pdf") {
    if (!batchDoc || !batchDoc.has_file) return toast("当前未打开包含原件的文献", "error");
    targetDocs = [batchDoc];
  } else if (scope === "current_folder") {
    const curFolder = getDocFolderName(batchDoc);
    if (!curFolder) return toast("当前文献不属于任何文件夹", "error");
    targetDocs = state.documents
      .filter((d) => d.has_file && getDocFolderName(d) === curFolder && !isDocProcessed(d))
      .map((d) => ({ ...d }));
    if (!targetDocs.length) return toast(`文件夹「${curFolder}」内的文件均已处理；如需重跑请选择「本项目全部」`, "info");
  } else if (scope === "all_docs") {
    targetDocs = state.documents.filter((d) => d.has_file).map((d) => ({ ...d }));
  } else {
    targetDocs = state.documents.filter((d) => d.has_file && !isDocProcessed(d)).map((d) => ({ ...d }));
  }
  if (!targetDocs.length) return toast("没有符合条件的待处理档案", "error");

  const isPdfDoc = (d) => Boolean((d.mime_type || "").includes("pdf") || (d.filename || "").toLowerCase().endsWith(".pdf"));
  const isAsyncClean = pdfMode === "async_clean" || pdfMode === "async_clean_mineru" || pdfMode === "async_clean_paddle";

  batchCtrl.running = true; batchCtrl.paused = false; batchCtrl.stopped = false; batchCtrl.minimized = false;
  if ($("#batchDonePopup")) $("#batchDonePopup").classList.add("hidden");
  $("#batchLog").innerHTML = "";
  setBatchProgress(5, "正在启动批量处理队列...");
  $("#btnStartBatch").classList.add("hidden");
  $("#btnPauseBatch").classList.remove("hidden");
  $("#btnStopBatch").classList.remove("hidden");
  if ($("#btnMinimizeBatch")) $("#btnMinimizeBatch").classList.remove("hidden");

  if (pdfMode === "translate_range") {
    const rangeStr = ($("#batchPageRangeInput") && $("#batchPageRangeInput").value || "").trim();
    const rangeSet = parsePageRangeSpec(rangeStr);
    try {
      for (const td of targetDocs) {
        if (batchCtrl.stopped) break;
        appendBatchLog(`📘 指定页码精译：${td.title}${rangeStr ? `（范围：${rangeStr}）` : "（全部未译页）"}`);
        await runRateLimitedTranslationForDoc(td.id, delaySec, pauseEvery, pauseSec, batchLangOpts, rangeSet, Boolean(rangeSet));
      }
      await refreshAfterBatchSilently(batchProjectId, batchDocId);
      const doneMsg = batchCtrl.stopped ? "已终止指定页码精译队列。" : `指定页码精译完成（${targetDocs.length} 份文献）。`;
      setBatchProgress(100, doneMsg);
      if (batchCtrl.minimized) {
        showBatchDonePopup({ ok: true, title: "指定页码精译已完成", message: doneMsg, projectId: batchProjectId, docId: batchDocId });
      }
    } catch (e) {
      appendBatchLog(`❌ 精译队列出错：${e.message}`);
      toast(e.message, "error");
    } finally {
      batchCtrl.running = false; batchCtrl.paused = false; batchCtrl.stopped = false;
      $("#btnStartBatch").classList.remove("hidden");
      $("#btnPauseBatch").classList.add("hidden");
      $("#btnStopBatch").classList.add("hidden");
      if ($("#btnMinimizeBatch")) $("#btnMinimizeBatch").classList.add("hidden");
      if ($("#batchMiniPill")) $("#batchMiniPill").classList.add("hidden");
    }
    return;
  }

  let donePopupInfo = null;
  try {
    if (pdfMode === "pdf_text_layer") {
      let totalExtracted = 0;
      let processedDocs = 0;
      for (let di = 0; di < targetDocs.length; di++) {
        if (batchCtrl.stopped) break;
        const doc = targetDocs[di];
        if (!isPdfDoc(doc)) {
          appendBatchLog(`⏭️ 跳过非 PDF 文件（原生文字层仅适用于电子版 PDF）：${doc.title}`);
          continue;
        }
        setBatchProgress(Math.round((di / targetDocs.length) * 100), `⚡ 正在本地提取「${doc.title}」原生文字层...`, `⚡ 提取文字层 · ${doc.title}`);
        let pDoc = (doc.id === batchDocId && batchPdfDoc) ? batchPdfDoc : null;
        if (!pDoc) {
          const pdfReady = await waitForPdfJs(5000);
          if (!pdfReady || !window.pdfjsLib) { appendBatchLog(`⚠️ 跳过 PDF（未加载 PDF.js）：${doc.title}`); continue; }
          pDoc = await openPdfDocumentSafe(`/api/documents/${encodeURIComponent(doc.id)}/file`);
        }
        appendBatchLog(`开始本地读取「${doc.title}」原生文字层（共 ${pDoc.numPages} 页）...`);
        const { pages, totalChars } = await extractPdfTextLayerPages(pDoc);
        if (!pages.length || totalChars < 30) {
          appendBatchLog(`⚠️ 「${doc.title}」未检测到有效文字层，可能是纯扫描图片版，建议改选「MinerU 整本清洗」或「逐页视觉模型」。`);
          continue;
        }
        await api(`/api/documents/${encodeURIComponent(doc.id)}/import-pages`, {
          method: "POST",
          body: JSON.stringify({ pages, overwrite: scope === "all_docs" }),
        });
        totalExtracted += pages.length;
        processedDocs++;
        appendBatchLog(`✅ 「${doc.title}」本地秒提成功：共提取 ${pages.length} 页干净原文（约 ${totalChars} 字符）并按页入库！`);
        if (autoTranslate && !batchCtrl.stopped) {
          await runRateLimitedTranslationForDoc(doc.id, delaySec, pauseEvery, pauseSec, batchLangOpts);
        }
        setBatchProgress(Math.round(((di + 1) / targetDocs.length) * 100));
      }
      setBatchProgress(batchCtrl.stopped ? null : 100, totalExtracted ? `🎉 原生文字层提取完成：共入库 ${totalExtracted} 页原文！` : "⚠️ 未提取到有效原生文字层。");
      await refreshAfterBatchSilently(batchProjectId, targetDocs.length === 1 ? targetDocs[0].id : batchDocId);
      donePopupInfo = {
        ok: totalExtracted > 0 && !batchCtrl.stopped,
        title: batchCtrl.stopped ? "⏹ 批量处理已停止" : (totalExtracted ? "✅ 批量处理已完成" : "⚠️ 未检测到文字层"),
        message: totalExtracted
          ? `共处理 ${processedDocs} 份 PDF，入库 ${totalExtracted} 页干净原文${autoTranslate ? "并完成精译" : ""}。`
          : "所选文献未检测到可用原生文字层，建议改选 MinerU 整本清洗或逐页视觉模型。",
        projectId: batchProjectId,
        docId: targetDocs[0] ? targetDocs[0].id : batchDocId,
      };
    } else if (isAsyncClean) {
      const chosenEngine = pdfMode === "async_clean_paddle" ? "paddleocr" : "mineru";
      const selectedChannelPid = chosenEngine === "mineru"
        ? ($("#batchMineruChannelSelect") ? $("#batchMineruChannelSelect").value : "")
        : ($("#batchPaddleChannelSelect") ? $("#batchPaddleChannelSelect").value : "");
      const engProv = (selectedChannelPid && state.providers.find((p) => p.id === selectedChannelPid))
        || state.providers.find((p) => p.id === chosenEngine || p.api_type === chosenEngine);
      const chosenProviderId = (engProv && engProv.id) || chosenEngine;
      const selectedChannelMid = chosenEngine === "mineru"
        ? ($("#batchMineruModelSelect") ? $("#batchMineruModelSelect").value : "")
        : ($("#batchPaddleModelSelect") ? $("#batchPaddleModelSelect").value : "");
      const chosenModelId = selectedChannelMid || (engProv && engProv.models && engProv.models[0] && engProv.models[0].id) || (chosenEngine === "paddleocr" ? "PaddleOCR-VL-1.6" : "auto");
      const isLocalMineru = chosenEngine === "mineru" && engProv && engProv.base_url && !engProv.base_url.toLowerCase().includes("mineru.net");
      const isLocalPaddle = chosenEngine === "paddleocr" && engProv && engProv.base_url && !engProv.base_url.toLowerCase().includes("aistudio-app.com") && !engProv.base_url.toLowerCase().includes("/ocr/jobs");
      const engineLabel = chosenEngine === "paddleocr"
        ? (isLocalPaddle ? `本地/局域网 飞桨 (${chosenModelId})` : `云端 飞桨 PaddleOCR (${chosenModelId})`)
        : (isLocalMineru ? `本地/局域网 MinerU (${chosenModelId})` : `云端 MinerU API (${chosenModelId})`);
      const batchSize = chosenEngine === "paddleocr" ? (isLocalPaddle ? 10 : 100) : 80;
      const testFirst10 = Boolean($("#batchTestFirst10") && $("#batchTestFirst10").checked);
      let totalCleaned = 0;
      let doneDocs = 0;
      let imgCounter = 0;
      for (let di = 0; di < targetDocs.length; di++) {
        if (batchCtrl.stopped) break;
        while (batchCtrl.paused && !batchCtrl.stopped) {
          setBatchProgress(null, "⏸ 队列已暂停...");
          await new Promise((r) => setTimeout(r, 300));
        }
        if (batchCtrl.stopped) break;
        const doc = targetDocs[di];
        const docPrefix = targetDocs.length > 1 ? `[${di + 1}/${targetDocs.length}] ${doc.title}` : doc.title;
        if (isPdfDoc(doc)) {
          let totalPages = 1;
          if (doc.id === batchDocId && batchPdfDoc) {
            totalPages = batchPdfTotal;
          } else {
            try {
              const pdfReady = await waitForPdfJs(5000);
              if (pdfReady && window.pdfjsLib) {
                const pDoc = await openPdfDocumentSafe(`/api/documents/${encodeURIComponent(doc.id)}/file`);
                totalPages = Math.max(1, Number(pDoc.numPages) || 1);
              }
            } catch (_) {}
          }
          const batches = [];
          for (let s = 1; s <= totalPages; s += batchSize) {
            batches.push({ start: s, end: Math.min(totalPages, s + batchSize - 1) });
          }
          if (batches.length > 1) {
            appendBatchLog(
              isLocalMineru
                ? `🖥️ 检测到本地 MinerU 服务：「${docPrefix}」共 ${totalPages} 页，按每批 ${batchSize} 页分段解析并即时入库...`
                : `📚 「${docPrefix}」共 ${totalPages} 页，已自动拆分为 ${batches.length} 批（每批最多 ${batchSize} 页，单批超时 15 分钟）...`
            );
          } else {
            appendBatchLog(`正在发送「${docPrefix}」（共 ${totalPages} 页）至 ${engineLabel} 执行清洗并按页入库...`);
          }
          let usedModelStr = engineLabel;
          let docPagesOk = 0;
          for (let bi = 0; bi < batches.length; bi++) {
            if (batchCtrl.stopped) break;
            while (batchCtrl.paused && !batchCtrl.stopped) {
              setBatchProgress(null, "⏸ 队列已暂停...");
              await new Promise((r) => setTimeout(r, 300));
            }
            if (batchCtrl.stopped) break;
            const b = batches[bi];
            const rangeLabel = `第 ${b.start}–${b.end} 页`;
            const batchPrefix = batches.length > 1 ? `第 ${bi + 1}/${batches.length} 批（${rangeLabel}）` : `${engineLabel}（共 ${totalPages} 页）`;
            setBatchProgress(null, `🧹 ${docPrefix} · ${batchPrefix} · 准备上传中...`, `⚡ ${doc.title} · ${batchPrefix}`);
            if (batches.length > 1) appendBatchLog(`▶ 开始 ${batchPrefix}...`);
            const jobKey = `clean_${Date.now()}_${di}_${bi}`;
            const payload = { document_id: doc.id, engine: chosenEngine, provider_id: chosenProviderId, model_id: chosenModelId, overwrite: scope === "all_docs" && bi === 0, job_key: jobKey };
            if (batches.length > 1) {
              payload.start_page = b.start;
              payload.end_page = b.end;
            }
            let lastLoggedStage = "";
            const pollTimer = setInterval(async () => {
              try {
                const r = await fetch(`/api/ai/clean-progress?job_key=${encodeURIComponent(jobKey)}`, { cache: "no-store" });
                if (!r.ok) return;
                const prog = await r.json();
                if (!prog || !prog.detail) return;
                const stagePct = Number(prog.pct || 0);
                let innerPct = 5;
                if (prog.stage === "upload") innerPct = Math.round(stagePct * 0.18);
                else if (prog.stage === "parse") innerPct = 18 + Math.round(stagePct * 0.52);
                else if (prog.stage === "download") innerPct = 70 + Math.round(stagePct * 0.28);
                else if (prog.stage === "done") innerPct = 100;
                const docFrac = (bi + innerPct / 100) / batches.length;
                const overallPct = Math.max(5, Math.round(((di + docFrac) / targetDocs.length) * (autoTranslate && targetDocs.length === 1 ? 35 : 100)));
                setBatchProgress(overallPct, `🧹 ${docPrefix} · ${prog.detail}`, `⚡ ${doc.title} · ${prog.detail}`);
                if (prog.stage && prog.stage !== lastLoggedStage && ["upload", "parse", "download"].includes(prog.stage)) {
                  lastLoggedStage = prog.stage;
                  appendBatchLog(`   ↳ ${batchPrefix}：${prog.detail}`);
                }
              } catch (_) {}
            }, 1000);
            let cleanRes;
            try {
              cleanRes = await batchApi("/api/ai/clean-pdf", { method: "POST", body: JSON.stringify(payload) });
            } finally {
              clearInterval(pollTimer);
            }
            const pCnt = Number(cleanRes.page_count || 0);
            totalCleaned += pCnt;
            docPagesOk += pCnt;
            if (cleanRes.used_model) usedModelStr = cleanRes.used_model;
            const overallDonePct = Math.max(10, Math.round(((di + (bi + 1) / batches.length) / targetDocs.length) * (autoTranslate && targetDocs.length === 1 ? 35 : 100)));
            setBatchProgress(overallDonePct);
            appendBatchLog(
              batches.length > 1
                ? `✅ ${batchPrefix} 完成，已入库 ${pCnt} 页`
                : `✅ 「${docPrefix}」清洗完成（${usedModelStr}），已入库 ${pCnt} 页！`
            );
            if (bi + 1 < batches.length && !batchCtrl.stopped && !isLocalMineru) {
              await sleepWithCountdown(Math.max(delaySec, 5), `🛡️ 批次间防限流间隔（已完成 ${bi + 1}/${batches.length} 批）`);
            }
          }
          if (docPagesOk > 0) doneDocs++;
          if (autoTranslate && !batchCtrl.stopped) {
            await runRateLimitedTranslationForDoc(doc.id, delaySec, pauseEvery, pauseSec, batchLangOpts);
          }
        } else {
          const srcLabel = doc.filename || doc.title;
          setBatchProgress(Math.round((di / targetDocs.length) * 100), `🧹 ${engineLabel} 正在识别 (${di + 1}/${targetDocs.length})：${srcLabel}`, `⚡ ${engineLabel} (${di + 1}/${targetDocs.length}) · ${doc.title}`);
          try {
            const imgData = await renderImageUrlToOptimizedB64(`/api/documents/${encodeURIComponent(doc.id)}/file`, doc.doc_type || batchLangOpts.doc_type);
            await batchApi("/api/ai/ocr", {
              method: "POST",
              body: JSON.stringify({
                document_id: doc.id,
                provider_id: chosenProviderId,
                model_id: chosenModelId,
                image_b64: imgData.b64,
                image_mime: imgData.mime,
                doc_type: batchLangOpts.doc_type,
                source_lang: batchLangOpts.source_lang,
                target_lang: batchLangOpts.target_lang,
                style: batchLangOpts.style,
                include_translation: autoTranslate,
                append: false,
                pdf_page: null,
                source_ref: srcLabel,
              }),
            });
            totalCleaned++;
            doneDocs++;
            imgCounter++;
            appendBatchLog(`✅ ${engineLabel} 完成${autoTranslate ? "（含精译）" : "（仅存原文）"}：${srcLabel}`);
          } catch (err) {
            appendBatchLog(`❌ 失败（${srcLabel}）：${err.message}`);
          }
          setBatchProgress(Math.round(((di + 1) / targetDocs.length) * 100));
          if (di + 1 < targetDocs.length && !batchCtrl.stopped && !isLocalMineru) {
            if (imgCounter > 0 && imgCounter % pauseEvery === 0 && pauseSec > 0) {
              appendBatchLog(`🛡️ 已连续处理 ${pauseEvery} 份，自动防限流休息 ${pauseSec} 秒...`);
              await sleepWithCountdown(pauseSec, "🛡️ 防限流冷却休息中");
            } else if (delaySec > 0) {
              await sleepWithCountdown(delaySec, "⏳ 文件间安全间隔中");
            }
          }
        }
      }
      const finalMsg = batchCtrl.stopped
        ? `⏹ 批量处理已停止（已入库 ${totalCleaned} 页/份）`
        : `🎉 批量清洗完成！共处理 ${doneDocs}/${targetDocs.length} 份档案，入库 ${totalCleaned} 页${autoTranslate ? "并完成精译" : "干净原文"}。`;
      setBatchProgress(batchCtrl.stopped ? null : 100, finalMsg);
      await refreshAfterBatchSilently(batchProjectId, targetDocs.length === 1 ? targetDocs[0].id : batchDocId);
      donePopupInfo = {
        ok: !batchCtrl.stopped,
        title: batchCtrl.stopped ? "⏹ 批量处理已停止" : "✅ 批量处理已完成",
        message: `共处理 ${doneDocs}/${targetDocs.length} 份档案，入库 ${totalCleaned} 页${autoTranslate ? "并完成精译" : "原文"}。`,
        projectId: batchProjectId,
        docId: targetDocs[0] ? targetDocs[0].id : batchDocId,
      };
    } else {
      const tasks = [];
      for (const doc of targetDocs) {
        const isPdf = isPdfDoc(doc);
        const url = `/api/documents/${encodeURIComponent(doc.id)}/file`;
        if (isPdf) {
          let pdfDoc = (doc.id === batchDocId && batchPdfDoc) ? batchPdfDoc : null;
          if (!pdfDoc) {
            const pdfReady = await waitForPdfJs(5000);
            if (!pdfReady || !window.pdfjsLib) { appendBatchLog(`⚠️ 跳过 PDF（未加载 PDF.js）：${doc.filename}`); continue; }
            pdfDoc = await openPdfDocumentSafe(url);
          }
          for (let p = 1; p <= pdfDoc.numPages; p++) {
            tasks.push({ doc, isPdf: true, pdfDoc, pageNum: p, totalPages: pdfDoc.numPages, url });
          }
        } else {
          tasks.push({ doc, isPdf: false, pageNum: 1, totalPages: 1, url });
        }
      }
      appendBatchLog(`队列已建立：共 ${tasks.length} 页/张（${autoTranslate ? "识别并同步精译" : "仅识别原文"}，间隔 ${delaySec}s，每 ${pauseEvery} 页冷却 ${pauseSec}s）。`);
      let done = 0, untranslated = 0;
      for (let i = 0; i < tasks.length; i++) {
        if (batchCtrl.stopped) break;
        while (batchCtrl.paused && !batchCtrl.stopped) {
          setBatchProgress(null, "⏸ 队列已暂停...");
          await new Promise((r) => setTimeout(r, 300));
        }
        if (batchCtrl.stopped) break;
        const t = tasks[i];
        const srcLabel = t.isPdf ? `${t.doc.filename || t.doc.title} · 第 ${t.pageNum}/${t.totalPages} 页` : (t.doc.filename || t.doc.title);
        setBatchProgress(null, `正在处理 (${i + 1}/${tasks.length})：${srcLabel}`, `⚡ 批量处理 (${i + 1}/${tasks.length}) · ${t.doc.title}`);
        try {
          const _batchDocType = (t.doc && t.doc.doc_type) || batchLangOpts.doc_type;
          const imgData = t.isPdf ? await renderPdfUrlPageToB64(t.pdfDoc, t.pageNum, _batchDocType) : await renderImageUrlToOptimizedB64(t.url, _batchDocType);
          const batchResult = await batchApi("/api/ai/ocr", {
            method: "POST",
            body: JSON.stringify({
              document_id: t.doc.id,
              image_b64: imgData.b64,
              image_mime: imgData.mime,
              doc_type: batchLangOpts.doc_type,
              source_lang: batchLangOpts.source_lang,
              target_lang: batchLangOpts.target_lang,
              style: batchLangOpts.style,
              include_translation: autoTranslate,
              append: t.isPdf && t.pageNum > 1,
              pdf_page: t.isPdf ? t.pageNum : null,
              source_ref: srcLabel,
            }),
          });
          done++;
          if (batchResult.warning) { untranslated++; appendBatchLog(`⚠️ ${batchResult.warning}`); }
          appendBatchLog(`✅ 完成：${srcLabel} · ${batchResult.used_model || ""}`);
        } catch (err) {
          if (batchCtrl.stopped || (err && err.name === "AbortError")) {
            appendBatchLog(`⏹ 已中断当前识别请求（${srcLabel}）。`);
            break;
          }
          appendBatchLog(`❌ 失败（${srcLabel}）：${err.message}`);
        }
        setBatchProgress(Math.round(((i + 1) / tasks.length) * 100));
        if (i + 1 < tasks.length && !batchCtrl.stopped) {
          if ((i + 1) % pauseEvery === 0 && pauseSec > 0) {
            appendBatchLog(`🛡️ 已连续处理 ${pauseEvery} 页，自动防限流休息 ${pauseSec} 秒...`);
            await sleepWithCountdown(pauseSec, "🛡️ 防限流冷却休息中");
          } else if (delaySec > 0) {
            await sleepWithCountdown(delaySec, "⏳ 页间安全间隔中");
          }
        }
      }
      const finalMsg = batchCtrl.stopped
        ? `⏹ 队列已手动终止（已完成 ${done}/${tasks.length} 页）`
        : `🎉 批量处理完成！共成功 ${done}/${tasks.length} 页${untranslated ? `（${untranslated} 页仅保存原文）` : (autoTranslate ? "（含对照译文）" : "（已存原文）")}。`;
      setBatchProgress(batchCtrl.stopped ? null : 100, finalMsg);
      await refreshAfterBatchSilently(batchProjectId, targetDocs.length === 1 ? targetDocs[0].id : batchDocId);
      donePopupInfo = {
        ok: !batchCtrl.stopped,
        title: batchCtrl.stopped ? "⏹ 批量队列已停止" : "✅ 批量处理已完成",
        message: `${untranslated ? `有 ${untranslated} 页未能翻译，已保存原文。` : ""}共成功处理 ${done}/${tasks.length} 页/份文献（${targetDocs.length === 1 ? `「${targetDocs[0].title}」` : `共 ${targetDocs.length} 份档案`}）。`,
        projectId: batchProjectId,
        docId: targetDocs[0] ? targetDocs[0].id : batchDocId,
      };
    }
  } catch (e) {
    if (batchCtrl.stopped || (e && e.name === "AbortError")) {
      appendBatchLog("⏹ 队列已立即终止，前序已完成的页/批次均已自动保存。");
      setBatchProgress(null, "⏹ 批量队列已手动终止");
      toast("批量队列已终止（已完成部分已自动保存）", "info");
      await refreshAfterBatchSilently(batchProjectId, targetDocs.length === 1 ? targetDocs[0].id : batchDocId);
      donePopupInfo = {
        ok: false,
        title: "⏹ 批量队列已停止",
        message: "已立即中断当前请求，前序已完成的页/批次均已保留。",
        projectId: batchProjectId,
        docId: targetDocs[0] ? targetDocs[0].id : batchDocId,
      };
    } else {
      appendBatchLog(`❌ 处理失败：${e.message}`);
      setBatchProgress(null, `❌ ${e.message}`);
      donePopupInfo = {
        ok: false,
        title: "❌ 批量处理出错",
        message: `处理中断：${e.message}`,
        projectId: batchProjectId,
        docId: targetDocs[0] ? targetDocs[0].id : batchDocId,
      };
    }
  } finally {
    const wasMinimized = batchCtrl.minimized || $("#batchModal").classList.contains("hidden");
    batchCtrl.running = false;
    batchCtrl.minimized = false;
    batchCtrl.abortController = null;
    if ($("#batchMiniPill")) $("#batchMiniPill").classList.add("hidden");
    if ($("#btnMinimizeBatch")) $("#btnMinimizeBatch").classList.add("hidden");
    $("#btnStartBatch").classList.remove("hidden");
    $("#btnPauseBatch").classList.add("hidden");
    const stopBtn = $("#btnStopBatch");
    if (stopBtn) {
      stopBtn.disabled = false;
      stopBtn.textContent = "终止队列";
      stopBtn.classList.add("hidden");
    }
    if (donePopupInfo && wasMinimized) {
      showBatchDonePopup(donePopupInfo);
    }
  }
}

function syncCompletedDocInList(updatedDoc) {
  if (!updatedDoc) return;
  const docIdx = state.documents.findIndex((d) => String(d.id) === String(updatedDoc.id));
  if (docIdx >= 0) state.documents[docIdx] = updatedDoc;
  renderDocSelect();
}

async function triggerOcr(includeTranslation, opts = {}) {
  if (!state.currentDoc) return toast("请先导入或选择文献", "error");
  if ((opts.providerId || state.settings.ocr_provider_id) === "minicpm" &&
      !canTranslateLocalOcr()) includeTranslation = false;
  const targetDocId = state.currentDoc.id;
  const targetDocTitle = state.currentDoc.title || state.currentDoc.filename || "当前文献";
  if ((state.currentDoc.segments || []).length) {
    await saveCurrentDocument(true);
  }
  const imgData = await captureOptimizedImageForOcr();
  if (!imgData && !state.currentDoc.has_file) {
    return toast("当前文献没有图像原件；若是纯文本请直接点「🌐 精译/重译」", "error");
  }
  const isPdfNow = state.viewer.isPdf;
  const pdfPageNow = state.viewer.pdfPage;
  const srcRef = isPdfNow
    ? `${state.currentDoc.filename || state.currentDoc.title} · 第 ${pdfPageNow}/${state.viewer.pdfTotal} 页`
    : (state.currentDoc.filename || state.currentDoc.title);
  const taskLabel = opts.providerId
    ? `换模型重识互校：${targetDocTitle}${isPdfNow ? ` (第${pdfPageNow}页)` : ""}`
    : (includeTranslation
      ? `识别并翻译：${targetDocTitle}${isPdfNow ? ` (第${pdfPageNow}页)` : ""}`
      : `识别原文：${targetDocTitle}${isPdfNow ? ` (第${pdfPageNow}页)` : ""}`);
  const taskId = beginAiTask(taskLabel, targetDocId);
  try {
    const payload = {
      document_id: targetDocId,
      image_b64: imgData ? imgData.b64 : null,
      image_mime: imgData ? imgData.mime : null,
      doc_type: $("#docTypeSelect").value,
      source_lang: $("#sourceLangSelect").value,
      target_lang: $("#targetLangSelect").value,
      style: $("#transStyleSelect").value,
      include_translation: includeTranslation,
      append: isPdfNow,
      pdf_page: isPdfNow ? pdfPageNow : null,
      source_ref: srcRef,
      prev_context: getCrossPagePrevContext(),
      source_prompt: ($("#docSourcePromptInput")?.value || state.currentDoc?.source_prompt || "").trim(),
    };
    if (opts.providerId) payload.provider_id = opts.providerId;
    if (opts.modelId) payload.model_id = opts.modelId;
    const data = await api("/api/ai/ocr", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (data.warning) toast(data.warning, "error", 9000);
    if (data.device_reason) toast(data.device_reason + "，本页已使用 CPU。", "info", 6000);
    syncCompletedDocInList(data.document);
    if (String(state.currentDocId) === String(targetDocId)) {
      state.currentDoc = data.document;
      state.activeSegIndex = typeof data.active_index === "number" ? data.active_index : Math.max(0, ((data.document && data.document.segments) || []).length - 1);
      renderCurrentDocument({ preserveViewer: true });
      const activeSeg = (state.currentDoc.segments || [])[state.activeSegIndex];
      const hasDiff = Boolean(activeSeg && (activeSeg.alt_ocr_text || "").trim() && (activeSeg.alt_ocr_text || "").trim() !== (activeSeg.original || "").trim());
      if (hasDiff && opts.autoOpenDiff) {
        renderSegments({ openDiff: true });
        toast(`换模型重识完成（${data.used_model || ""}），已自动展开「异文核校」供比对！`, "success");
      } else if (hasDiff) {
        toast(`处理完成（模型：${data.used_model || ""}），检测到与上一版存在异文，可点「异文核校」比对`, "success");
      } else {
        toast(`处理完成（模型：${data.used_model || ""}）`, "success");
      }
      if (!opts.providerId && typeof scheduleSilentNextPagePrefetch === "function") scheduleSilentNextPagePrefetch(1200);
    } else {
      toast(`《${targetDocTitle}》识别处理完成（已自动保存）`, "success");
    }
  } catch (e) {
    const prefix = String(state.currentDocId) === String(targetDocId) ? "" : `《${targetDocTitle}》`;
    toast(`${prefix}${e.message}`, "error");
  } finally {
    endAiTask(taskId);
  }
}

function getReadyOcrModelChoices() {
  const choices = [];
  const groups = getVerifiedModelGroups("ocr");
  for (const { provider: p, models } of groups) {
    for (const m of models) {
      choices.push({
        providerId: p.id,
        providerName: p.name,
        modelId: m.id,
        label: `${p.name} / ${m.id}`,
      });
    }
  }
  return choices;
}

function openReocrCompareModal() {
  if (!state.currentDoc) return toast("请先导入或选择文献", "error");
  const modal = $("#reocrModelModal");
  const sel = $("#reocrModelSelect");
  const hint = $("#reocrCurrentEngineHint");
  if (!modal || !sel) return;
  const choices = getReadyOcrModelChoices();
  if (!choices.length) {
    return toast("暂无已测通保存的识别模型，请先前往左侧「平台设置 → 模型服务」测试连接或勾选保存模型。", "error");
  }
  const curPid = (state.settings && state.settings.ocr_provider_id) || "";
  const curMid = (state.settings && state.settings.ocr_model_id) || "";
  const segs = (state.currentDoc && state.currentDoc.segments) || [];
  const activeSeg = segs[state.activeSegIndex];
  const prevEngine = (activeSeg && activeSeg.ocr_engine) ? activeSeg.ocr_engine : (curPid ? `${curPid} / ${curMid}` : "未记录");
  sel.innerHTML = choices.map((c) => {
    const isDefault = (c.providerId === curPid && c.modelId === curMid);
    const val = `${c.providerId}::${c.modelId}`;
    return `<option value="${escapeHtml(val)}">${escapeHtml(c.label)}${isDefault ? "（当前默认）" : ""}</option>`;
  }).join("");
  // Pre-select the first alternative model that differs from current default
  const altChoice = choices.find((c) => !(c.providerId === curPid && c.modelId === curMid));
  if (altChoice) sel.value = `${altChoice.providerId}::${altChoice.modelId}`;
  if (hint) hint.textContent = `本页当前识别来源：${prevEngine}`;
  modal.classList.remove("hidden");
}

async function triggerProofreadOcr() {
  if (!state.currentDoc) return toast("请先选择文献", "error");
  const targetDocId = state.currentDoc.id;
  const targetDocTitle = state.currentDoc.title || state.currentDoc.filename || "当前文献";
  const segs = collectSegmentsFromDOM();
  if (!segs.length) return toast("尚无初稿原文，请先执行识别", "error");
  const imgData = await captureOptimizedImageForOcr();
  if (!imgData && !state.currentDoc.has_file) return toast("缺少原件图像，无法视觉精校", "error");
  const isMulti = segs.length > 1;
  const activeIdx = Math.max(0, Math.min(state.activeSegIndex, segs.length - 1));
  const taskId = beginAiTask(`视觉二次精校：${targetDocTitle}`, targetDocId);
  try {
    const data = await api("/api/ai/proofread", {
      method: "POST",
      body: JSON.stringify({
        document_id: targetDocId,
        image_b64: imgData ? imgData.b64 : null,
        image_mime: imgData ? imgData.mime : null,
        segments: segs,
        segment_index: isMulti ? activeIdx : null,
        source_lang: $("#sourceLangSelect").value,
      }),
    });
    syncCompletedDocInList(data.document);
    if (String(state.currentDocId) === String(targetDocId)) {
      state.currentDoc = data.document;
      const updatedSeg = (state.currentDoc.segments || [])[activeIdx];
      const hasDiff = Boolean(updatedSeg && (updatedSeg.alt_ocr_text || "").trim() && (updatedSeg.alt_ocr_text || "").trim() !== (updatedSeg.original || "").trim());
      renderSegments({ openDiff: hasDiff });
      toast(
        hasDiff
          ? "视觉二次精校完成！已自动展开「异文核校」比对修正处，原有坐标骨架已保留。"
          : "视觉二次精校完成！未发现与原稿有明显字词差异。",
        "success"
      );
    } else {
      toast(`《${targetDocTitle}》视觉二次精校完成（已自动保存）`, "success");
    }
  } catch (e) {
    const prefix = String(state.currentDocId) === String(targetDocId) ? "" : `《${targetDocTitle}》`;
    toast(`${prefix}${e.message}`, "error");
  } finally {
    endAiTask(taskId);
  }
}

async function triggerTranslateOnly() {
  if (!state.currentDoc) return toast("请先选择文献", "error");
  const targetDocId = state.currentDoc.id;
  const targetDocTitle = state.currentDoc.title || state.currentDoc.filename || "当前文献";
  const segs = collectSegmentsFromDOM();
  if (!segs.length) return toast("暂无可翻译的原文段落", "error");
  if (state.viewer.isPdf && state.activeSegIndex < 0) {
    return toast(`PDF 第 ${state.viewer.pdfPage || 1} 页尚未识别原文，请先点击「一键识别并对照翻译」`, "info");
  }
  const isMulti = segs.length > 1;
  const activeIdx = Math.max(0, Math.min(state.activeSegIndex, segs.length - 1));
  captureTranslationUndoSnapshot(activeIdx);
  const taskLabel = isMulti
    ? `精译中：${targetDocTitle} · ${getSegLabel(segs[activeIdx], activeIdx)}`
    : `精译中：${targetDocTitle}`;
  const taskId = beginAiTask(taskLabel, targetDocId);
  try {
    const data = await api("/api/ai/translate", {
      method: "POST",
      body: JSON.stringify({
        document_id: targetDocId,
        segments: segs,
        segment_index: isMulti ? activeIdx : null,
        source_lang: $("#sourceLangSelect").value,
        target_lang: $("#targetLangSelect").value,
        style: $("#transStyleSelect").value,
        deep_polish: true,
        prev_context: getCrossPagePrevContext(),
      }),
    });
    syncCompletedDocInList(data.document);
    if (String(state.currentDocId) === String(targetDocId)) {
      state.currentDoc = data.document;
      renderCurrentDocument({ preserveViewer: true });
      toast(`精译完成（模型：${data.used_model || ""}）`, "success");
    } else {
      toast(`《${targetDocTitle}》精译完成（已自动保存）`, "success");
    }
  } catch (e) {
    const prefix = String(state.currentDocId) === String(targetDocId) ? "" : `《${targetDocTitle}》`;
    toast(`${prefix}${e.message}`, "error");
  } finally {
    endAiTask(taskId);
  }
}

async function polishSingleSegment(index) {
  if (!state.currentDoc) return;
  const targetDocId = state.currentDoc.id;
  const targetDocTitle = state.currentDoc.title || state.currentDoc.filename || "当前文献";
  const segs = collectSegmentsFromDOM();
  const hint = await window.DocuLabDialog.prompt("可选：输入对这段译文的润色要求（直接确定则默认大幅提升学术流畅度）：", "更符合中文史学表达，消除翻译腔");
  if (hint === null) return;
  captureTranslationUndoSnapshot(index);
  const taskId = beginAiTask(`润色第 ${index + 1} 段：${targetDocTitle}`, targetDocId);
  try {
    const data = await api("/api/ai/polish-segment", {
      method: "POST",
      body: JSON.stringify({
        document_id: targetDocId,
        index,
        segments: segs,
        source_lang: $("#sourceLangSelect").value,
        target_lang: $("#targetLangSelect").value,
        style: $("#transStyleSelect").value,
        user_hint: hint,
      }),
    });
    syncCompletedDocInList(data.document);
    if (String(state.currentDocId) === String(targetDocId)) {
      state.currentDoc = data.document;
      renderSegments();
      toast(`第 ${index + 1} 段译文已精修更新`, "success");
    } else {
      toast(`《${targetDocTitle}》第 ${index + 1} 段润色完成（已自动保存）`, "success");
    }
  } catch (e) {
    const prefix = String(state.currentDocId) === String(targetDocId) ? "" : `《${targetDocTitle}》`;
    toast(`${prefix}${e.message}`, "error");
  } finally {
    endAiTask(taskId);
  }
}

async function triggerExtractEntities() {
  if (!state.currentDoc) return toast("请先选择文献", "error");
  const targetDocId = state.currentDoc.id;
  const targetDocTitle = state.currentDoc.title || state.currentDoc.filename || "当前文献";
  await saveCurrentDocument(true);
  const taskId = beginAiTask(`提取历史实体：${targetDocTitle}`, targetDocId);
  try {
    const data = await api("/api/ai/extract-entities", {
      method: "POST",
      body: JSON.stringify({ document_id: targetDocId }),
    });
    syncCompletedDocInList(data.document);
    if (String(state.currentDocId) === String(targetDocId)) {
      state.currentDoc = data.document;
      renderSummaryAndEntities(true);
      toast("历史实体提取完成！点击右上角按钮可随时收起/展开，同步 Obsidian 时自动生成双向链接。", "success");
    } else {
      toast(`《${targetDocTitle}》历史实体提取完成（已自动保存）`, "success");
    }
  } catch (e) {
    const prefix = String(state.currentDocId) === String(targetDocId) ? "" : `《${targetDocTitle}》`;
    toast(`${prefix}${e.message}`, "error");
  } finally {
    endAiTask(taskId);
  }
}

// ---------------- QA ----------------
function renderQaMarkdown(raw) {
  const lines = escapeHtml(raw || "").split(/\r?\n/);
  const out = [];
  let inUl = false;
  let inOl = false;
  const closeLists = () => {
    if (inUl) { out.push("</ul>"); inUl = false; }
    if (inOl) { out.push("</ol>"); inOl = false; }
  };
  const fmtInline = (s) => s
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) { closeLists(); continue; }
    if (/^#{1,4}\s+/.test(trimmed)) {
      closeLists();
      out.push(`<h4>${fmtInline(trimmed.replace(/^#{1,4}\s+/, ""))}</h4>`);
    } else if (/^&gt;\s*/.test(trimmed)) {
      closeLists();
      out.push(`<blockquote>${fmtInline(trimmed.replace(/^&gt;\s*/, ""))}</blockquote>`);
    } else if (/^[-*•]\s+/.test(trimmed)) {
      if (inOl) { out.push("</ol>"); inOl = false; }
      if (!inUl) { out.push("<ul>"); inUl = true; }
      out.push(`<li>${fmtInline(trimmed.replace(/^[-*•]\s+/, ""))}</li>`);
    } else if (/^\d+\.\s+/.test(trimmed)) {
      if (inUl) { out.push("</ul>"); inUl = false; }
      if (!inOl) { out.push("<ol>"); inOl = true; }
      out.push(`<li>${fmtInline(trimmed.replace(/^\d+\.\s+/, ""))}</li>`);
    } else {
      closeLists();
      out.push(`<p>${fmtInline(trimmed)}</p>`);
    }
  }
  closeLists();
  return out.join("") || escapeHtml(raw || "");
}

function renderQaHistory() {
  const box = $("#qaMessages");
  const hist = (state.currentDoc && state.currentDoc.chat_history) || [];
  if (!hist.length) {
    box.innerHTML = `<div class="qa-msg assistant">你好！你可以就当前文献的史料背景、旧历换算、专名考证或译文润色向我提问。右上角可切换「仅问当前页」或「问整篇档案」。</div>`;
    return;
  }
  box.innerHTML = hist
    .map((m) => m.role === "user"
      ? `<div class="qa-msg user">${escapeHtml(m.content)}</div>`
      : `<div class="qa-msg assistant qa-md">${renderQaMarkdown(m.content)}</div>`)
    .join("");
  box.scrollTop = box.scrollHeight;
}

let _qaBusy = false;
async function sendQaQuestion(customQ) {
  if (_qaBusy) return;
  if (!state.currentDoc) return toast("请先选择文献", "error");
  const q = (customQ || $("#qaInput").value).trim();
  if (!q) return;
  $("#qaInput").value = "";
  _qaBusy = true;
  const sendBtn = $("#btnSendQa");
  if (sendBtn) { sendBtn.disabled = true; sendBtn.textContent = "生成中..."; }
  const qaScope = $("#qaScopeSelect") ? $("#qaScopeSelect").value : "page";
  const scopeTip = qaScope === "page" ? "当前页内容" : "整篇档案";

  // Immediately show user question & inline non-blocking 'generating' bubble inside QA drawer
  const box = $("#qaMessages");
  if (box) {
    const emptyHint = box.querySelector(".qa-msg.assistant");
    if (emptyHint && ((state.currentDoc.chat_history || []).length === 0)) emptyHint.remove();
    const uDiv = document.createElement("div");
    uDiv.className = "qa-msg user";
    uDiv.textContent = q;
    box.appendChild(uDiv);
    const tDiv = document.createElement("div");
    tDiv.className = "qa-msg assistant qa-thinking";
    tDiv.id = "qaThinkingBubble";
    tDiv.innerHTML = `<span class="qa-dot-spinner"></span><span>正在结合${scopeTip}与项目记忆生成回复，请稍候...</span>`;
    box.appendChild(tDiv);
    box.scrollTop = box.scrollHeight;
  }

  try {
    await saveCurrentDocument(true);
    const data = await api("/api/ai/qa", {
      method: "POST",
      body: JSON.stringify({
        document_id: state.currentDoc.id,
        question: q,
        scope: qaScope,
        segment_index: state.activeSegIndex,
      }),
    });
    state.currentDoc = data.document;
    renderQaHistory();
  } catch (e) {
    const tBubble = $("#qaThinkingBubble");
    if (tBubble) {
      tBubble.classList.remove("qa-thinking");
      tBubble.textContent = `❌ 生成失败：${e.message}`;
    }
    toast(e.message, "error");
  } finally {
    _qaBusy = false;
    if (sendBtn) { sendBtn.disabled = false; sendBtn.textContent = "发送"; }
  }
}

// ---------------- Projects View & Local KB Archive Search ----------------
const archiveState = { docs: [], filter: "all", searchQuery: "", searchResults: [] };

function highlightKw(text, kw) {
  const safe = escapeHtml(text || "");
  if (!kw) return safe;
  const escKw = kw.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return safe.replace(new RegExp(`(${escKw})`, "gi"), `<mark class="kb-hl">$1</mark>`);
}

async function loadProjectProcessedList(projectId) {
  const listEl = $("#projectProcessedList");
  if (!listEl || !projectId) return;
  try {
    const data = await api(`/api/projects/${encodeURIComponent(projectId)}/processed`);
    archiveState.docs = data.documents || [];
    if ($("#processedCountBadge")) $("#processedCountBadge").textContent = `${archiveState.docs.length} 篇已处理`;
    if (!archiveState.searchQuery) renderArchiveList();
  } catch (e) {
    listEl.innerHTML = `<div class="hint-text">加载已处理资料失败：${escapeHtml(e.message)}</div>`;
  }
}

function renderArchiveList() {
  const listEl = $("#projectProcessedList");
  if (!listEl) return;
  if (archiveState.searchQuery) {
    const hits = archiveState.searchResults || [];
    if (!hits.length) {
      listEl.innerHTML = `<div class="hint-text" style="text-align:center;padding:16px;">未在本地知识库中找到包含「${escapeHtml(archiveState.searchQuery)}」的内容</div>`;
      return;
    }
    listEl.innerHTML = hits
      .map((h) => `
      <div class="archive-item kb-hit-item" data-pid="${escapeHtml(h.project_id)}" data-docid="${escapeHtml(h.doc_id)}" data-segidx="${h.segment_idx}" data-pdfpage="${h.pdf_page || 1}">
        <div class="archive-item-top">
          <span class="archive-item-title">🔎 ${escapeHtml(h.doc_title)} · ${escapeHtml(h.page_label)}</span>
          <span class="match-tag">命中：${escapeHtml(h.match_field)}</span>
        </div>
        <div class="archive-item-meta">
          <span>📁 ${escapeHtml(h.project_name)}</span>
          ${h.filename ? `<span>📄 ${escapeHtml(h.filename)}</span>` : ""}
          <span style="color:var(--primary);font-weight:600;">点击直跳该页 ↗</span>
        </div>
        <div class="archive-item-snippet">${highlightKw(h.snippet, archiveState.searchQuery)}</div>
      </div>`)
      .join("");
    return;
  }

  const f = archiveState.filter || "all";
  const style = ($("#bibExportStyleSelect") && $("#bibExportStyleSelect").value) || "auto";
  const filtered = (archiveState.docs || []).filter((d) => {
    const cat = normalizeBibJs(d.bib, d).category;
    if (f === "notes") return d.has_notes;
    if (f === "book" || f === "article" || f === "archive" || f === "visual") return cat === f;
    return true;
  });
  if (!filtered.length) {
    listEl.innerHTML = `<div class="hint-text" style="text-align:center;padding:16px;">当前分类下暂无已处理资料（点击任意文献卡片的「✏️ 书目信息」可随时归类并补全出版信息）</div>`;
    return;
  }
  const catIcons = { book: "📕", article: "📄", archive: "📜", visual: "🖼️" };
  const catLabels = { book: "书籍", article: "论文文章", archive: "原始档案", visual: "历史图像" };
  listEl.innerHTML = filtered
    .map((d) => {
      const bib = normalizeBibJs(d.bib, d);
      const cat = bib.category || "archive";
      const icon = catIcons[cat] || "📜";
      const dt = d.updated_at ? new Date(d.updated_at * 1000).toLocaleDateString() : "";
      const bibText = formatCitationByStyle(style, "bibliography", bib, d);
      return `
      <div class="archive-item archive-doc-item" data-pid="${escapeHtml(d.project_id)}" data-docid="${escapeHtml(d.id)}">
        <div class="archive-item-top">
          <span class="archive-item-title">${icon} ${escapeHtml(d.title)}</span>
          <span class="archive-item-meta">
            <span class="match-tag">${catLabels[cat] || "档案"}</span>
            <span>共 ${d.segment_count} 页（已译 ${d.translated_count} 页）</span>
            ${d.has_notes ? `<span class="match-tag">📌 含笔记</span>` : ""}
          </span>
        </div>
        <div class="bib-entry-preview">${renderCitationMarkdownHtml(bibText)}</div>
        <div class="archive-card-actions">
          <button class="btn btn-ghost btn-xs btn-card-edit-bib" data-docid="${escapeHtml(d.id)}">✏️ 书目信息</button>
          <button class="btn btn-soft btn-xs btn-card-copy-bib" data-docid="${escapeHtml(d.id)}">📋 复制参考文献</button>
          ${dt ? `<span style="font-size:11px;color:var(--text-muted);margin-left:auto;">更新于 ${dt}</span>` : ""}
          <span style="font-size:11.5px;color:var(--primary);font-weight:600;">点击打开研读 ↗</span>
        </div>
      </div>`;
    })
    .join("");
}

async function runKnowledgeBaseSearch() {
  const q = ($("#kbSearchInput") ? $("#kbSearchInput").value : "").trim();
  const scope = $("#kbSearchScope") ? $("#kbSearchScope").value : "current";
  archiveState.searchQuery = q;
  if ($("#btnKbClear")) $("#btnKbClear").classList.toggle("hidden", !q);
  if ($("#archiveFilterRow")) $("#archiveFilterRow").classList.toggle("hidden", !!q);
  if (!q) {
    archiveState.searchResults = [];
    renderArchiveList();
    return;
  }
  const pid = scope === "all" ? "all" : (state.selectedProjectEditId || state.currentProjectId || "all");
  try {
    const data = await api(`/api/search?q=${encodeURIComponent(q)}&project_id=${encodeURIComponent(pid)}`);
    archiveState.searchResults = data.results || [];
    if ($("#processedCountBadge")) $("#processedCountBadge").textContent = `找到 ${archiveState.searchResults.length} 处匹配`;
    renderArchiveList();
  } catch (e) {
    toast(`检索失败：${e.message}`, "error");
  }
}

async function jumpToKnowledgeHit(projectId, docId, segIdx = 0, pdfPage = 1) {
  switchView("workbench");
  if (projectId && projectId !== state.currentProjectId) {
    state.currentProjectId = projectId;
    renderProjectSelect();
    const q = `?project_id=${encodeURIComponent(state.currentProjectId)}`;
    const data = await api(`/api/documents${q}`);
    state.documents = data.documents || [];
  }
  await selectDocument(docId, { targetSegIndex: Number(segIdx) || 0, targetPdfPage: Number(pdfPage) || 1 });
  toast(`已定位至文献「${(state.currentDoc && state.currentDoc.title) || ""}」`, "success");
}

function renderProjectsView() {
  $("#projectListCol").innerHTML = state.projects
    .map(
      (p) => `
    <div class="project-item-card ${p.id === state.selectedProjectEditId ? "active" : ""}" data-pid="${p.id}">
      <div class="project-item-title">📁 ${escapeHtml(p.name)}</div>
      <div class="project-item-meta">${escapeHtml(p.era || "未标注年代")} · ${p.doc_count || 0} 篇文献 · ${(p.glossary || []).length} 条术语</div>
    </div>`
    )
    .join("");
  const proj = state.projects.find((p) => p.id === state.selectedProjectEditId) || state.projects[0];
  if (!proj) return;
  state.selectedProjectEditId = proj.id;
  $("#projNameInput").value = proj.name || "";
  $("#projEraInput").value = proj.era || "";
  $("#projDescInput").value = proj.description || "";
  $("#projMemoryInput").value = proj.domain_memory || "";
  renderGlossaryRows(proj.glossary || []);
  if ($("#glossarySuggestBox")) $("#glossarySuggestBox").classList.add("hidden");
  loadProjectProcessedList(proj.id);
  loadProjectEntities(proj.id);
  loadProjectNotes(proj.id);
}

function renderGlossaryRows(glossary) {
  const tbody = $("#glossaryTableBody");
  if (!glossary.length) {
    tbody.innerHTML = `<tr><td colspan="4" style="text-align:center;color:#7895b2;padding:14px;">暂无专属术语</td></tr>`;
    return;
  }
  tbody.innerHTML = glossary
    .map(
      (g, i) => `
    <tr class="glossary-row">
      <td><input type="text" class="g-src" value="${escapeHtml(g.source || "")}" /></td>
      <td><input type="text" class="g-tgt" value="${escapeHtml(g.target || "")}" /></td>
      <td><input type="text" class="g-note" value="${escapeHtml(g.note || "")}" /></td>
      <td style="text-align:center;"><button class="icon-btn btn-del-glossary" data-idx="${i}">✕</button></td>
    </tr>`
    )
    .join("");
}

function collectGlossaryFromDOM() {
  return $$(".glossary-row")
    .map((tr) => ({
      source: tr.querySelector(".g-src").value.trim(),
      target: tr.querySelector(".g-tgt").value.trim(),
      note: tr.querySelector(".g-note").value.trim(),
    }))
    .filter((g) => g.source || g.target);
}

// ---------------- Obsidian View ----------------
function populateObsidianConfig() {
  $("#obsVaultPath").value = state.settings.obsidian_vault_path || "";
  $("#obsSubfolder").value = state.settings.obsidian_subfolder || "DocuLabSources";
  $("#obsTemplate").value = state.settings.obsidian_template || "table";
  $("#obsCopyImage").checked = (state.settings.obsidian_copy_image || "true") === "true";
  if ($("#obsAppendMode")) $("#obsAppendMode").checked = (state.settings.obsidian_append_mode || "true") !== "false";
  if ($("#obsCustomNoteName")) $("#obsCustomNoteName").value = state.settings.obsidian_custom_note_name || "";
  if ($("#obsNotesOnly")) $("#obsNotesOnly").checked = (state.settings.obsidian_notes_only || "false") === "true";
  if ($("#obsAttachmentsDir")) $("#obsAttachmentsDir").value = state.settings.obsidian_attachments_dir || "attachments";
}

async function refreshObsidianPreview() {
  if (typeof updateObsidianSyncStatusHint === "function") updateObsidianSyncStatusHint();
  const targetBtn = $("#obsPreviewTargetGroup .obs-seg-btn.active");
  const target = targetBtn ? targetBtn.dataset.obsTarget : "doc";
  const codeEl = $("#obsPreviewCode");
  const richEl = $("#obsPreviewRendered");

  if (target === "moc") {
    if (!state.currentProjectId) {
      if (codeEl) codeEl.textContent = "（请先选择一个研究项目）";
      if (richEl) richEl.innerHTML = `<div class="archive-empty">请先选择一个研究项目以预览项目总览 MOC。</div>`;
      return;
    }
    try {
      const data = await api("/api/obsidian/preview-project", {
        method: "POST",
        body: JSON.stringify({ project_id: state.currentProjectId }),
      });
      const md = data.markdown || "";
      if (codeEl) codeEl.textContent = md;
      if (richEl && typeof renderObsidianRichPreview === "function") richEl.innerHTML = renderObsidianRichPreview(md);
    } catch (e) {
      if (codeEl) codeEl.textContent = `MOC 预览失败：${e.message}`;
      if (richEl) richEl.innerHTML = `<div class="archive-empty">MOC 预览失败：${escapeHtml(e.message)}</div>`;
    }
    return;
  }

  if (!state.currentDoc) {
    if (codeEl) codeEl.textContent = "（请先选择一篇文献）";
    if (richEl) richEl.innerHTML = `<div class="archive-empty">请先在「文献研读」中选择一篇文献以预览同步效果。</div>`;
    return;
  }
  try {
    const data = await api("/api/obsidian/preview", {
      method: "POST",
      body: JSON.stringify({
        document_id: state.currentDoc.id,
        template: $("#obsTemplate").value,
        notes_only: $("#obsNotesOnly") ? $("#obsNotesOnly").checked : false,
      }),
    });
    const md = data.markdown || "";
    if (codeEl) codeEl.textContent = md;
    if (richEl && typeof renderObsidianRichPreview === "function") richEl.innerHTML = renderObsidianRichPreview(md);
    $("#btnObsOpenUri").dataset.uri = data.obsidian_uri || "";
  } catch (e) {
    if (codeEl) codeEl.textContent = `预览失败：${e.message}`;
    if (richEl) richEl.innerHTML = `<div class="archive-empty">预览失败：${escapeHtml(e.message)}</div>`;
  }
}

// ---------------- Network & Cherry Studio Providers View ----------------
function applyAppBranding() {
  const name = (state.settings.app_name || "史师傅厨房").trim() || "史师傅厨房";
  const sub = (state.settings.app_subtitle || "AI 史料研读工作台").trim() || "AI 史料研读工作台";
  document.title = `${name} · 厦大专用版 · ${sub}`;
  if ($("#brandNameDisplay")) $("#brandNameDisplay").textContent = name;
  if ($("#brandSubDisplay")) $("#brandSubDisplay").textContent = sub;
  if ($("#appNameInput")) $("#appNameInput").value = name;
  if ($("#appSubtitleInput")) $("#appSubtitleInput").value = sub;
}

function populateNetworkConfig() {
  const mode = state.settings.proxy_mode || "auto";
  $("#proxyModeSelect").value = mode;
  $("#customProxyInput").value = state.settings.custom_proxy || "";
  $("#customProxyInput").classList.toggle("hidden", mode !== "custom");
  $("#verifySslToggle").checked = (state.settings.verify_ssl || "true") !== "false";
  applyAppBranding();
}

function getCurrentNetOpts() {
  return {
    proxy_mode: $("#proxyModeSelect").value,
    custom_proxy: $("#customProxyInput").value.trim(),
    verify_ssl: $("#verifySslToggle").checked ? "true" : "false",
  };
}

function renderProvidersView() {
  populateNetworkConfig();
  const kw = ($("#providerSearch").value || "").trim().toLowerCase();
  const filtered = state.providers.filter((p) => p.name.toLowerCase().includes(kw) || p.id.toLowerCase().includes(kw));
  $("#providerList").innerHTML = filtered
    .map((p) => {
      const ok = isProviderReady(p);
      return `
      <div class="provider-row ${p.id === state.selectedProviderId ? "active" : ""}" data-id="${p.id}">
        <span>${escapeHtml(p.name)}</span>
        <span class="prov-dot ${ok ? "on" : ""}"></span>
      </div>`;
    })
    .join("");
  renderDefaultModelPickers();
  renderSelectedProviderDetail();
}

function renderDefaultModelPickers() {
  const ocrOpts = [];
  const trOpts = [];
  state.providers.forEach((p) => {
    (p.models || []).forEach((m) => {
      const item = { key: `${p.id}::${m.id}`, label: `${p.name} / ${m.name || m.id}${m.vision ? " 👁️" : ""}` };
      if (p.id !== "xmu" || m.vision) ocrOpts.push(item);
      if (!isOcrOnlyProvider(p)) trOpts.push(item);
    });
  });
  const ocrVal = `${state.settings.ocr_provider_id}::${state.settings.ocr_model_id}`;
  const trVal = `${state.settings.translate_provider_id}::${state.settings.translate_model_id}`;
  $("#defaultOcrSelect").innerHTML = ocrOpts.map((o) => `<option value="${escapeHtml(o.key)}" ${o.key === ocrVal ? "selected" : ""}>${escapeHtml(o.label)}</option>`).join("");
  $("#defaultTransSelect").innerHTML = trOpts.map((o) => `<option value="${escapeHtml(o.key)}" ${o.key === trVal ? "selected" : ""}>${escapeHtml(o.label)}</option>`).join("");
}

function renderSelectedProviderDetail() {
  const p = state.providers.find((x) => x.id === state.selectedProviderId);
  if (!p) return;
  $("#provDetailTitle").textContent = p.name;
  const labels = {
    openai: "OpenAI 兼容协议",
    anthropic: "Anthropic 原生协议",
    gemini: "Google Gemini 原生协议",
    paddleocr: "飞桨 PaddleOCR 专用协议（识别后自动接力翻译大模型）",
    minicpm: "离线文字识别 · MiniCPM-OCR 1.0",
    mineru: "MinerU 文档解析协议（复杂多栏 PDF / 公式表格深度清洗）",
  };
  $("#provTypeBadge").textContent = labels[p.api_type] || p.api_type;
  const local = p.id === "minicpm", campus = p.id === "xmu";
  $("#miniPanel").classList.toggle("hidden", !local);
  $("#miniDevice").value = ["cuda", "cpu"].includes(state.settings.minicpm_device) ? state.settings.minicpm_device : "auto";
  $("#xmuPanel").classList.toggle("hidden", !campus);
  for (const id of ["#provApiKey", "#provBaseUrl", "#provApiType"]) {
    $(id).closest(".form-field").classList.toggle("hidden", local);
  }
  $("#provBaseUrl").readOnly = campus;
  $("#provApiType").disabled = campus || local;
  $("#btnFetchModels").classList.toggle("hidden", local);
  $("#btnAddModelModal").classList.toggle("hidden", local);
  $("#btnTestProvider").lastChild.textContent = local ? "测试本机识别并保存" : "测试连接并自动保存";
  $("#provEnabledToggle").checked = !!p.enabled;
  $("#provApiKey").value = p.api_key || "";
  $("#provApiKey").type = "password";
  $("#provApiKey").placeholder = p.api_type === "paddleocr" ? "粘贴飞桨 AI Studio 的 Access Token" : (p.id === "mineru_local" ? "本地/局域网 MinerU 可留空（如服务端启用鉴权再填）" : (p.api_type === "mineru" ? "粘贴 mineru.net 的 API Token" : "粘贴你的 API Key"));
  if (campus) $("#provApiKey").placeholder = "粘贴南强智枢个人 API 密钥";
  $("#provBaseUrl").value = p.base_url || "";
  $("#provBaseUrl").placeholder = p.api_type === "paddleocr" ? "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs" : (p.id === "mineru_local" ? "http://192.168.x.x:8003/v1/file_parse（4.x）或 http://localhost:8000（3.x）" : (p.api_type === "mineru" ? "https://mineru.net" : "https://api.openai.com/v1"));
  $("#provApiType").value = p.api_type || "openai";
  const pProxyMode = p.proxy_mode || "inherit";
  if ($("#provProxyMode")) $("#provProxyMode").value = pProxyMode;
  if ($("#provCustomProxy")) {
    $("#provCustomProxy").value = p.custom_proxy || "";
    $("#provCustomProxy").classList.toggle("hidden", pProxyMode !== "custom");
  }
  $("#btnDeleteProvider").classList.toggle("hidden", !p.is_custom);
  $("#testConnStatus").classList.add("hidden");

  const models = p.models || [];
  $("#testModelSelect").innerHTML = models.length
    ? models.map((m) => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.id)}${m.vision ? " 👁️" : ""}</option>`).join("")
    : `<option value="">（请先添加模型）</option>`;

  updateEndpointPreview();
  renderProviderModels(p);
}

function updateEndpointPreview() {
  const raw = ($("#provBaseUrl").value || "").trim();
  const type = $("#provApiType").value;
  if (!raw) {
    $("#endpointPreview").textContent = type === "paddleocr" ? "提示：填入飞桨异步地址 https://paddleocr.aistudio-app.com/api/v2/ocr/jobs 与 Access Token；设为默认识别后自动接力默认翻译大模型。" : (type === "mineru" ? "提示：官方云端填 https://mineru.net + Token；自建 4.x 填 http://IP:8003/v1/file_parse（留空密钥）。" : "");
    return;
  }
  let preview = "";
  if (type === "paddleocr") preview = raw.endsWith("#") ? raw.slice(0, -1).replace(/\/+$/, "") : raw.replace(/\/+$/, "");
  else if (type === "mineru") {
    const clean = raw.endsWith("#") ? raw.slice(0, -1).replace(/\/+$/, "") : raw.replace(/\/+$/, "");
    const lowC = clean.toLowerCase();
    if (lowC.includes("mineru.net")) preview = `${clean}/api/v4/file-urls/batch`;
    else if (lowC.endsWith("/v1/file_parse") || lowC.endsWith("/file_parse")) preview = clean;
    else if (lowC.endsWith("/v1")) preview = `${clean}/file_parse`;
    else preview = `${clean}/file_parse`;
  }
  else if (type === "anthropic") preview = raw.endsWith("/v1/messages") ? raw : `${raw.replace(/\/+$/, "")}/v1/messages`;
  else if (type === "gemini") preview = `${raw.replace(/\/+$/, "")}/models/{model}:generateContent`;
  else if (raw.endsWith("#")) preview = `${raw.slice(0, -1).replace(/\/+$/, "")}/chat/completions`;
  else {
    const b = raw.replace(/\/+$/, "");
    preview = b.endsWith("/chat/completions") ? b : (/\/v\d+$/.test(b) || b.includes("/compatible-mode/v1") || b.includes("/api/v") ? `${b}/chat/completions` : `${b}/v1/chat/completions`);
  }
  $("#endpointPreview").textContent = `实际请求地址预览：${preview}`;
}

function renderProviderModels(p) {
  const models = p.models || [];
  if (!models.length) {
    $("#modelsList").innerHTML = `<div class="hint-text">暂无模型，请点击「拉取远程模型」或「手动添加模型」。</div>`;
    return;
  }
  const isOcrOnly = isOcrOnlyProvider(p);
  $("#modelsList").innerHTML = models
    .map((m, idx) => {
      const isOcr = state.settings.ocr_provider_id === p.id && state.settings.ocr_model_id === m.id;
      const isTr = !isOcrOnly && state.settings.translate_provider_id === p.id && state.settings.translate_model_id === m.id;
      const isVer = Boolean(m.verified);
      return `
      <div class="model-item" data-idx="${idx}" data-mid="${escapeHtml(m.id)}" title="右键可快速删除或设为默认模型">
        <div class="model-info">
          <span class="model-id">${escapeHtml(m.id)}</span>
          ${m.vision ? `<span class="vision-tag">视觉</span>` : ""}
          <button type="button" class="btn-toggle-verified${isVer ? " is-verified" : ""}" data-idx="${idx}" title="${isVer ? "已测通并在左侧栏显示（点击可取消显示）" : "未测通（点击可手动勾选使其在左侧栏显示）"}">${isVer ? "✓ 已测通" : "○ 侧栏显示"}</button>
        </div>
        <div class="btn-row">
          <button ${p.id === "xmu" && !m.vision ? "hidden" : ""} class="btn ${isOcr ? "btn-primary" : "btn-ghost"} btn-xs btn-set-ocr" data-mid="${escapeHtml(m.id)}">${isOcr ? "✓ 默认识别" : "设为识别"}</button>
          ${isOcrOnly ? "" : `<button class="btn ${isTr ? "btn-primary" : "btn-ghost"} btn-xs btn-set-tr" data-mid="${escapeHtml(m.id)}">${isTr ? "✓ 默认翻译" : "设为翻译"}</button>`}
          <button ${p.id === "minicpm" ? "hidden" : ""} class="icon-btn btn-del-model" data-idx="${idx}" title="移除">✕</button>
        </div>
      </div>`;
    })
    .join("");
}

async function saveAndActivateCurrentProvider(forceEnable = false, testedModelId = "") {
  const p = state.providers.find((x) => x.id === state.selectedProviderId);
  if (!p) return false;
  const apiKey = $("#provApiKey").value.trim();
  const baseUrl = $("#provBaseUrl").value.trim();
  const apiType = $("#provApiType").value;
  const proxyMode = $("#provProxyMode") ? $("#provProxyMode").value : (p.proxy_mode || "inherit");
  const customProxy = $("#provCustomProxy") ? $("#provCustomProxy").value.trim() : (p.custom_proxy || "");
  const hadKeyBefore = Boolean(p.has_api_key || (p.api_key || "").trim());
  const enabled = forceEnable
    ? true
    : (!hadKeyBefore && Boolean(apiKey) && !p.enabled)
      ? true
      : $("#provEnabledToggle").checked;
  if ($("#provEnabledToggle")) $("#provEnabledToggle").checked = enabled;
  const updatedModels = (p.models || []).map((m) => (testedModelId && m.id === testedModelId ? { ...m, verified: true } : m));

  await api("/api/providers", {
    method: "POST",
    body: JSON.stringify({ ...p, enabled, api_key: apiKey, base_url: baseUrl, api_type: apiType, proxy_mode: proxyMode, custom_proxy: customProxy, models: updatedModels }),
  });
  const netSettings = getCurrentNetOpts();
  if (p.id === "minicpm") netSettings.minicpm_device = $("#miniDevice").value;
  await api("/api/settings", { method: "POST", body: JSON.stringify(netSettings) });
  await Promise.all([loadProviders(), loadSettings()]);

  let switched = false;
  const saved = state.providers.find((x) => x.id === p.id);
  if (isProviderReady(saved) && saved.models?.length && (saved.id !== "xmu" || testedModelId)) {
    const curOcr = state.providers.find((x) => x.id === state.settings.ocr_provider_id);
    const curTr = state.providers.find((x) => x.id === state.settings.translate_provider_id);
    const updates = {};
    if (state.settings.xmu_ocr_chosen !== "1" && saved.id !== "xmu" && (!curOcr || !isProviderReady(curOcr))) {
      const vm = saved.models.find((m) => m.id === testedModelId && m.vision) || saved.models.find((m) => m.id === testedModelId) || saved.models.find((m) => m.vision) || saved.models[0];
      updates.ocr_provider_id = saved.id;
      updates.ocr_model_id = vm.id;
    }
    if (state.settings.xmu_translate_chosen !== "1" && !isOcrOnlyProvider(saved) && (!curTr || !isProviderReady(curTr))) {
      const tm = saved.models.find((m) => m.id === testedModelId) || saved.models[0];
      updates.translate_provider_id = saved.id;
      updates.translate_model_id = tm.id;
    }
    if (Object.keys(updates).length) {
      const sRes = await api("/api/settings", { method: "POST", body: JSON.stringify(updates) });
      state.settings = sRes.settings;
      switched = true;
    }
  }
  renderProvidersView();
  updateSidebarModelStatus();
  return switched;
}

// ---------------- Event Bindings ----------------
function bindEvents() {
  $$(".nav-item").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
  $$(".theme-btn").forEach((b) => b.addEventListener("click", async () => {
    const t = b.dataset.theme || "blue";
    applyTheme(t);
    try {
      const res = await api("/api/settings", { method: "POST", body: JSON.stringify({ ui_theme: t }) });
      state.settings = res.settings;
    } catch (_) {}
  }));
  $("#btnGoProviders").addEventListener("click", () => switchView("providers"));

  const bindSidebarModelPicker = (kind) => {
    const btn = $(kind === "ocr" ? "#ocrModelPickerBtn" : "#transModelPickerBtn");
    const panel = $(kind === "ocr" ? "#ocrModelPickerPanel" : "#transModelPickerPanel");
    if (btn) {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        openModelPicker(kind);
      });
    }
    if (panel) {
      panel.addEventListener("click", async (e) => {
        e.stopPropagation();
        if (e.target.closest("[data-go-providers]")) {
          closeModelPickers();
          switchView("providers");
          return;
        }
        const groupBtn = e.target.closest("[data-prov-group]");
        if (groupBtn) {
          const pid = groupBtn.dataset.provGroup;
          const exp = modelPickerState.expandedProviders[kind];
          if (exp.has(pid)) exp.delete(pid); else exp.add(pid);
          renderSidebarModelPicker(kind);
          return;
        }
        const itemBtn = e.target.closest(".doc-picker-item[data-pid][data-mid]");
        if (itemBtn) {
          const pid = itemBtn.dataset.pid;
          const mid = itemBtn.dataset.mid;
          closeModelPickers();
          const payload = kind === "ocr"
            ? { ocr_provider_id: pid, ocr_model_id: mid }
            : { translate_provider_id: pid, translate_model_id: mid };
          const r = await api("/api/settings", { method: "POST", body: JSON.stringify(payload) });
          state.settings = r.settings;
          renderProvidersView();
          updateSidebarModelStatus();
          toast(`已切换${kind === "ocr" ? "视觉识别 (OCR)" : "翻译与研读"}模型为 ${mid}`, "success");
        }
      });
    }
  };
  bindSidebarModelPicker("ocr");
  bindSidebarModelPicker("trans");
  document.addEventListener("click", () => { if (modelPickerState.openKind) closeModelPickers(); });

  $("#btnStartServer").addEventListener("click", async () => {
    try {
      const res = await api("/api/service/start", { method: "POST", body: "{}" });
      setServiceUI(res.active !== false);
      toast("本地服务已启动并就绪！", "success");
    } catch (e) {
      setServiceUI(false);
      toast(e.message, "error");
    }
  });
  $("#btnStopServer").addEventListener("click", async () => {
    try {
      await api("/api/service/stop", { method: "POST", body: "{}" });
      setServiceUI(false);
      toast("本地服务已停止；随时可点击「▶ 启动服务」重新开启。", "info");
    } catch (e) {
      setServiceUI(false);
      toast(e.message, "error");
    }
  });

  $("#projectSelect").addEventListener("change", async (e) => {
    state.currentProjectId = e.target.value;
    state.currentDocId = null;
    docPickerState.search = "";
    docPickerState.expandedFolders.clear();
    closeDocPicker();
    await loadDocuments();
  });
  if ($("#docPickerBtn")) {
    $("#docPickerBtn").addEventListener("click", (e) => {
      e.stopPropagation();
      if (docPickerState.open) closeDocPicker();
      else openDocPicker();
    });
  }
  if ($("#docPickerPanel")) {
    $("#docPickerPanel").addEventListener("click", (e) => e.stopPropagation());
  }
  if ($("#docPickerSearch")) {
    $("#docPickerSearch").addEventListener("input", (e) => {
      docPickerState.search = e.target.value || "";
      renderDocSelect();
    });
  }
  if ($("#btnNewDocFolder")) {
    $("#btnNewDocFolder").addEventListener("click", async (e) => {
      e.stopPropagation();
      await createDocFolderInteractive();
    });
  }
  if ($("#docPickerList")) {
    const pickerListEl = $("#docPickerList");
    let draggingDocId = null;

    pickerListEl.addEventListener("click", async (e) => {
      const renBtn = e.target.closest(".btn-folder-rename");
      if (renBtn) {
        e.stopPropagation();
        await renameDocFolderInteractive(renBtn.dataset.folder || "");
        return;
      }
      const disBtn = e.target.closest(".btn-folder-dissolve");
      if (disBtn) {
        e.stopPropagation();
        await dissolveDocFolderInteractive(disBtn.dataset.folder || "");
        return;
      }
      const folderBtn = e.target.closest(".doc-picker-folder-head");
      if (folderBtn) {
        const fname = folderBtn.dataset.folder || "";
        if (docPickerState.expandedFolders.has(fname)) docPickerState.expandedFolders.delete(fname);
        else docPickerState.expandedFolders.add(fname);
        renderDocSelect();
        return;
      }
      const itemBtn = e.target.closest(".doc-picker-item");
      if (itemBtn && itemBtn.dataset.docid) {
        closeDocPicker();
        await selectDocument(itemBtn.dataset.docid);
      }
    });

    pickerListEl.addEventListener("dragstart", (e) => {
      const item = e.target.closest(".doc-picker-item");
      if (!item || !item.dataset.docid) return;
      draggingDocId = item.dataset.docid;
      item.classList.add("dragging");
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", draggingDocId);
      }
    });

    pickerListEl.addEventListener("dragend", () => {
      draggingDocId = null;
      pickerListEl.querySelectorAll(".dragging, .drag-over").forEach((el) => {
        el.classList.remove("dragging");
        el.classList.remove("drag-over");
      });
    });

    pickerListEl.addEventListener("dragover", (e) => {
      if (!draggingDocId) return;
      const target = e.target.closest(".doc-picker-drop-target");
      if (!target) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
      pickerListEl.querySelectorAll(".doc-picker-drop-target.drag-over").forEach((el) => {
        if (el !== target) el.classList.remove("drag-over");
      });
      target.classList.add("drag-over");
    });

    pickerListEl.addEventListener("dragleave", (e) => {
      const target = e.target.closest(".doc-picker-drop-target");
      if (!target) return;
      if (!target.contains(e.relatedTarget)) {
        target.classList.remove("drag-over");
      }
    });

    pickerListEl.addEventListener("drop", async (e) => {
      const target = e.target.closest(".doc-picker-drop-target");
      const docId = draggingDocId || (e.dataTransfer && e.dataTransfer.getData("text/plain"));
      pickerListEl.querySelectorAll(".dragging, .drag-over").forEach((el) => {
        el.classList.remove("dragging");
        el.classList.remove("drag-over");
      });
      draggingDocId = null;
      if (!target || !docId) return;
      e.preventDefault();
      e.stopPropagation();
      const destFolder = target.dataset.dropFolder || "__ROOT__";
      await moveDocToFolder(docId, destFolder);
    });
  }
  document.addEventListener("click", () => { if (docPickerState.open) closeDocPicker(); });

  $("#btnUploadDoc").addEventListener("click", () => $("#fileInput").click());
  $("#btnViewerUpload").addEventListener("click", () => $("#fileInput").click());
  $("#fileInput").addEventListener("change", (e) => { if (e.target.files.length) handleFilesUpload(e.target.files, false); e.target.value = ""; });

  $("#btnUploadFolder").addEventListener("click", () => $("#folderInput").click());
  $("#folderInput").addEventListener("change", (e) => { if (e.target.files.length) handleFilesUpload(e.target.files, true); e.target.value = ""; });

  if ($("#btnAppVersion") && $("#aboutModal")) {
    $("#btnAppVersion").addEventListener("click", () => {
      const name = (state.settings.app_name || "史师傅厨房").trim() || "史师傅厨房";
      const sub = (state.settings.app_subtitle || "AI 史料研读工作台").trim() || "AI 史料研读工作台";
      if ($("#aboutBrandTitle")) $("#aboutBrandTitle").textContent = `${name} · 厦大专用版`;
      if ($("#aboutBrandSub")) $("#aboutBrandSub").textContent = sub;
      $("#aboutModal").classList.remove("hidden");
    });
    if ($("#btnCloseAboutModal")) $("#btnCloseAboutModal").addEventListener("click", () => $("#aboutModal").classList.add("hidden"));
    $("#aboutModal").addEventListener("click", (e) => { if (e.target.id === "aboutModal") $("#aboutModal").classList.add("hidden"); });
  }
  $("#btnOpenBatch").addEventListener("click", () => openBatchModal());
  $("#btnCloseBatch").addEventListener("click", () => minimizeBatchToBackground(false));
  if ($("#btnMinimizeBatch")) $("#btnMinimizeBatch").addEventListener("click", () => minimizeBatchToBackground(false));
  $("#batchModal").addEventListener("click", (e) => { if (e.target.id === "batchModal") minimizeBatchToBackground(false); });
  if ($("#batchMiniPill")) $("#batchMiniPill").addEventListener("click", () => reopenBatchModal());
  if ($("#btnCloseBatchDone")) $("#btnCloseBatchDone").addEventListener("click", () => $("#batchDonePopup").classList.add("hidden"));
  if ($("#btnBatchDoneDismiss")) $("#btnBatchDoneDismiss").addEventListener("click", () => $("#batchDonePopup").classList.add("hidden"));
  if ($("#btnBatchDoneOpen")) $("#btnBatchDoneOpen").addEventListener("click", async () => {
    $("#batchDonePopup").classList.add("hidden");
    const tgt = batchCtrl.doneTarget;
    if (tgt && typeof tgt.onOpen === "function") {
      await tgt.onOpen();
    } else if (tgt && tgt.docId) {
      await jumpToKnowledgeHit(tgt.projectId, tgt.docId, 0, 1);
    }
  });
  if ($("#batchScopeGrid")) {
    $("#batchScopeGrid").addEventListener("click", (e) => {
      const btn = e.target.closest(".batch-scope-btn");
      if (!btn || btn.disabled) return;
      setBatchScope(btn.dataset.scope || "current_doc");
    });
  }
  const modeGrid = $("#pdfBatchModeGrid");
  const modeDesc = $("#pdfBatchModeDesc");
  if (modeGrid) {
    const getActiveCard = () => modeGrid.querySelector(".pdf-mode-card.active");
    modeGrid.addEventListener("click", (e) => {
      const card = e.target.closest(".pdf-mode-card");
      if (!card) return;
      if (card.dataset.action === "orient") {
        openOrientModal();
        return;
      }
      modeGrid.querySelectorAll(".pdf-mode-card").forEach((c) => c.classList.remove("active"));
      card.classList.add("active");
      if ($("#pdfBatchModeSelect")) $("#pdfBatchModeSelect").value = card.dataset.mode || "vlm_pages";
      if (modeDesc) modeDesc.textContent = card.dataset.desc || "";
      updateBatchModalModeUI();
    });
    modeGrid.addEventListener("mouseover", (e) => {
      const card = e.target.closest(".pdf-mode-card");
      if (card && modeDesc) modeDesc.textContent = card.dataset.desc || "";
    });
    modeGrid.addEventListener("mouseleave", () => {
      const act = getActiveCard();
      if (act && modeDesc) modeDesc.textContent = act.dataset.desc || "";
    });
  }
  if ($("#batchMineruChannelSelect")) {
    $("#batchMineruChannelSelect").addEventListener("change", (e) => renderBatchMineruModelOptions(e.target.value));
  }
  $("#btnStartBatch").addEventListener("click", runBatchQueue);

  // Project Archive & Local KB Search events
  if ($("#btnKbSearch")) $("#btnKbSearch").addEventListener("click", runKnowledgeBaseSearch);
  if ($("#kbSearchInput")) $("#kbSearchInput").addEventListener("keydown", (e) => { if (e.key === "Enter") runKnowledgeBaseSearch(); });
  if ($("#kbSearchScope")) $("#kbSearchScope").addEventListener("change", () => { if (archiveState.searchQuery) runKnowledgeBaseSearch(); });
  if ($("#btnKbClear")) $("#btnKbClear").addEventListener("click", () => {
    $("#kbSearchInput").value = "";
    runKnowledgeBaseSearch();
  });
  if ($("#archiveFilterRow")) $("#archiveFilterRow").addEventListener("click", (e) => {
    const chip = e.target.closest(".filter-chip");
    if (!chip) return;
    $$("#archiveFilterRow .filter-chip").forEach((c) => c.classList.remove("active"));
    chip.classList.add("active");
    archiveState.filter = chip.dataset.filter || "all";
    renderArchiveList();
  });
  if ($("#projectProcessedList")) $("#projectProcessedList").addEventListener("click", (e) => {
    const hit = e.target.closest(".kb-hit-item");
    if (hit) return jumpToKnowledgeHit(hit.dataset.pid, hit.dataset.docid, Number(hit.dataset.segidx), Number(hit.dataset.pdfpage));
    const item = e.target.closest(".archive-doc-item");
    if (item) return jumpToKnowledgeHit(item.dataset.pid, item.dataset.docid, 0, 1);
  });
  $("#btnPauseBatch").addEventListener("click", () => {
    batchCtrl.paused = !batchCtrl.paused;
    $("#btnPauseBatch").textContent = batchCtrl.paused ? "▶ 继续" : "⏸ 暂停";
  });
  $("#btnStopBatch").addEventListener("click", async () => {
    if (!batchCtrl.running) return;
    if (!await window.DocuLabDialog.confirm("确定要立即终止当前的批量处理队列吗？\n\n已完成的页/批次会自动保留，正在处理中的当前请求会立即中断。")) {
      return;
    }
    batchCtrl.stopped = true;
    batchCtrl.paused = false;
    const stopBtn = $("#btnStopBatch");
    if (stopBtn) {
      stopBtn.disabled = true;
      stopBtn.textContent = "正在终止...";
    }
    appendBatchLog("⏹ 已确认终止队列，正在立即中断当前请求...");
    setBatchProgress(null, "⏹ 正在终止批量队列...");
    if (batchCtrl.abortController) {
      try { batchCtrl.abortController.abort(); } catch (_) {}
    }
  });

  const dz = $("#dropZone");
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => { e.preventDefault(); dz.classList.remove("dragover"); if (e.dataTransfer.files.length) handleFilesUpload(e.dataTransfer.files, e.dataTransfer.files.length > 1); });

  $("#btnNewBlankDoc").addEventListener("click", async () => {
    const title = await window.DocuLabDialog.prompt("请输入新文献标题：", "未命名史料笔记");
    if (!title) return;
    const data = await api("/api/documents", {
      method: "POST",
      body: JSON.stringify({
        project_id: state.currentProjectId, title,
        doc_type: $("#docTypeSelect").value,
        source_lang: $("#sourceLangSelect").value,
        target_lang: $("#targetLangSelect").value,
        segments: [{ id: "seg_1", original: "", translation: "", note: "", confidence: "high" }],
      }),
    });
    await loadDocuments(data.document.id);
  });

  let _pendingDocAction = null;

  function openDeleteDocModal(docObj) {
    if (!docObj) return toast("当前没有可删除的文献", "error");
    _pendingDocAction = docObj;
    const hasProcessed = (Array.isArray(docObj.segments) && docObj.segments.length > 0) || Boolean((docObj.notes || "").trim()) || Boolean(docObj.segment_count > 0);
    const hasFile = docObj.has_file !== false;
    $("#deleteDocTargetText").textContent = `确定要处理文献「${docObj.title}」吗？`;
    const chk = $("#chkDeleteProcessedInfo");
    const wrap = $("#deleteDocKeepWrap");
    const hint = $("#deleteDocHint");
    chk.checked = true;
    if (hasProcessed && hasFile) {
      wrap.classList.remove("hidden");
      hint.textContent = "勾选将彻底删除整条文献记录与原件；取消勾选则仅移除导入的原件文件以释放空间，保留全部已识别原文、译文、校注与研究笔记。";
    } else if (!hasFile) {
      wrap.classList.add("hidden");
      hint.textContent = "该文献仅保留文本与研究笔记（已无本地原件），确认后将彻底删除此文献记录。";
    } else {
      wrap.classList.add("hidden");
      hint.textContent = "该文件尚未进行识别或笔记记录，确认后将直接删除原件与文献条目。";
    }
    $("#deleteDocModal").classList.remove("hidden");
  }

  function openMoveDocModal(docObj) {
    if (!docObj) return toast("当前没有可转移的文献", "error");
    const others = state.projects.filter((p) => p.id !== docObj.project_id);
    if (!others.length) {
      return toast("当前只有 1 个研究项目，请先在「项目与领域记忆」中新建一个目标项目", "error");
    }
    _pendingDocAction = docObj;
    $("#moveDocTargetText").textContent = `将文献「${docObj.title}」转移至：`;
    $("#moveTargetProjectSelect").innerHTML = others
      .map((p) => `<option value="${escapeHtml(p.id)}">📁 ${escapeHtml(p.name)}</option>`)
      .join("");
    $("#moveDocModal").classList.remove("hidden");
  }

  const closeDeleteDocModal = () => { $("#deleteDocModal").classList.add("hidden"); _pendingDocAction = null; };
  const closeMoveDocModal = () => { $("#moveDocModal").classList.add("hidden"); _pendingDocAction = null; };

  $("#btnCloseDeleteDoc").addEventListener("click", closeDeleteDocModal);
  $("#btnCancelDeleteDoc").addEventListener("click", closeDeleteDocModal);
  $("#deleteDocModal").addEventListener("click", (e) => { if (e.target.id === "deleteDocModal") closeDeleteDocModal(); });

  $("#btnConfirmDeleteDoc").addEventListener("click", async () => {
    const target = _pendingDocAction;
    if (!target) return;
    const keepWrapHidden = $("#deleteDocKeepWrap").classList.contains("hidden");
    const deleteAll = keepWrapHidden ? true : $("#chkDeleteProcessedInfo").checked;
    const keepNotes = !deleteAll;
    closeDeleteDocModal();
    try {
      await api(`/api/documents/${encodeURIComponent(target.id)}${keepNotes ? "?keep_notes=1" : ""}`, { method: "DELETE" });
      if (!keepNotes && state.currentDocId === target.id) state.currentDocId = null;
      await Promise.all([loadProjects(), loadDocuments(keepNotes ? target.id : null)]);
      if ($("#view-projects").classList.contains("active")) renderProjectsView();
      toast(keepNotes ? `已移除「${target.title}」的原件文件，已识别文本与笔记已完整保留` : `已彻底删除「${target.title}」及全部处理信息`, "success");
    } catch (e) {
      toast(`删除失败：${e.message}`, "error");
    }
  });

  $("#btnCloseMoveDoc").addEventListener("click", closeMoveDocModal);
  $("#btnCancelMoveDoc").addEventListener("click", closeMoveDocModal);
  $("#moveDocModal").addEventListener("click", (e) => { if (e.target.id === "moveDocModal") closeMoveDocModal(); });

  $("#btnConfirmMoveDoc").addEventListener("click", async () => {
    const target = _pendingDocAction;
    const targetPid = $("#moveTargetProjectSelect").value;
    if (!target || !targetPid) return;
    const targetProj = state.projects.find((p) => p.id === targetPid);
    closeMoveDocModal();
    try {
      await api(`/api/documents/${encodeURIComponent(target.id)}`, {
        method: "PUT",
        body: JSON.stringify({ project_id: targetPid }),
      });
      if (state.currentDocId === target.id) state.currentDocId = null;
      await Promise.all([loadProjects(), loadDocuments()]);
      if ($("#view-projects").classList.contains("active")) renderProjectsView();
      toast(`已将「${target.title}」及全部处理信息转移至「${(targetProj && targetProj.name) || "目标项目"}」`, "success");
    } catch (e) {
      toast(`转移失败：${e.message}`, "error");
    }
  });

  function showDocContextMenu(e, docObj) {
    const menu = $("#modelCtxMenu");
    if (!menu || !docObj) return;
    e.preventDefault();
    const curF = getDocFolderName(docObj);
    const allFolders = getAllProjectFolders();
    const folderBtns = allFolders
      .filter((f) => f !== curF)
      .slice(0, 10)
      .map((f) => `<button class="ctx-menu-item" data-act="to-folder" data-folder="${escapeHtml(f)}">📁 归入「${escapeHtml(f)}」</button>`)
      .join("");
    menu.innerHTML = `
      ${curF ? `<button class="ctx-menu-item" data-act="to-folder" data-folder="__ROOT__">↩️ 移出分类（回到书籍与单篇文献）</button>` : ""}
      ${folderBtns}
      <button class="ctx-menu-item" data-act="new-folder-move">➕ 新建分类并归入...</button>
      <div class="ctx-menu-sep"></div>
      <button class="ctx-menu-item" data-act="move">📂 转移到其他项目...</button>
      <div class="ctx-menu-sep"></div>
      <button class="ctx-menu-item danger" data-act="del">🗑️ 删除「${escapeHtml(docObj.title)}」...</button>
    `;
    menu.classList.remove("hidden");
    const x = Math.min(e.clientX, window.innerWidth - menu.offsetWidth - 10);
    const y = Math.min(e.clientY, window.innerHeight - menu.offsetHeight - 10);
    menu.style.left = `${Math.max(8, x)}px`;
    menu.style.top = `${Math.max(8, y)}px`;
    menu.onclick = async (ev) => {
      const btn = ev.target.closest(".ctx-menu-item");
      if (!btn) return;
      ev.stopPropagation();
      menu.classList.add("hidden");
      if (btn.dataset.act === "to-folder") {
        await moveDocToFolder(docObj.id, btn.dataset.folder || "__ROOT__");
      } else if (btn.dataset.act === "new-folder-move") {
        const fname = await createDocFolderInteractive();
        if (fname) await moveDocToFolder(docObj.id, fname);
      } else if (btn.dataset.act === "move") openMoveDocModal(docObj);
      else if (btn.dataset.act === "del") openDeleteDocModal(docObj);
    };
  }

  if ($("#docPickerBtn")) {
    $("#docPickerBtn").addEventListener("contextmenu", (e) => {
      if (!state.currentDoc) return;
      showDocContextMenu(e, state.currentDoc);
    });
  }
  if ($("#docPickerList")) {
    $("#docPickerList").addEventListener("contextmenu", (e) => {
      const item = e.target.closest(".doc-picker-item");
      if (!item || !item.dataset.docid) return;
      const docObj = state.documents.find((d) => d.id === item.dataset.docid);
      if (docObj) showDocContextMenu(e, docObj);
    });
  }

  if ($("#projectProcessedList")) {
    $("#projectProcessedList").addEventListener("contextmenu", (e) => {
      const card = e.target.closest(".archive-doc-item");
      if (!card) return;
      const docObj = (archiveState.docs || []).find((d) => d.id === card.dataset.docid);
      if (docObj) showDocContextMenu(e, docObj);
    });
  }

  $("#btnDeleteDoc").addEventListener("click", () => {
    openDeleteDocModal(state.currentDoc);
  });

  // Viewer
  $("#btnZoomIn").addEventListener("click", () => { state.viewer.zoom = Math.min(3, state.viewer.zoom + 0.2); applyViewerTransform(); });
  $("#btnZoomOut").addEventListener("click", () => { state.viewer.zoom = Math.max(0.4, state.viewer.zoom - 0.2); applyViewerTransform(); });
  $("#btnRotate").addEventListener("click", () => { state.viewer.rotate = (state.viewer.rotate + 90) % 360; applyViewerTransform(); });
  $("#btnContrast").addEventListener("click", () => { state.viewer.highContrast = !state.viewer.highContrast; applyViewerTransform(); });
  $("#btnResetView").addEventListener("click", resetViewerTransform);
  const onPdfPageFlipped = jumpToPdfPageAndSync;
  const onFolderImageFlipped = jumpToFolderImage;
  if ($("#btnPdfScrollMode")) {
    $("#btnPdfScrollMode").addEventListener("click", async () => {
      if (!state.viewer.isPdf || !state.viewer.pdfDoc) return;
      state.viewer.pdfScrollMode = !state.viewer.pdfScrollMode;
      try { localStorage.setItem("ss_pdf_scroll_mode", state.viewer.pdfScrollMode ? "1" : "0"); } catch (_) {}
      await mountCurrentPdfInViewer(state.viewer.pdfPage || 1);
      toast(state.viewer.pdfScrollMode ? "已切换为 PDF 连续滚动模式" : "已切换为 PDF 单页浏览模式", "info");
    });
  }
  if ($("#pdfPageInput")) {
    const commitPdfJump = () => {
      const val = parseInt($("#pdfPageInput").value, 10);
      if (isNaN(val)) return;
      if (state.viewer.isPdf) {
        onPdfPageFlipped(val);
      } else {
        const sib = getCurrentFolderSiblings(state.currentDoc);
        if (state.currentDoc && state.currentDoc.has_file && sib.docs.length > 1 && sib.index >= 0) {
          onFolderImageFlipped(val);
        } else {
          const total = ((state.currentDoc && state.currentDoc.segments) || []).length;
          if (total > 0) switchToSegment(Math.max(0, Math.min(val - 1, total - 1)), { syncPdf: true });
        }
      }
    };
    $("#pdfPageInput").addEventListener("change", commitPdfJump);
    $("#pdfPageInput").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); commitPdfJump(); $("#pdfPageInput").blur(); } });
    $("#pdfPageInput").addEventListener("click", (e) => e.stopPropagation());
  }

  // Left viewer Ctrl/Cmd + Wheel zoom, continuous-PDF scroll sync & drag-to-pan (when not in crop mode)
  // Flush reading position reliably before tab close / page hide / reboot
  const flushOnLeave = () => saveLastSession(true);
  window.addEventListener("pagehide", flushOnLeave);
  window.addEventListener("beforeunload", flushOnLeave);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") flushOnLeave();
  });

  const viewerWrap = $("#dropZone");
  if (viewerWrap) {
    const markManualScroll = () => { state.viewer.userManualScrolled = true; };
    viewerWrap.addEventListener("wheel", markManualScroll, { passive: true });
    viewerWrap.addEventListener("pointerdown", markManualScroll, { passive: true });
    viewerWrap.addEventListener("touchstart", markManualScroll, { passive: true });
    let _pdfScrollSyncTimer = null;
    viewerWrap.addEventListener("scroll", () => {
      if (!isPdfContinuousActive()) return;
      if (Date.now() < (state.viewer.pdfProgrammaticScrollUntil || 0)) return;
      if (_pdfScrollSyncTimer) clearTimeout(_pdfScrollSyncTimer);
      _pdfScrollSyncTimer = setTimeout(async () => {
        if (!isPdfContinuousActive()) return;
        const anchorY = viewerWrap.scrollTop + viewerWrap.clientHeight * 0.32;
        let bestPage = state.viewer.pdfPage || 1;
        let bestDist = Infinity;
        for (const [p, entry] of state.viewer.pdfScrollPages.entries()) {
          const top = entry.wrap.offsetTop;
          const mid = top + entry.wrap.offsetHeight * 0.5;
          if (anchorY >= top && anchorY <= top + entry.wrap.offsetHeight) {
            bestPage = p;
            break;
          }
          const dist = Math.abs(mid - anchorY);
          if (dist < bestDist) { bestDist = dist; bestPage = p; }
        }
        if (bestPage !== state.viewer.pdfPage) {
          state.viewer.pdfPage = bestPage;
          highlightCurrentScrollPage(bestPage);
          updateViewerPageControls();
          saveLastSession();
          syncRightPaneToPdfPage(bestPage);
        }
      }, 90);
    }, { passive: true });

    viewerWrap.addEventListener("wheel", (e) => {
      if (!(e.ctrlKey || e.metaKey) || !state.currentDoc || !state.currentDoc.has_file) return;
      e.preventDefault();
      const delta = e.deltaY < 0 ? 0.15 : -0.15;
      state.viewer.zoom = Math.max(0.4, Math.min(3.0, state.viewer.zoom + delta));
      applyViewerTransform();
    }, { passive: false });

    let panState = null;
    viewerWrap.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || viewerWrap.classList.contains("crop-active") || e.target.closest("button,input")) return;
      if (viewerWrap.scrollWidth <= viewerWrap.clientWidth && viewerWrap.scrollHeight <= viewerWrap.clientHeight) return;
      panState = { x: e.clientX, y: e.clientY, sl: viewerWrap.scrollLeft, st: viewerWrap.scrollTop };
      viewerWrap.classList.add("is-panning");
    });
    window.addEventListener("mousemove", (e) => {
      if (!panState) return;
      viewerWrap.scrollLeft = panState.sl - (e.clientX - panState.x);
      viewerWrap.scrollTop = panState.st - (e.clientY - panState.y);
    });
    window.addEventListener("mouseup", () => {
      if (!panState) return;
      panState = null;
      viewerWrap.classList.remove("is-panning");
    });
  }

  // v3.9.0: Split OCR combo dropdown menu
  const ocrSplitBtn = $("#btnOcrSplitMenu");
  const ocrActionMenu = $("#ocrActionMenu");
  if (ocrSplitBtn && ocrActionMenu) {
    ocrSplitBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      ocrActionMenu.classList.toggle("hidden");
    });
    ocrActionMenu.addEventListener("click", () => ocrActionMenu.classList.add("hidden"));
    document.addEventListener("click", () => ocrActionMenu.classList.add("hidden"));
  }
  if ($("#btnReocrCompare")) {
    $("#btnReocrCompare").addEventListener("click", openReocrCompareModal);
  }
  const closeReocrModal = () => { if ($("#reocrModelModal")) $("#reocrModelModal").classList.add("hidden"); };
  if ($("#btnCloseReocrModal")) $("#btnCloseReocrModal").addEventListener("click", closeReocrModal);
  if ($("#btnCancelReocrModal")) $("#btnCancelReocrModal").addEventListener("click", closeReocrModal);
  if ($("#btnConfirmReocrModal")) {
    $("#btnConfirmReocrModal").addEventListener("click", () => {
      const val = ($("#reocrModelSelect") && $("#reocrModelSelect").value) || "";
      const sep = val.indexOf("::");
      if (sep < 0) return toast("请选择一个有效的模型", "error");
      const providerId = val.slice(0, sep);
      const modelId = val.slice(sep + 2);
      closeReocrModal();
      triggerOcr(false, { providerId, modelId, autoOpenDiff: true });
    });
  }

  // Silent 2-second debounced auto-save (unified with scheduleAutoSaveV36 to avoid duplicate saves)
  const scheduleAutoSave = () => {
    scheduleAutoSaveV36();
  };

  // Global scholarly keyboard shortcuts (Cmd/Ctrl+S save, Alt+Left/Right flip page or folder image, Esc close)
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
      if ($("#view-workbench").classList.contains("active") && state.currentDoc) {
        e.preventDefault();
        if (_autoSaveTimer) clearTimeout(_autoSaveTimer);
        saveCurrentDocument(false);
      }
    } else if (e.altKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
      if (!$("#view-workbench").classList.contains("active")) return;
      e.preventDefault();
      if (state.viewer.isPdf) {
        const next = e.key === "ArrowLeft" ? state.viewer.pdfPage - 1 : state.viewer.pdfPage + 1;
        if (next >= 1 && next <= state.viewer.pdfTotal) onPdfPageFlipped(next);
      } else {
        const sib = getCurrentFolderSiblings(state.currentDoc);
        if (sib.docs.length > 1 && sib.index >= 0) {
          const nextOne = e.key === "ArrowLeft" ? sib.index : sib.index + 2;
          if (nextOne >= 1 && nextOne <= sib.docs.length) onFolderImageFlipped(nextOne);
        } else {
          const total = ((state.currentDoc && state.currentDoc.segments) || []).length;
          const next = e.key === "ArrowLeft" ? state.activeSegIndex - 1 : state.activeSegIndex + 1;
          if (next >= 0 && next < total) switchToSegment(next, { syncPdf: true });
        }
      }
    } else if (e.key === "Escape") {
      if (docPickerState.open) closeDocPicker();
      if (modelPickerState.openKind) closeModelPickers();
      if (ocrActionMenu) ocrActionMenu.classList.add("hidden");
      if ($("#annCommentPopover")) $("#annCommentPopover").classList.add("hidden");
      if ($("#selColorPopover")) $("#selColorPopover").classList.add("hidden");
      if (!$("#batchModal").classList.contains("hidden") && batchCtrl.running) {
        minimizeBatchToBackground(false);
      }
      $$(".modal-backdrop:not(.hidden)").forEach((m) => m.classList.add("hidden"));
      if ($("#btnCropMode") && $("#btnCropMode").classList.contains("active")) $("#btnCropMode").click();
    }
  });

  // Processed page navigation bar (switches both right view and left PDF page)
  $("#pageNavPills").addEventListener("click", (e) => {
    const pill = e.target.closest(".page-pill");
    if (pill) switchToSegment(Number(pill.dataset.idx), { syncPdf: true });
  });
  $("#btnPrevSeg").addEventListener("click", () => {
    if (state.viewer.isPdf) {
      if (state.viewer.pdfPage > 1) onPdfPageFlipped(state.viewer.pdfPage - 1);
      return;
    }
    const sib = getCurrentFolderSiblings(state.currentDoc);
    if (state.currentDoc && state.currentDoc.has_file && sib.docs.length > 1 && sib.index > 0) {
      onFolderImageFlipped(sib.index);
      return;
    }
    if (state.activeSegIndex > 0) switchToSegment(state.activeSegIndex - 1, { syncPdf: true });
  });
  $("#btnNextSeg").addEventListener("click", () => {
    if (state.viewer.isPdf) {
      if (state.viewer.pdfPage < state.viewer.pdfTotal) onPdfPageFlipped(state.viewer.pdfPage + 1);
      return;
    }
    const sib = getCurrentFolderSiblings(state.currentDoc);
    if (state.currentDoc && state.currentDoc.has_file && sib.docs.length > 1 && sib.index >= 0 && sib.index < sib.docs.length - 1) {
      onFolderImageFlipped(sib.index + 2);
      return;
    }
    const total = ((state.currentDoc && state.currentDoc.segments) || []).length;
    if (state.activeSegIndex < total - 1) switchToSegment(state.activeSegIndex + 1, { syncPdf: true });
  });

  // Live binding + silent auto-save of page notes, personal research notes, text & metadata
  $("#activeSegNoteInput").addEventListener("input", () => { syncActiveSegmentToState(); scheduleAutoSave(); });
  $("#docNotesInput").addEventListener("input", () => {
    syncActiveSegmentToState();
    renderPageNavBar();
    scheduleAutoSave();
  });
  $("#segmentsContainer").addEventListener("input", () => { syncActiveSegmentToState(); scheduleAutoSave(); });
  ["#docTitleInput", "#docEraInput", "#docCitationInput"].forEach((sel) => {
    if ($(sel)) $(sel).addEventListener("input", scheduleAutoSave);
  });

  // Parallel segments
  $$(".seg-tab").forEach((t) => t.addEventListener("click", () => {
    $$(".seg-tab").forEach((x) => x.classList.remove("active"));
    t.classList.add("active");
    state.viewMode = t.dataset.mode;
    $("#segmentsContainer").className = `segments-container mode-${state.viewMode}`;
  }));

  const deleteSegmentAtIndex = async (delIdx) => {
    if (!state.currentDoc) return;
    const segs = collectSegmentsFromDOM();
    if (delIdx < 0 || delIdx >= segs.length) return;
    const target = segs[delIdx];
    const label = getSegLabel(target, delIdx);
    const hasContent = Boolean((target.original || "").trim() || (target.translation || "").trim() || (target.user_note || "").trim());
    if (hasContent && !await window.DocuLabDialog.confirm(`确定删除「${label}」的原文、译文与笔记吗？`)) return;
    segs.splice(delIdx, 1);
    state.currentDoc.segments = segs;
    state.activeSegIndex = Math.max(0, Math.min(state.activeSegIndex, segs.length - 1));
    renderSegments();
    try {
      await saveCurrentDocument(true);
      toast(`已删除「${label}」并自动保存`, "success");
    } catch (e) {
      toast(`删除保存失败：${e.message}`, "error");
    }
  };

  if ($("#pageNavPills")) {
    $("#pageNavPills").addEventListener("contextmenu", (e) => {
      const pill = e.target.closest(".page-pill");
      const menu = $("#modelCtxMenu");
      if (!pill || !menu || !state.currentDoc) return;
      e.preventDefault();
      const idx = Number(pill.dataset.idx);
      const segs = state.currentDoc.segments || [];
      const label = segs[idx] ? getSegLabel(segs[idx], idx) : `第 ${idx + 1} 页`;
      menu.innerHTML = `<button class="ctx-menu-item danger" data-act="del-seg">🗑️ 删除「${escapeHtml(label)}」</button>`;
      menu.classList.remove("hidden");
      const x = Math.min(e.clientX, window.innerWidth - menu.offsetWidth - 10);
      const y = Math.min(e.clientY, window.innerHeight - menu.offsetHeight - 10);
      menu.style.left = `${Math.max(8, x)}px`;
      menu.style.top = `${Math.max(8, y)}px`;
      menu.onclick = (ev) => {
        const btn = ev.target.closest(".ctx-menu-item");
        if (!btn) return;
        ev.stopPropagation();
        menu.classList.add("hidden");
        if (btn.dataset.act === "del-seg") deleteSegmentAtIndex(idx);
      };
    });
  }

  $("#btnAddSegment").addEventListener("click", async () => {
    if (!state.currentDoc) return;
    const segs = collectSegmentsFromDOM();
    let maxCustom = 0;
    segs.forEach((s) => {
      const m = String(s.custom_label || "").match(/新增第\s*(\d+)\s*页/);
      if (m) maxCustom = Math.max(maxCustom, Number(m[1]));
      else if (s.is_custom) maxCustom += 1;
    });
    const nextNum = maxCustom + 1;
    const customLabel = `新增第 ${nextNum} 页`;
    segs.push({
      id: `custom_${Date.now()}`,
      original: "",
      translation: "",
      note: "",
      user_note: "",
      pdf_page: null,
      is_custom: true,
      custom_label: customLabel,
      confidence: "high",
      source_ref: `${state.currentDoc.title || "文献"} · ${customLabel}`,
    });
    state.currentDoc.segments = segs;
    state.activeSegIndex = segs.length - 1;
    renderSegments();
    try {
      await saveCurrentDocument(true);
      toast(`已添加「${customLabel}」`, "success");
    } catch (_) {}
  });

  $("#segmentsContainer").addEventListener("click", (e) => {
    if (e.target.closest(".btn-quick-ocr-page")) return triggerOcr(true);
    const polishBtn = e.target.closest(".btn-polish-seg");
    if (polishBtn) return polishSingleSegment(Number(polishBtn.dataset.index));
    const delBtn = e.target.closest(".btn-del-seg");
    if (delBtn && state.currentDoc) {
      deleteSegmentAtIndex(Number(delBtn.dataset.index));
    }
  });

  $("#btnSaveMeta").addEventListener("click", () => saveCurrentDocument(false));
  $("#btnSaveSegments").addEventListener("click", () => saveCurrentDocument(false));

  // AI Actions
  $("#btnOcrAndTranslate").addEventListener("click", () => triggerOcr(true));
  $("#btnOcrOnly").addEventListener("click", () => triggerOcr(false));
  $("#btnProofreadOcr").addEventListener("click", triggerProofreadOcr);
  $("#btnTranslateOnly").addEventListener("click", triggerTranslateOnly);
  $("#btnExtractEntities").addEventListener("click", triggerExtractEntities);
  if ($("#btnToggleEntities")) {
    $("#btnToggleEntities").addEventListener("click", () => {
      const chipsEl = $("#entityChips");
      const btn = $("#btnToggleEntities");
      const nowHidden = chipsEl.classList.toggle("hidden");
      const cnt = btn.dataset.count || "";
      btn.textContent = nowHidden ? `🏷️ 展开实体 (${cnt}) ▾` : `🏷️ 收起实体 (${cnt}) ▴`;
    });
  }
  if ($("#entityChips")) {
    $("#entityChips").addEventListener("click", async (e) => {
      const chip = e.target.closest(".entity-chip");
      if (!chip || !chip.dataset.val) return;
      const rawVal = chip.dataset.val;
      if (entityNavState.rawVal === rawVal && entityNavState.matches.length) {
        return jumpToEntityMatch(entityNavState.idx + 1);
      }
      const matches = findEntityOccurrences(rawVal);
      $$("#entityChips .entity-chip.active-entity").forEach((el) => el.classList.remove("active-entity"));
      chip.classList.add("active-entity");
      if (!matches.length) {
        clearEntityJumpBar();
        toast(`未在当前已处理页面中直接匹配到「${rawVal.split(/[（(]/)[0].trim()}」`, "info");
        return;
      }
      entityNavState.rawVal = rawVal;
      entityNavState.matches = matches;
      entityNavState.idx = 0;
      await jumpToEntityMatch(0);
    });
  }
  if ($("#btnEntityPrev")) $("#btnEntityPrev").addEventListener("click", () => jumpToEntityMatch(entityNavState.idx - 1));
  if ($("#btnEntityNext")) $("#btnEntityNext").addEventListener("click", () => jumpToEntityMatch(entityNavState.idx + 1));
  if ($("#btnEntityJumpClose")) $("#btnEntityJumpClose").addEventListener("click", clearEntityJumpBar);
  if ($("#btnEntityCopy")) {
    $("#btnEntityCopy").addEventListener("click", async () => {
      if (!entityNavState.rawVal) return;
      try {
        await navigator.clipboard.writeText(entityNavState.rawVal);
        toast(`已复制实体「${entityNavState.rawVal}」`, "info");
      } catch (_) {}
    });
  }

  // QA Drawer toggle + synced draggable splitter (closing restores parallel pane full width)
  const setQaDrawerOpen = (open) => {
    const drawer = $("#qaDrawer");
    const splitQa = $("#splitParallelQa");
    if (!drawer) return;
    drawer.classList.toggle("hidden", !open);
    if (splitQa) splitQa.classList.toggle("hidden", !open);
    if (open) {
      try {
        const savedQaW = parseFloat(localStorage.getItem("ss_qa_width_px"));
        if (savedQaW >= 260 && savedQaW <= 900) drawer.style.width = `${Math.round(savedQaW)}px`;
      } catch (_) {}
    }
  };
  $("#btnToggleQa").addEventListener("click", () => setQaDrawerOpen($("#qaDrawer").classList.contains("hidden")));
  $("#btnCloseQa").addEventListener("click", () => setQaDrawerOpen(false));

  // Custom brand logo upload
  if ($("#btnUploadBrandLogo") && $("#brandLogoFileInput")) {
    $("#btnUploadBrandLogo").addEventListener("click", () => $("#brandLogoFileInput").click());
    $("#brandLogoFileInput").addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = "";
      if (!file) return;
      try {
        const b64 = await new Promise((resolve, reject) => {
          const r = new FileReader();
          r.onload = () => { const s = String(r.result || ""); resolve(s.includes(",") ? s.split(",")[1] : s); };
          r.onerror = reject;
          r.readAsDataURL(file);
        });
        await api("/api/brand-logo", { method: "POST", body: JSON.stringify({ image_b64: b64, mime_type: file.type || "image/png" }) });
        const ts = Date.now();
        if ($("#brandLogoImg")) $("#brandLogoImg").src = `/api/brand-logo?t=${ts}`;
        if ($("#appFavicon")) $("#appFavicon").href = `/api/brand-logo?t=${ts}`;
        toast("平台 Logo 头像已更新！", "success");
      } catch (err) {
        toast(`更换头像失败：${err.message}`, "error");
      }
    });
  }
  $("#btnSendQa").addEventListener("click", () => sendQaQuestion());
  $("#qaInput").addEventListener("keydown", (e) => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter") sendQaQuestion(); });
  $$(".chip-btn[data-q]").forEach((c) => c.addEventListener("click", () => sendQaQuestion(c.dataset.q)));

  // Export & Quick Obsidian
  $("#btnQuickObsidian").addEventListener("click", async () => {
    if (!state.currentDoc) return toast("请先选择文献", "error");
    await saveCurrentDocument(true);
    if (state.settings.obsidian_vault_path) {
      try {
        const res = await api("/api/obsidian/sync", { method: "POST", body: JSON.stringify({ document_id: state.currentDoc.id }) });
        if (res.mode === "unchanged") {
          toast(`当前页与个人研究笔记已同步至 ${res.note_filename}，未重复累加`, "info");
        } else if (res.mode === "updated") {
          toast(`已更新本页及个人研究笔记至 Obsidian：${res.note_filename}（其余页面完整保留）`, "success");
        } else if (res.mode === "appended") {
          toast(`已累加同步至 Obsidian：${res.note_filename}（原有内容已完整保留）`, "success");
        } else {
          toast(`已写入 Obsidian：${res.saved_path}`, "success");
        }
      } catch (e) {
        toast(e.message, "error");
        switchView("obsidian");
      }
    } else {
      switchView("obsidian");
    }
  });

  $("#btnExportMenu").addEventListener("click", () => { if (state.currentDoc) $("#exportModal").classList.remove("hidden"); });
  $("#btnCloseExport").addEventListener("click", () => $("#exportModal").classList.add("hidden"));
  $("#exportModal").addEventListener("click", (e) => { if (e.target.id === "exportModal") $("#exportModal").classList.add("hidden"); });
  $$(".export-card").forEach((c) => c.addEventListener("click", async () => {
    const tpl = state.settings.obsidian_template || "table";
    if (c.dataset.fmt === "project_md") {
      if (state.currentDoc) await saveCurrentDocument(true);
      window.location.href = `/api/projects/${encodeURIComponent(state.currentProjectId)}/export?template=${tpl}`;
      $("#exportModal").classList.add("hidden");
      return;
    }
    if (!state.currentDoc) return;
    await saveCurrentDocument(true);
    window.location.href = `/api/documents/${encodeURIComponent(state.currentDoc.id)}/export?format=${c.dataset.fmt}&template=${tpl}`;
    $("#exportModal").classList.add("hidden");
  }));

  // Projects
  $("#projectListCol").addEventListener("click", (e) => {
    const item = e.target.closest(".project-item-card");
    if (item) { state.selectedProjectEditId = item.dataset.pid; renderProjectsView(); }
  });
  $("#btnCreateProject").addEventListener("click", async () => {
    const name = await window.DocuLabDialog.prompt("请输入新研究项目名称：", "新史料专题");
    if (!name) return;
    const data = await api("/api/projects", { method: "POST", body: JSON.stringify({ name }) });
    await loadProjects();
    state.selectedProjectEditId = data.project.id;
    state.currentProjectId = data.project.id;
    renderProjectSelect(); renderProjectsView(); await loadDocuments();
    toast("项目已创建", "success");
  });
  $("#btnAddGlossaryRow").addEventListener("click", () => {
    const cur = collectGlossaryFromDOM(); cur.push({ source: "", target: "", note: "" }); renderGlossaryRows(cur);
  });
  $("#glossaryTableBody").addEventListener("click", (e) => {
    const btn = e.target.closest(".btn-del-glossary");
    if (!btn) return;
    const cur = collectGlossaryFromDOM(); cur.splice(Number(btn.dataset.idx), 1); renderGlossaryRows(cur);
  });
  $("#btnSaveProject").addEventListener("click", async () => {
    await api(`/api/projects/${encodeURIComponent(state.selectedProjectEditId)}`, {
      method: "PUT",
      body: JSON.stringify({
        name: $("#projNameInput").value.trim(),
        era: $("#projEraInput").value.trim(),
        description: $("#projDescInput").value.trim(),
        domain_memory: $("#projMemoryInput").value,
        glossary: collectGlossaryFromDOM(),
      }),
    });
    await loadProjects(); renderProjectSelect(); renderProjectsView();
    toast("项目记忆与术语表已保存", "success");
  });
  $("#btnDeleteProject").addEventListener("click", async () => {
    if (state.projects.length <= 1) return toast("至少保留一个研究项目", "error");
    if (!await window.DocuLabDialog.confirm("确定删除该项目及其下所有文献吗？")) return;
    await api(`/api/projects/${encodeURIComponent(state.selectedProjectEditId)}`, { method: "DELETE" });
    await loadProjects();
    state.currentProjectId = state.projects[0].id;
    state.selectedProjectEditId = state.projects[0].id;
    renderProjectSelect(); renderProjectsView(); await loadDocuments();
    toast("项目已删除", "success");
  });

  // Obsidian
  $("#obsTemplate").addEventListener("change", refreshObsidianPreview);
  $("#btnRefreshObsPreview").addEventListener("click", refreshObsidianPreview);
  $("#btnSaveObsidianConfig").addEventListener("click", async () => {
    const res = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        obsidian_vault_path: $("#obsVaultPath").value.trim(),
        obsidian_subfolder: $("#obsSubfolder").value.trim(),
        obsidian_template: $("#obsTemplate").value,
        obsidian_copy_image: $("#obsCopyImage").checked ? "true" : "false",
        obsidian_append_mode: $("#obsAppendMode").checked ? "true" : "false",
        obsidian_custom_note_name: $("#obsCustomNoteName").value.trim(),
        obsidian_notes_only: $("#obsNotesOnly") && $("#obsNotesOnly").checked ? "true" : "false",
        obsidian_attachments_dir: ($("#obsAttachmentsDir")?.value || "attachments").trim() || "attachments",
      }),
    });
    state.settings = res.settings;
    toast("Obsidian 配置已保存", "success");
  });
  $("#btnObsWriteVault").addEventListener("click", async () => {
    if (!state.currentDoc) return toast("请先选择文献", "error");
    await saveCurrentDocument(true);
    try {
      const res = await api("/api/obsidian/sync", {
        method: "POST",
        body: JSON.stringify({
          document_id: state.currentDoc.id,
          vault_path: $("#obsVaultPath").value.trim(),
          subfolder: $("#obsSubfolder").value.trim(),
          template: $("#obsTemplate").value,
          copy_image: $("#obsCopyImage").checked,
          append_mode: $("#obsAppendMode").checked,
          custom_note_name: $("#obsCustomNoteName").value.trim(),
          notes_only: $("#obsNotesOnly") ? $("#obsNotesOnly").checked : false,
          attachments_dir: ($("#obsAttachmentsDir")?.value || "attachments").trim() || "attachments",
        }),
      });
      const b = $("#obsSyncResult");
      b.classList.remove("hidden");
      const modeText = res.mode === "unchanged" ? "内容已同步过（未重复累加）" : (res.mode === "appended" ? "已累加同步（保留历史记录）" : "已写入 Obsidian");
      b.innerHTML = `✅ ${modeText}：<strong>${escapeHtml(res.saved_path)}</strong> · <a href="${escapeHtml(res.obsidian_uri)}" style="color:#0369a1;font-weight:700;">在 Obsidian 中打开 ↗</a>`;
      toast(res.mode === "unchanged" ? "当前内容与研究笔记已同步过，未重复累加" : `${modeText}：${res.note_filename || ""}`, res.mode === "unchanged" ? "info" : "success");
      if (state.currentDoc && res.last_synced_at) { state.currentDoc.last_synced_at = res.last_synced_at; if (typeof updateObsidianSyncStatusHint === "function") updateObsidianSyncStatusHint(); }
    } catch (e) { toast(e.message, "error"); }
  });
  $("#btnObsOpenUri").addEventListener("click", () => { if ($("#btnObsOpenUri").dataset.uri) window.location.href = $("#btnObsOpenUri").dataset.uri; });
  $("#btnObsCopyMd").addEventListener("click", async () => { await navigator.clipboard.writeText($("#obsPreviewCode").textContent); toast("已复制 Markdown", "success"); });
  $("#btnObsDownloadMd").addEventListener("click", () => { if (state.currentDoc) window.location.href = `/api/documents/${encodeURIComponent(state.currentDoc.id)}/export?format=markdown&template=${$("#obsTemplate").value}`; });

  // Network & Providers
  $("#proxyModeSelect").addEventListener("change", () => {
    $("#customProxyInput").classList.toggle("hidden", $("#proxyModeSelect").value !== "custom");
  });
  $("#btnSaveAppBranding").addEventListener("click", async () => {
    const app_name = ($("#appNameInput").value || "").trim() || "史师傅厨房";
    const app_subtitle = ($("#appSubtitleInput").value || "").trim() || "AI 史料研读工作台";
    const res = await api("/api/settings", { method: "POST", body: JSON.stringify({ app_name, app_subtitle }) });
    state.settings = res.settings;
    applyAppBranding();
    toast(`平台名称已更新为「${app_name}」`, "success");
  });
  $("#btnSaveNetSettings").addEventListener("click", async () => {
    const res = await api("/api/settings", { method: "POST", body: JSON.stringify(getCurrentNetOpts()) });
    state.settings = res.settings;
    toast("网络与代理设置已保存", "success");
  });

  $("#providerSearch").addEventListener("input", renderProvidersView);
  $("#providerList").addEventListener("click", (e) => {
    const row = e.target.closest(".provider-row");
    if (row) { state.selectedProviderId = row.dataset.id; renderProvidersView(); }
  });
  $("#provBaseUrl").addEventListener("input", updateEndpointPreview);
  $("#provApiType").addEventListener("change", updateEndpointPreview);
  if ($("#provProxyMode")) {
    $("#provProxyMode").addEventListener("change", () => {
      if ($("#provCustomProxy")) $("#provCustomProxy").classList.toggle("hidden", $("#provProxyMode").value !== "custom");
    });
  }
  $("#btnToggleKeyVis").addEventListener("click", () => { const i = $("#provApiKey"); i.type = i.type === "password" ? "text" : "password"; });

  if ($("#provEnabledToggle")) {
    $("#provEnabledToggle").addEventListener("change", async () => {
      const p = state.providers.find((x) => x.id === state.selectedProviderId);
      if (!p) return;
      await saveAndActivateCurrentProvider(false);
      const isOn = $("#provEnabledToggle").checked;
      toast(isOn ? `已启用「${p.name}」` : `已停用「${p.name}」（左侧栏与换模型列表已隐藏）`, "info");
    });
  }

  $("#btnSaveProvider").addEventListener("click", async () => {
    const switched = await saveAndActivateCurrentProvider(false);
    toast(switched ? "已保存并更新默认模型" : "服务商配置已保存", "success");
  });

  $("#btnTestProvider").addEventListener("click", async () => {
    const p = state.providers.find((x) => x.id === state.selectedProviderId);
    if (!p) return;
    const modelId = $("#testModelSelect").value || (p.models[0] && p.models[0].id) || "";
    const testProv = {
      ...p,
      minicpm_device: $("#miniDevice").value,
      api_key: $("#provApiKey").value.trim(),
      base_url: $("#provBaseUrl").value.trim(),
      api_type: $("#provApiType").value,
      proxy_mode: $("#provProxyMode") ? $("#provProxyMode").value : (p.proxy_mode || "inherit"),
      custom_proxy: $("#provCustomProxy") ? $("#provCustomProxy").value.trim() : (p.custom_proxy || ""),
    };
    const stEl = $("#testConnStatus");
    stEl.className = "test-status";
    stEl.textContent = p.id === "minicpm" ? "正在准备组件并识别样图，首次使用请查看终端进度…" : `正在测试连接模型 ${modelId || "(未选模型)"}...`;
    stEl.classList.remove("hidden");
    try {
      const res = await api("/api/providers/test", {
        method: "POST",
        body: JSON.stringify({ provider: testProv, model_id: modelId, net_opts: getCurrentNetOpts() }),
      });
      if (p.id !== state.selectedProviderId || testProv.api_key !== $("#provApiKey").value.trim() ||
          (p.id === "minicpm" && testProv.minicpm_device !== $("#miniDevice").value)) return;
      if (res.ok) {
        const switched = await saveAndActivateCurrentProvider(true, modelId);
        const el = $("#testConnStatus");
        el.className = "test-status ok";
        el.textContent = `✅ ${res.message}${switched ? "（已保存并更新默认模型）" : "（已自动保存配置）"}`;
        el.classList.remove("hidden");
        toast(p.id === "minicpm" ? "本机识别测试通过，设置已保存" : "API 连接测试通过并已自动保存！", "success");
      } else {
        stEl.className = "test-status err";
        stEl.textContent = `❌ ${res.message}`;
      }
    } catch (e) {
      stEl.className = "test-status err";
      stEl.textContent = `❌ ${e.message}`;
    }
  });

  $("#btnFetchModels").addEventListener("click", async () => {
    const p = state.providers.find((x) => x.id === state.selectedProviderId);
    if (!p) return;
    const draftProv = {
      ...p,
      api_key: $("#provApiKey").value.trim(),
      base_url: $("#provBaseUrl").value.trim(),
      api_type: $("#provApiType").value,
      proxy_mode: $("#provProxyMode") ? $("#provProxyMode").value : (p.proxy_mode || "inherit"),
      custom_proxy: $("#provCustomProxy") ? $("#provCustomProxy").value.trim() : (p.custom_proxy || ""),
    };
    showLoading("正在拉取远程模型列表...");
    try {
      const res = await api("/api/providers/fetch-models", {
        method: "POST",
        body: JSON.stringify({
          provider: draftProv,
          net_opts: getCurrentNetOpts(),
        }),
      });
      if (state.selectedProviderId !== p.id) return;
      const fetched = res.models || [];
      if (!fetched.length) return toast("远程未返回可用模型", "error");
      const existing = new Set((p.models || []).map((m) => m.id));
      const merged = [...(p.models || []), ...fetched.filter((m) => !existing.has(m.id))];
      if (p.id === "xmu") draftProv.enabled = !!draftProv.api_key;
      await api("/api/providers", { method: "POST", body: JSON.stringify({ ...draftProv, models: merged }) });
      await loadProviders();
      renderProvidersView();
      toast(`已拉取并添加 ${fetched.length} 个模型（API Key 与地址已自动保存）`, "success");
    } catch (e) { toast(e.message, "error"); } finally { hideLoading(); }
  });

  $("#btnAddModelModal").addEventListener("click", async () => {
    const p = state.providers.find((x) => x.id === state.selectedProviderId);
    if (!p) return;
    const mid = await window.DocuLabDialog.prompt("请输入模型 ID（如 gpt-4o、claude-sonnet-4-20250514、gemini-2.5-pro、qwen-vl-max-latest）：");
    if (!mid || !mid.trim()) return;
    const vision = await window.DocuLabDialog.confirm("该模型是否支持图像/视觉识别（OCR/手写体）？\n「确定」= 支持视觉，「取消」= 纯文本模型");
    const draftProv = {
      ...p,
      api_key: $("#provApiKey").value.trim(),
      base_url: $("#provBaseUrl").value.trim(),
      api_type: $("#provApiType").value,
      proxy_mode: $("#provProxyMode") ? $("#provProxyMode").value : (p.proxy_mode || "inherit"),
      custom_proxy: $("#provCustomProxy") ? $("#provCustomProxy").value.trim() : (p.custom_proxy || ""),
    };
    const models = [...(p.models || []).filter(m => m.id !== mid.trim()), { id: mid.trim(), name: mid.trim(), vision }];
    if (p.id === "xmu") draftProv.enabled = !!draftProv.api_key;
    await api("/api/providers", { method: "POST", body: JSON.stringify({ ...draftProv, models }) });
    await loadProviders(); renderProvidersView();
    toast(`已添加模型 ${mid.trim()}`, "success");
  });

  $("#modelsList").addEventListener("click", async (e) => {
    const p = state.providers.find((x) => x.id === state.selectedProviderId);
    if (!p) return;
    const verBtn = e.target.closest(".btn-toggle-verified");
    if (verBtn) {
      const idx = Number(verBtn.dataset.idx);
      const models = (p.models || []).map((m, i) => (i === idx ? { ...m, verified: !m.verified } : m));
      const toggled = models[idx];
      await api("/api/providers", { method: "POST", body: JSON.stringify({ ...p, models }) });
      await loadProviders(); renderProvidersView(); updateSidebarModelStatus();
      return toast(toggled.verified ? `已标记「${toggled.id}」为已测通，将在左侧栏显示` : `已取消「${toggled.id}」在左侧栏的显示`, "info");
    }
    const ocrBtn = e.target.closest(".btn-set-ocr");
    if (ocrBtn) {
      const r = await api("/api/settings", { method: "POST", body: JSON.stringify({ ocr_provider_id: p.id, ocr_model_id: ocrBtn.dataset.mid }) });
      state.settings = r.settings; renderProvidersView(); updateSidebarModelStatus();
      return toast(`默认识别模型已切换为 ${ocrBtn.dataset.mid}`, "success");
    }
    const trBtn = e.target.closest(".btn-set-tr");
    if (trBtn) {
      const r = await api("/api/settings", { method: "POST", body: JSON.stringify({ translate_provider_id: p.id, translate_model_id: trBtn.dataset.mid }) });
      state.settings = r.settings; renderProvidersView(); updateSidebarModelStatus();
      return toast(`默认翻译模型已切换为 ${trBtn.dataset.mid}`, "success");
    }
    const delBtn = e.target.closest(".btn-del-model");
    if (delBtn) {
      const models = [...(p.models || [])]; models.splice(Number(delBtn.dataset.idx), 1);
      await api("/api/providers", { method: "POST", body: JSON.stringify({ ...p, models }) });
      await loadProviders(); renderProvidersView(); updateSidebarModelStatus();
    }
  });

  // Right-click context menu on model items for quick delete / set default
  const ctxMenu = $("#modelCtxMenu");
  const hideCtxMenu = () => { if (ctxMenu) ctxMenu.classList.add("hidden"); };
  document.addEventListener("click", hideCtxMenu);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hideCtxMenu(); });
  window.addEventListener("scroll", hideCtxMenu, true);

  $("#modelsList").addEventListener("contextmenu", (e) => {
    const item = e.target.closest(".model-item");
    if (!item || !ctxMenu) return;
    e.preventDefault();
    const p = state.providers.find((x) => x.id === state.selectedProviderId);
    if (!p) return;
    const idx = Number(item.dataset.idx);
    const mid = item.dataset.mid;
    if (p.id === "minicpm" || (p.id === "xmu" && !p.models[idx]?.vision)) return;
    const isOcrOnly = isOcrOnlyProvider(p);
    ctxMenu.innerHTML = `
      <button class="ctx-menu-item" data-act="ocr">👁️ 设为默认识别 (OCR)</button>
      ${isOcrOnly ? "" : `<button class="ctx-menu-item" data-act="tr">🌐 设为默认翻译与研读</button>`}
      <div class="ctx-menu-sep"></div>
      <button class="ctx-menu-item danger" data-act="del">🗑️ 删除模型「${escapeHtml(mid)}」</button>
    `;
    ctxMenu.classList.remove("hidden");
    const x = Math.min(e.clientX, window.innerWidth - ctxMenu.offsetWidth - 10);
    const y = Math.min(e.clientY, window.innerHeight - ctxMenu.offsetHeight - 10);
    ctxMenu.style.left = `${Math.max(8, x)}px`;
    ctxMenu.style.top = `${Math.max(8, y)}px`;

    ctxMenu.onclick = async (ev) => {
      const btn = ev.target.closest(".ctx-menu-item");
      if (!btn) return;
      ev.stopPropagation();
      hideCtxMenu();
      const act = btn.dataset.act;
      if (act === "ocr") {
        const r = await api("/api/settings", { method: "POST", body: JSON.stringify({ ocr_provider_id: p.id, ocr_model_id: mid }) });
        state.settings = r.settings; renderProvidersView(); updateSidebarModelStatus();
        toast(`默认识别模型已切换为 ${mid}`, "success");
      } else if (act === "tr") {
        const r = await api("/api/settings", { method: "POST", body: JSON.stringify({ translate_provider_id: p.id, translate_model_id: mid }) });
        state.settings = r.settings; renderProvidersView(); updateSidebarModelStatus();
        toast(`默认翻译模型已切换为 ${mid}`, "success");
      } else if (act === "del") {
        const models = [...(p.models || [])];
        models.splice(idx, 1);
        await api("/api/providers", { method: "POST", body: JSON.stringify({ ...p, models }) });
        await loadProviders(); renderProvidersView(); updateSidebarModelStatus();
        toast(`已删除模型 ${mid}`, "success");
      }
    };
  });

  $("#btnAddCustomProvider").addEventListener("click", async () => {
    const name = await window.DocuLabDialog.prompt("请输入自定义服务商名称（如：中转站 / 实验室网关）：");
    if (!name || !name.trim()) return;
    const baseUrl = await window.DocuLabDialog.prompt("请输入 API Base URL（如 https://your-api.com/v1）：", "https://");
    if (!baseUrl) return;
    const res = await api("/api/providers", {
      method: "POST",
      body: JSON.stringify({ name: name.trim(), api_type: "openai", base_url: baseUrl.trim(), api_key: "", enabled: true, models: [{ id: "gpt-4o", name: "GPT-4o", vision: true }] }),
    });
    await loadProviders();
    state.selectedProviderId = res.provider.id;
    renderProvidersView();
    toast("已添加自定义服务商，请填写 API Key 并测试连接", "success");
  });

  $("#btnDeleteProvider").addEventListener("click", async () => {
    if (!await window.DocuLabDialog.confirm("确定删除此自定义服务商吗？")) return;
    await api(`/api/providers/${encodeURIComponent(state.selectedProviderId)}`, { method: "DELETE" });
    await loadProviders();
    state.selectedProviderId = state.providers[0] ? state.providers[0].id : "";
    renderProvidersView();
  });

  $("#defaultOcrSelect").addEventListener("change", async (e) => {
    const [pid, mid] = e.target.value.split("::");
    const r = await api("/api/settings", { method: "POST", body: JSON.stringify({ ocr_provider_id: pid, ocr_model_id: mid }) });
    state.settings = r.settings; renderProvidersView(); updateSidebarModelStatus();
  });
  $("#defaultTransSelect").addEventListener("change", async (e) => {
    const [pid, mid] = e.target.value.split("::");
    const r = await api("/api/settings", { method: "POST", body: JSON.stringify({ translate_provider_id: pid, translate_model_id: mid }) });
    state.settings = r.settings; renderProvidersView(); updateSidebarModelStatus();
  });
}

// ---------------- Draggable Resizable Splitters ----------------
function initResizableSplitters() {
  const splitContainer = $(".workbench-split");
  const viewerPane = $(".pane-viewer");
  const splitV = $("#splitViewerParallel");
  const splitPageNote = $("#splitPageNote");
  const pageNoteDock = $("#pageNoteDock");
  const splitNotes = $("#splitNotesFooter");
  const notesFooter = $("#notesFooter");
  const parallelPane = $(".pane-parallel");

  // Restore saved layout sizes
  try {
    const savedPct = parseFloat(localStorage.getItem("ss_viewer_pct"));
    if (viewerPane && savedPct >= 20 && savedPct <= 75) viewerPane.style.width = `${savedPct}%`;
    const savedPageNoteH = parseFloat(localStorage.getItem("ss_page_note_h"));
    if (pageNoteDock && savedPageNoteH >= 74 && savedPageNoteH <= 420) pageNoteDock.style.height = `${savedPageNoteH}px`;
    const savedNotesH = parseFloat(localStorage.getItem("ss_notes_footer_h"));
    if (notesFooter && savedNotesH >= 74 && savedNotesH <= 420) notesFooter.style.height = `${savedNotesH}px`;
  } catch (_) {}

  // 1. Vertical splitter: Left Original Viewer <-> Right Parallel Pane
  if (splitV && viewerPane && splitContainer) {
    splitV.addEventListener("mousedown", (e) => {
      e.preventDefault();
      splitV.classList.add("dragging");
      document.body.classList.add("is-resizing-v");
      const rect = splitContainer.getBoundingClientRect();
      const padLeft = parseFloat(getComputedStyle(splitContainer).paddingLeft) || 0;
      const padRight = parseFloat(getComputedStyle(splitContainer).paddingRight) || 0;
      const usableW = Math.max(600, rect.width - padLeft - padRight);

      const onMove = (ev) => {
        const rawW = ev.clientX - rect.left - padLeft;
        const minW = 240;
        const maxW = Math.min(usableW * 0.75, usableW - 332);
        const clampedW = Math.max(minW, Math.min(maxW, rawW));
        const pct = (clampedW / usableW) * 100;
        viewerPane.style.width = `${pct.toFixed(2)}%`;
      };
      const onUp = () => {
        splitV.classList.remove("dragging");
        document.body.classList.remove("is-resizing-v");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        try {
          const pct = parseFloat(viewerPane.style.width);
          if (!isNaN(pct)) localStorage.setItem("ss_viewer_pct", String(pct));
        } catch (_) {}
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  }

  // Helper for horizontal dock splitters
  const bindDockSplitter = (handle, targetEl, storageKey) => {
    if (!handle || !targetEl || !parallelPane) return;
    handle.addEventListener("mousedown", (e) => {
      e.preventDefault();
      handle.classList.add("dragging");
      document.body.classList.add("is-resizing-h");
      const startY = e.clientY;
      const startH = targetEl.getBoundingClientRect().height;
      const maxH = Math.min(420, Math.max(140, parallelPane.getBoundingClientRect().height - 260));

      const onMove = (ev) => {
        const dy = ev.clientY - startY;
        const nextH = Math.max(74, Math.min(maxH, startH - dy));
        targetEl.style.height = `${Math.round(nextH)}px`;
      };
      const onUp = () => {
        handle.classList.remove("dragging");
        document.body.classList.remove("is-resizing-h");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        try {
          localStorage.setItem(storageKey, String(Math.round(targetEl.getBoundingClientRect().height)));
        } catch (_) {}
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  };

  // 2. Horizontal splitter for always-visible Page Notes dock
  bindDockSplitter(splitPageNote, pageNoteDock, "ss_page_note_h");

  // 3. Horizontal splitter for always-visible Personal Research Notes dock
  bindDockSplitter(splitNotes, notesFooter, "ss_notes_footer_h");

  // 4. Vertical splitter between Original <-> Translation columns (in 左右对照 mode)
  const segContainer = $("#segmentsContainer");
  if (segContainer) {
    try {
      const savedOrigPct = parseFloat(localStorage.getItem("ss_orig_trans_pct"));
      if (savedOrigPct >= 18 && savedOrigPct <= 82) {
        segContainer.style.setProperty("--orig-col-pct", `${savedOrigPct.toFixed(2)}%`);
      }
    } catch (_) {}

    segContainer.addEventListener("mousedown", (e) => {
      const handle = e.target.closest(".seg-splitter-v");
      if (!handle) return;
      const body = handle.closest(".segment-body");
      if (!body) return;
      e.preventDefault();
      handle.classList.add("dragging");
      document.body.classList.add("is-resizing-v");
      const rect = body.getBoundingClientRect();
      const usableW = Math.max(260, rect.width - 8);

      const onMove = (ev) => {
        const rawW = ev.clientX - rect.left;
        const pct = Math.max(18, Math.min(82, (rawW / usableW) * 100));
        segContainer.style.setProperty("--orig-col-pct", `${pct.toFixed(2)}%`);
      };
      const onUp = () => {
        handle.classList.remove("dragging");
        document.body.classList.remove("is-resizing-v");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        try {
          const val = parseFloat(segContainer.style.getPropertyValue("--orig-col-pct"));
          if (!isNaN(val)) localStorage.setItem("ss_orig_trans_pct", String(val));
        } catch (_) {}
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });

    segContainer.addEventListener("dblclick", (e) => {
      if (!e.target.closest(".seg-splitter-v")) return;
      segContainer.style.setProperty("--orig-col-pct", "50%");
      try { localStorage.setItem("ss_orig_trans_pct", "50"); } catch (_) {}
    });
  }

  // 5. Vertical splitter between Parallel Pane <-> AI QA Drawer (resizable even while generating)
  const splitQa = $("#splitParallelQa");
  const qaDrawer = $("#qaDrawer");
  if (splitQa && qaDrawer && splitContainer) {
    splitQa.addEventListener("mousedown", (e) => {
      e.preventDefault();
      splitQa.classList.add("dragging");
      document.body.classList.add("is-resizing-v");
      const rect = splitContainer.getBoundingClientRect();
      const padRight = parseFloat(getComputedStyle(splitContainer).paddingRight) || 0;
      const viewerW = viewerPane ? viewerPane.getBoundingClientRect().width : 0;

      const onMove = (ev) => {
        const rawQaW = rect.right - padRight - ev.clientX;
        const maxQaW = Math.max(320, Math.min(rect.width * 0.65, rect.width - viewerW - 260));
        const clampedW = Math.max(260, Math.min(maxQaW, rawQaW));
        qaDrawer.style.width = `${Math.round(clampedW)}px`;
      };
      const onUp = () => {
        splitQa.classList.remove("dragging");
        document.body.classList.remove("is-resizing-v");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        try {
          localStorage.setItem("ss_qa_width_px", String(Math.round(qaDrawer.getBoundingClientRect().width)));
        } catch (_) {}
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  }
}

// ---------------- Left-Viewer Interactive Crop & High-Res Marginalia Re-OCR ----------------
function initCropTool() {
  const btnCrop = $("#btnCropMode");
  const dropZone = $("#dropZone");
  const cropRect = $("#cropRect");
  const cropPop = $("#cropActionPop");
  const resultPanel = $("#cropResultPanel");
  const resultBody = $("#cropResultBody");
  if (!btnCrop || !dropZone || !cropRect || !cropPop) return;

  const cropState = { active: false, dragging: false, startX: 0, startY: 0, box: null, lastResult: null };

  const clearSelection = () => {
    cropState.dragging = false;
    cropState.box = null;
    cropRect.classList.add("hidden");
    cropPop.classList.add("hidden");
  };

  const setCropMode = (on) => {
    cropState.active = on;
    btnCrop.classList.toggle("active", on);
    dropZone.classList.toggle("crop-active", on);
    if (!on) clearSelection();
    else toast("已开启框选局部模式：在左侧原图上拖动框选潦草手写字或边注即可高清重识", "info");
  };

  btnCrop.addEventListener("click", () => {
    if (!state.currentDoc || !state.currentDoc.has_file) return toast("请先打开含图像或 PDF 的文献", "error");
    setCropMode(!cropState.active);
  });

  dropZone.addEventListener("mousedown", (e) => {
    if (!cropState.active || e.button !== 0 || e.target.closest(".crop-action-pop")) return;
    e.preventDefault();
    const dzRect = dropZone.getBoundingClientRect();
    cropState.dragging = true;
    cropState.startX = e.clientX - dzRect.left + dropZone.scrollLeft;
    cropState.startY = e.clientY - dzRect.top + dropZone.scrollTop;
    cropState.box = { x: cropState.startX, y: cropState.startY, w: 0, h: 0 };
    cropRect.style.left = `${cropState.startX}px`;
    cropRect.style.top = `${cropState.startY}px`;
    cropRect.style.width = "0px";
    cropRect.style.height = "0px";
    cropRect.classList.remove("hidden");
    cropPop.classList.add("hidden");
  });

  window.addEventListener("mousemove", (e) => {
    if (!cropState.dragging) return;
    const dzRect = dropZone.getBoundingClientRect();
    const curX = e.clientX - dzRect.left + dropZone.scrollLeft;
    const curY = e.clientY - dzRect.top + dropZone.scrollTop;
    const x = Math.min(cropState.startX, curX);
    const y = Math.min(cropState.startY, curY);
    const w = Math.abs(curX - cropState.startX);
    const h = Math.abs(curY - cropState.startY);
    cropState.box = { x, y, w, h };
    cropRect.style.left = `${x}px`;
    cropRect.style.top = `${y}px`;
    cropRect.style.width = `${w}px`;
    cropRect.style.height = `${h}px`;
  });

  window.addEventListener("mouseup", () => {
    if (!cropState.dragging) return;
    cropState.dragging = false;
    if (!cropState.box || cropState.box.w < 14 || cropState.box.h < 14) {
      clearSelection();
      return;
    }
    cropPop.style.left = `${Math.max(8, cropState.box.x)}px`;
    cropPop.style.top = `${Math.max(8, cropState.box.y + cropState.box.h + 6)}px`;
    cropPop.classList.remove("hidden");
  });

  $("#btnCancelCrop").addEventListener("click", clearSelection);
  $("#btnCloseCropResult").addEventListener("click", () => resultPanel.classList.add("hidden"));

  $("#btnRunCropOcr").addEventListener("click", async () => {
    if (!cropState.box || !state.currentDoc) return;
    let media = state.viewer.isPdf ? await ensureActivePdfCanvas() : $("#docImage");
    if (isPdfContinuousActive() && state.viewer.pdfScrollPages.size) {
      const boxMidY = cropState.box.y + cropState.box.h / 2;
      for (const [p, entry] of state.viewer.pdfScrollPages.entries()) {
        const top = entry.wrap.offsetTop;
        if (boxMidY >= top && boxMidY <= top + entry.wrap.offsetHeight) {
          media = await ensurePdfScrollPageRendered(p);
          break;
        }
      }
    }
    if (!media || media.classList.contains("hidden")) return toast("当前没有可裁切的原图", "error");

    const dzRect = dropZone.getBoundingClientRect();
    const mRect = media.getBoundingClientRect();
    const mLeft = mRect.left - dzRect.left + dropZone.scrollLeft;
    const mTop = mRect.top - dzRect.top + dropZone.scrollTop;

    const ix1 = Math.max(mLeft, cropState.box.x);
    const iy1 = Math.max(mTop, cropState.box.y);
    const ix2 = Math.min(mLeft + mRect.width, cropState.box.x + cropState.box.w);
    const iy2 = Math.min(mTop + mRect.height, cropState.box.y + cropState.box.h);
    if (ix2 - ix1 < 8 || iy2 - iy1 < 8) return toast("请框选在原件图像内部的区域", "error");

    const natW = state.viewer.isPdf ? media.width : media.naturalWidth;
    const natH = state.viewer.isPdf ? media.height : media.naturalHeight;
    const sx = Math.round(((ix1 - mLeft) / mRect.width) * natW);
    const sy = Math.round(((iy1 - mTop) / mRect.height) * natH);
    const sw = Math.max(10, Math.round(((ix2 - ix1) / mRect.width) * natW));
    const sh = Math.max(10, Math.round(((iy2 - iy1) / mRect.height) * natH));

    const c = document.createElement("canvas");
    c.width = sw;
    c.height = sh;
    const ctx = c.getContext("2d");
    if (state.viewer.highContrast) ctx.filter = "contrast(1.45) brightness(1.05) grayscale(0.4)";
    ctx.drawImage(media, sx, sy, sw, sh, 0, 0, sw, sh);
    const b64 = c.toDataURL("image/png").split(",")[1];

    clearSelection();
    setCropMode(false);
    const segs = (state.currentDoc && state.currentDoc.segments) || [];
    const curSeg = segs[state.activeSegIndex] || {};
    showLoading("正在对框选局部进行高清精读识别...");
    try {
      const res = await api("/api/ai/crop-ocr", {
        method: "POST",
        body: JSON.stringify({
          document_id: state.currentDoc.id,
          image_b64: b64,
          image_mime: "image/png",
          source_lang: $("#sourceLangSelect").value,
          target_lang: $("#targetLangSelect").value,
          surrounding_context: curSeg.original || "",
        }),
      });
      cropState.lastResult = res;
      const lines = [];
      if (res.original) lines.push(`【局部原文】${res.original}`);
      if (res.translation) lines.push(`【局部译文】${res.translation}`);
      if (res.note) lines.push(`【释读说明】${res.note}`);
      resultBody.textContent = lines.join("\n") || "（未识别出有效文字）";
      resultPanel.classList.remove("hidden");
      toast(`局部高清重识完成（${res.used_model || ""}）`, "success");
    } catch (e) {
      toast(e.message, "error");
    } finally {
      hideLoading();
    }
  });

  $("#btnCropAppendNote").addEventListener("click", () => {
    const r = cropState.lastResult;
    if (!r) return;
    const noteEl = $("#activeSegNoteInput");
    if (!noteEl) return;
    const block = `[局部精读] 原文：${r.original || ""}${r.translation ? ` ｜ 译文：${r.translation}` : ""}${r.note ? `（${r.note}）` : ""}`;
    noteEl.value = noteEl.value.trim() ? `${noteEl.value.trim()}\n${block}` : block;
    syncActiveSegmentToState();
    toast("已追加至「本页校注提示」，记得点击保存校对", "success");
  });

  $("#btnCropAppendBody").addEventListener("click", () => {
    const r = cropState.lastResult;
    if (!r) return;
    const origEl = $("#segmentsContainer .seg-orig-input");
    const transEl = $("#segmentsContainer .seg-trans-input");
    if (!origEl) return toast("当前页尚无文本框，请先识别或点「＋ 新增页面」", "error");
    if (r.original) origEl.value = origEl.value.trim() ? `${origEl.value.trim()}\n[手写眉批: ${r.original}]` : `[手写眉批: ${r.original}]`;
    if (r.translation && transEl) transEl.value = transEl.value.trim() ? `${transEl.value.trim()}\n[手写眉批: ${r.translation}]` : `[手写眉批: ${r.translation}]`;
    syncActiveSegmentToState();
    toast("已追加至本页原文/译文区，记得点击保存校对", "success");
  });
}

// ---------------- v3.2.0 Bibliography Formatting, Highlight-to-Cite & Page Calibration ----------------
function hasCjkText(s) {
  return /[\u4e00-\u9fff]/.test(String(s || ""));
}

const WESTERN_PARTICLES_JS = new Set([
  "von", "van", "de", "del", "della", "di", "da", "du", "la", "le", "les",
  "des", "den", "der", "ter", "ten", "st.", "st", "el", "al", "bin", "ibn",
]);
const WESTERN_SUFFIXES_JS = new Set(["jr.", "jr", "sr.", "sr", "ii", "iii", "iv", "v", "phd", "md"]);

function normalizeBibLanguageJs(val) {
  const s = String(val || "").trim().toLowerCase();
  if (["zh", "cn", "zh-cn", "zh-tw", "chinese", "lishi"].includes(s)) return "zh";
  if (["en", "foreign", "western", "chicago", "english", "fr", "de", "ja", "ru", "es", "it", "la"].includes(s)) return "en";
  return "";
}

function isChineseBibJs(bib, doc = null) {
  const b = normalizeBibJs(bib, doc);
  if (b.language === "zh") return true;
  if (b.language === "en") return false;
  const titlePub = `${b.title} ${b.publisher} ${b.journal}`;
  if (/[぀-ヿ]/.test(titlePub)) return false;
  const sample = `${b.title} ${b.journal} ${b.publisher} ${b.author} ${b.archive_info}`;
  const cjkCount = (sample.match(/[一-鿿]/g) || []).length;
  if (cjkCount === 0) return false;
  const latinCount = (sample.match(/[A-Za-z]/g) || []).length;
  if (latinCount === 0) return true;
  return (cjkCount * 2.8) >= latinCount;
}

function stripEditorRoleJs(raw) {
  let s = String(raw || "").trim();
  if (!s) return { text: "", isEd: false };
  let isEd = false;
  if (/(?:^|\b)edited\s+by\s+/i.test(s)) {
    s = s.replace(/(?:^|\b)edited\s+by\s+/i, "").trim();
    isEd = true;
  }
  if (/(?:,\s*|\s+)\(?eds?\.?\)?\s*$/i.test(s)) {
    s = s.replace(/(?:,\s*|\s+)\(?eds?\.?\)?\s*$/i, "").trim();
    isEd = true;
  }
  return { text: s.replace(/[,;\s]+$/, ""), isEd };
}

function parseSingleWesternNameJs(name) {
  const s = String(name || "").trim();
  if (!s || hasCjkText(s)) return { given: "", family: s, suffix: "" };
  if (s.includes(",")) {
    const parts = s.split(",").map((x) => x.trim()).filter(Boolean);
    if (parts.length === 2) {
      if (WESTERN_SUFFIXES_JS.has(parts[1].toLowerCase())) {
        const sub = parseSingleWesternNameJs(parts[0]);
        return { given: sub.given, family: sub.family, suffix: parts[1] };
      }
      return { given: parts[1], family: parts[0], suffix: "" };
    }
    if (parts.length >= 3) {
      return { given: parts[1], family: parts[0], suffix: parts.slice(2).join(", ") };
    }
  }
  const tokens = s.split(/\s+/).filter(Boolean);
  if (tokens.length <= 1) return { given: "", family: tokens[0] || "", suffix: "" };
  let suffix = "";
  if (WESTERN_SUFFIXES_JS.has(tokens[tokens.length - 1].toLowerCase()) && tokens.length >= 3) {
    suffix = tokens.pop();
  }
  const familyTokens = [tokens.pop()];
  while (tokens.length >= 2 && WESTERN_PARTICLES_JS.has(tokens[tokens.length - 1].toLowerCase())) {
    familyTokens.unshift(tokens.pop());
  }
  return { given: tokens.join(" "), family: familyTokens.join(" "), suffix };
}

function formatNameNaturalJs(name) {
  const { given, family, suffix } = parseSingleWesternNameJs(name);
  if (!given) return `${family}${suffix ? ", " + suffix : ""}`;
  return `${given} ${family}${suffix ? ", " + suffix : ""}`;
}

const CORPORATE_AUTHOR_RE_JS = /\b(?:university|press|ministry|department|institute|committee|association|bank|nations|library|archives?|society|commission|council|academy|museum|bureau|office|cent(?:er|re)|foundation|organi[sz]ation|government|board|agency|federation|college|school|royal|national|international|united\s+states|united\s+kingdom|peoples?\s+republic)\b/i;

function isCorporateWesternAuthorJs(name) {
  const s = String(name || "").trim();
  if (!s || hasCjkText(s)) return false;
  return CORPORATE_AUTHOR_RE_JS.test(s);
}

function formatNameInvertedJs(name) {
  if (isCorporateWesternAuthorJs(name)) return String(name || "").trim();
  const { given, family, suffix } = parseSingleWesternNameJs(name);
  if (!given) return `${family}${suffix ? ", " + suffix : ""}`;
  return `${family}, ${given}${suffix ? ", " + suffix : ""}`;
}

function looksLikeInvertedSurnameJs(chunk) {
  const toks = String(chunk || "").trim().split(/\s+/).filter(Boolean);
  if (toks.length === 1) return true;
  if (toks.length === 2 && WESTERN_PARTICLES_JS.has(toks[0].toLowerCase())) return true;
  return false;
}

function splitWesternAuthorsJs(raw) {
  let { text: cleaned, isEd } = stripEditorRoleJs(raw);
  if (!cleaned) return { names: [], isEd, hasEtAl: false };
  let hasEtAl = false;
  if (/(?:,\s*|\s+)et\s+al\.?\s*$/i.test(cleaned)) {
    cleaned = cleaned.replace(/(?:,\s*|\s+)et\s+al\.?\s*$/i, "").replace(/[\s,;]+$/, "");
    hasEtAl = true;
  }
  if (!cleaned) return { names: [], isEd, hasEtAl };
  if (hasCjkText(cleaned)) return { names: [cleaned], isEd, hasEtAl };
  if (cleaned.includes(";")) {
    return { names: cleaned.split(";").map((x) => x.trim()).filter(Boolean), isEd, hasEtAl };
  }
  if (/\s+(?:and|&)\s+/i.test(cleaned)) {
    const parts = cleaned.split(/,?\s+(?:and|&)\s+/i);
    const out = [];
    parts.forEach((part, idx) => {
      const pt = part.replace(/^[\s,]+|[\s,]+$/g, "");
      if (!pt) return;
      if (idx === 0 && pt.includes(",")) {
        const sub = pt.split(",").map((x) => x.trim()).filter(Boolean);
        if (sub.length === 2 && (looksLikeInvertedSurnameJs(sub[0]) || WESTERN_SUFFIXES_JS.has(sub[1].toLowerCase()))) {
          out.push(pt);
        } else if (sub.length >= 4 && sub.length % 2 === 0 && sub.every((c, i) => i % 2 === 1 || looksLikeInvertedSurnameJs(c))) {
          for (let i = 0; i < sub.length; i += 2) out.push(`${sub[i]}, ${sub[i + 1]}`);
        } else {
          out.push(...sub);
        }
      } else {
        out.push(pt);
      }
    });
    return { names: out, isEd, hasEtAl };
  }
  if (cleaned.includes(",")) {
    const sub = cleaned.split(",").map((x) => x.trim()).filter(Boolean);
    if (sub.length === 2 && (looksLikeInvertedSurnameJs(sub[0]) || WESTERN_SUFFIXES_JS.has(sub[1].toLowerCase()))) {
      return { names: [cleaned], isEd, hasEtAl };
    }
    if (sub.length >= 4 && sub.length % 2 === 0 && sub.every((c, i) => i % 2 === 1 || looksLikeInvertedSurnameJs(c))) {
      const paired = [];
      for (let i = 0; i < sub.length; i += 2) paired.push(`${sub[i]}, ${sub[i + 1]}`);
      return { names: paired, isEd, hasEtAl };
    }
    return { names: sub, isEd, hasEtAl };
  }
  return { names: [cleaned], isEd, hasEtAl };
}

function isPre1900YearJs(yearStr) {
  const m = String(yearStr || "").match(/\b(\d{4})\b/);
  return m ? parseInt(m[1], 10) < 1900 : false;
}

function formatChicagoAuthorsBibJs(raw) {
  // CMOS 18th (13.23 / 13.107): up to 6 authors listed in full; 7+ list first 3 + ', et al.'
  const { names, isEd, hasEtAl } = splitWesternAuthorsJs(raw);
  if (!names.length) return "";
  if (hasCjkText(names.join(" "))) {
    const base = names.join("、");
    return isEd ? `${base}，编` : base;
  }
  const edSuffix = isEd ? ((names.length > 1 || hasEtAl) ? ", eds." : ", ed.") : "";
  if (hasEtAl) {
    const first = formatNameInvertedJs(names[0]);
    const rest = names.slice(1, 3).map((n) => (isCorporateWesternAuthorJs(n) ? String(n).trim() : formatNameNaturalJs(n)));
    return `${[first, ...rest].join(", ")}, et al.${edSuffix}`;
  }
  if (names.length === 1) return formatNameInvertedJs(names[0]) + edSuffix;
  if (names.length === 2) {
    const second = isCorporateWesternAuthorJs(names[1]) ? String(names[1]).trim() : formatNameNaturalJs(names[1]);
    return `${formatNameInvertedJs(names[0])}, and ${second}${edSuffix}`;
  }
  if (names.length <= 6) {
    const first = formatNameInvertedJs(names[0]);
    const middle = names.slice(1, -1).map((n) => (isCorporateWesternAuthorJs(n) ? String(n).trim() : formatNameNaturalJs(n)));
    const last = isCorporateWesternAuthorJs(names[names.length - 1]) ? String(names[names.length - 1]).trim() : formatNameNaturalJs(names[names.length - 1]);
    return `${[first, ...middle].join(", ")}, and ${last}${edSuffix}`;
  }
  const first = formatNameInvertedJs(names[0]);
  const rest = names.slice(1, 3).map((n) => (isCorporateWesternAuthorJs(n) ? String(n).trim() : formatNameNaturalJs(n)));
  return `${[first, ...rest].join(", ")}, et al.${edSuffix}`;
}

function formatChicagoAuthorsNoteJs(raw) {
  // CMOS 18th (13.23): 1-2 authors in full; 3+ authors use First Last et al.
  const { names, isEd, hasEtAl } = splitWesternAuthorsJs(raw);
  if (!names.length) return "";
  if (hasCjkText(names.join(" "))) {
    const base = names.join("、");
    return isEd ? `${base}编` : base;
  }
  const edSuffix = isEd ? ((names.length > 1 || hasEtAl) ? ", eds." : ", ed.") : "";
  const nat = (n) => (isCorporateWesternAuthorJs(n) ? String(n).trim() : formatNameNaturalJs(n));
  if (hasEtAl || names.length >= 3) return `${nat(names[0])} et al.${edSuffix}`;
  if (names.length === 1) return nat(names[0]) + edSuffix;
  return `${nat(names[0])} and ${nat(names[1])}${edSuffix}`;
}

function normalizeEnPageRangeJs(pg) {
  return String(pg || "").trim().replace(/\s*[-–—~]+\s*/g, "–");
}

function formatDoiUrlJs(doi) {
  let d = String(doi || "").trim();
  if (!d) return "";
  if (/^https?:\/\//i.test(d)) return d;
  d = d.replace(/^doi:\s*/i, "").trim();
  return d ? `https://doi.org/${d}` : "";
}

function endWithPeriodJs(text) {
  const s = String(text || "").trim();
  if (!s) return "";
  return /[.?!]$/.test(s) ? s : `${s}.`;
}

function renderCitationMarkdownHtml(mdText) {
  const escaped = escapeHtml(String(mdText || ""));
  return escaped.replace(/\*([^*]+)\*/g, "<em>$1</em>");
}

function stripCitationMarkdown(mdText) {
  return String(mdText || "").replace(/\*([^*]+)\*/g, "$1");
}

async function copyCitationRichText(mdText) {
  const plain = stripCitationMarkdown(mdText);
  const html = escapeHtml(String(mdText || "")).replace(/\*([^*]+)\*/g, "<i>$1</i>");
  try {
    if (navigator.clipboard && typeof navigator.clipboard.write === "function" && typeof ClipboardItem !== "undefined") {
      const item = new ClipboardItem({
        "text/html": new Blob([`<span>${html}</span>`], { type: "text/html" }),
        "text/plain": new Blob([plain], { type: "text/plain" }),
      });
      await navigator.clipboard.write([item]);
      return;
    }
  } catch (_) {}
  await navigator.clipboard.writeText(plain);
}

function normalizeBibJs(raw, doc = null) {
  const d = (raw && typeof raw === "object") ? raw : {};
  let cat = String(d.category || "").trim().toLowerCase();
  const journalVal = String(d.journal || d.container_title || "").trim();
  if (!["book", "article", "archive", "visual"].includes(cat)) {
    if (doc && doc.doc_type === "historical_visual") cat = "visual";
    else if (journalVal) cat = "article";
    else if (d.publisher || d.isbn) cat = "book";
    else cat = "archive";
  }
  const offset = parseInt(d.page_offset, 10);
  return {
    category: cat,
    language: normalizeBibLanguageJs(d.language || d.citation_lang || d.lang),
    author: String(d.author || d.authors || "").trim(),
    translator: String(d.translator || d.translators || "").trim(),
    title: String(d.title || (doc && doc.title) || "").trim(),
    journal: journalVal,
    volume: String(d.volume || "").trim(),
    issue: String(d.issue || "").trim(),
    publisher: String(d.publisher || "").trim(),
    place: String(d.place || "").trim(),
    year: String(d.year || (doc && doc.era) || "").trim(),
    pages: String(d.pages || "").trim(),
    archive_info: String(d.archive_info || d.archive_ref || (doc && doc.source_citation) || "").trim(),
    doi: String(d.doi || "").trim(),
    isbn: String(d.isbn || "").trim(),
    page_offset: isNaN(offset) ? 0 : offset,
    roman_start_pdf: parseInt(d.roman_start_pdf, 10) || 0,
    body_start_pdf: parseInt(d.body_start_pdf, 10) || 0,
    roman_uppercase: !!d.roman_uppercase,
  };
}

function intToRomanJs(n, upper = false) {
  if (!Number.isInteger(n) || n <= 0 || n >= 4000) return "";
  const tbl = [[1000,"m"],[900,"cm"],[500,"d"],[400,"cd"],[100,"c"],[90,"xc"],[50,"l"],[40,"xl"],[10,"x"],[9,"ix"],[5,"v"],[4,"iv"],[1,"i"]];
  let rem = n, out = "";
  for (const [v, s] of tbl) { while (rem >= v) { out += s; rem -= v; } }
  return upper ? out.toUpperCase() : out;
}

function getCalibratedPage(doc, segIndex, pdfPage) {
  if (!doc) return "";
  const bib = normalizeBibJs(doc.bib, doc);
  const segs = doc.segments || [];
  const seg = segs[segIndex] || null;
  let rawPage = null;
  if (seg) rawPage = getSegPdfPage(seg);
  if (!rawPage && state.viewer.isPdf && pdfPage) rawPage = Number(pdfPage);
  if (!rawPage && segs.length > 1) rawPage = segIndex + 1;
  if (!rawPage) return "";
  if (bib.body_start_pdf > 0) {
    if (rawPage >= bib.body_start_pdf) return String(rawPage - bib.body_start_pdf + 1);
    if (bib.roman_start_pdf > 0 && rawPage >= bib.roman_start_pdf) {
      return intToRomanJs(rawPage - bib.roman_start_pdf + 1, bib.roman_uppercase);
    }
    return "";
  }
  if (bib.roman_start_pdf > 0 && rawPage >= bib.roman_start_pdf) {
    return intToRomanJs(rawPage - bib.roman_start_pdf + 1, bib.roman_uppercase);
  }
  const cal = rawPage + (bib.page_offset || 0);
  return cal > 0 ? String(cal) : String(rawPage);
}

function formatLishiFootnote(bib, doc, page = "") {
  const b = normalizeBibJs(bib, doc);
  const cjk = hasCjkText(b.title + b.author + b.journal + b.publisher + b.archive_info);
  const p = String(page || "").trim();
  const pStr = p ? (cjk ? `，第${p}页` : `, ${p}`) : "";
  if (b.category === "book" || b.category === "visual") {
    if (cjk) {
      const head = b.author ? `${b.author}：` : "";
      let core = `${head}《${b.title}》`;
      if (b.translator) core += `，${b.translator.endsWith("译") ? b.translator : b.translator + "译"}`;
      const pubClean = [b.place ? `${b.place}：` : "", b.publisher, b.year ? `，${/^\d{4}$/.test(b.year) ? b.year + "年" : b.year}` : ""].join("").replace(/^，/, "");
      if (pubClean) core += `，${pubClean}`;
      return `${core}${pStr}。`;
    }
    return formatChicagoFootnote(b, doc, page);
  }
  if (b.category === "article") {
    if (cjk) {
      const head = b.author ? `${b.author}：` : "";
      let core = `${head}《${b.title}》`;
      const jParts = [];
      if (b.journal) jParts.push(`《${b.journal}》`);
      if (b.year) jParts.push(`${/^\d{4}$/.test(b.year) ? b.year + "年" : b.year}`);
      if (b.volume) jParts.push(`第${b.volume}卷`);
      if (b.issue) jParts.push(`第${b.issue}期`);
      if (jParts.length) core += `，${jParts.join("")}`;
      const pg = p || b.pages;
      if (pg) core += `，第${pg}页`;
      return `${core}。`;
    }
    return formatChicagoFootnote(b, doc, page);
  }
  const parts = [];
  if (b.author) parts.push(b.author);
  if (b.title) parts.push(cjk ? `《${b.title}》` : `"${b.title}"`);
  if (b.year) parts.push(b.year);
  if (b.archive_info) parts.push(b.archive_info);
  const sep = cjk ? "，" : ", ";
  return `${parts.join(sep)}${pStr}${cjk ? "。" : "."}`;
}

function formatLishiBibliography(bib, doc) {
  return formatLishiFootnote(bib, doc, "");
}

function formatChicagoFootnote(bib, doc, page = "") {
  const b = normalizeBibJs(bib, doc);
  const authors = formatChicagoAuthorsNoteJs(b.author);
  const title = b.title || "Untitled";
  const doiUrl = formatDoiUrlJs(b.doi);
  const p = String(page || "").trim();

  if (b.category === "archive") {
    const parts = [authors, `"${title}"`, b.year, b.archive_info, p].filter(Boolean);
    return endWithPeriodJs(parts.join(", "));
  }
  if (b.category === "article") {
    const head = authors ? `${authors}, ` : "";
    const qTitle = /[?!]$/.test(title) ? `"${title}"` : `"${title},"`;
    let s = `${head}${qTitle}`;
    if (b.journal) s += ` *${b.journal}*`;
    if (b.volume && b.issue) s += ` ${b.volume}, no. ${b.issue}`;
    else if (b.volume) s += ` ${b.volume}`;
    else if (b.issue) s += ` no. ${b.issue}`;
    if (b.year) s += ` (${b.year})`;
    const pg = normalizeEnPageRangeJs(p || b.pages);
    if (pg) s += `: ${pg}`;
    if (doiUrl) s += `, ${doiUrl}`;
    return endWithPeriodJs(s);
  }
  const head = authors ? `${authors}, ` : "";
  let s = `${head}*${title}*`;
  if (b.translator) s += `, trans. ${formatChicagoAuthorsNoteJs(b.translator) || b.translator}`;
  const pubBits = [];
  if (b.publisher) {
    if (b.place && isPre1900YearJs(b.year)) pubBits.push(`${b.place}: ${b.publisher}`);
    else pubBits.push(b.publisher);
  } else if (b.place) {
    pubBits.push(b.place);
  }
  if (b.year) pubBits.push(b.year);
  if (pubBits.length) s += ` (${pubBits.join(", ")})`;
  if (p) s += `, ${normalizeEnPageRangeJs(p)}`;
  if (doiUrl) s += `, ${doiUrl}`;
  return endWithPeriodJs(s);
}

function formatChicagoBibliography(bib, doc) {
  const b = normalizeBibJs(bib, doc);
  const authors = formatChicagoAuthorsBibJs(b.author);
  const title = b.title || "Untitled";
  const doiUrl = formatDoiUrlJs(b.doi);

  if (b.category === "archive") {
    const parts = [];
    if (authors) parts.push(endWithPeriodJs(authors));
    parts.push(/[?!]$/.test(title) ? `"${title}"` : `"${title}."`);
    if (b.year) parts.push(endWithPeriodJs(b.year));
    if (b.archive_info) parts.push(endWithPeriodJs(b.archive_info));
    return parts.join(" ");
  }
  if (b.category === "article") {
    const head = authors ? `${endWithPeriodJs(authors)} ` : "";
    const qTitle = /[?!]$/.test(title) ? `"${title}"` : `"${title}."`;
    let s = `${head}${qTitle}`;
    if (b.journal) s += ` *${b.journal}*`;
    if (b.volume && b.issue) s += ` ${b.volume}, no. ${b.issue}`;
    else if (b.volume) s += ` ${b.volume}`;
    else if (b.issue) s += ` no. ${b.issue}`;
    if (b.year) s += ` (${b.year})`;
    if (b.pages) s += `: ${normalizeEnPageRangeJs(b.pages)}`;
    s = endWithPeriodJs(s);
    if (doiUrl) s += ` ${doiUrl}.`;
    return s;
  }
  const head = authors ? `${endWithPeriodJs(authors)} ` : "";
  const tPart = /[?!]$/.test(title) ? `*${title}*` : `*${title}*.`;
  let s = `${head}${tPart}`;
  if (b.translator) s += ` Translated by ${(formatChicagoAuthorsNoteJs(b.translator) || b.translator).replace(/\.+$/, "")}.`;
  const pubBits = [];
  if (b.publisher) {
    if (b.place && isPre1900YearJs(b.year)) pubBits.push(`${b.place}: ${b.publisher}`);
    else pubBits.push(b.publisher);
  } else if (b.place) {
    pubBits.push(b.place);
  }
  if (b.year) pubBits.push(b.year);
  if (pubBits.length) s += ` ${pubBits.join(", ")}.`;
  if (doiUrl) s += ` ${doiUrl}.`;
  return s;
}

function formatAutoFootnote(bib, doc, page = "") {
  return isChineseBibJs(bib, doc) ? formatLishiFootnote(bib, doc, page) : formatChicagoFootnote(bib, doc, page);
}

function formatAutoBibliography(bib, doc) {
  return isChineseBibJs(bib, doc) ? formatLishiBibliography(bib, doc) : formatChicagoBibliography(bib, doc);
}

function formatCitationByStyle(style, kind, bib, doc, page = "") {
  const st = (style || "auto").toLowerCase();
  if (kind === "footnote") {
    if (st === "chicago") return formatChicagoFootnote(bib, doc, page);
    if (st === "lishi") return formatLishiFootnote(bib, doc, page);
    return formatAutoFootnote(bib, doc, page);
  }
  if (st === "chicago") return formatChicagoBibliography(bib, doc);
  if (st === "lishi") return formatLishiBibliography(bib, doc);
  return formatAutoBibliography(bib, doc);
}

function initCitationAndBibTools() {
  const floatBar = $("#selectionFloatBar");
  const citeModal = $("#citePopoverModal");
  const bibModal = $("#bibEditorModal");
  if (!floatBar || !citeModal || !bibModal) return;

  const selState = { text: "", field: "original", start: 0, end: 0, segmentId: "page_1", prefix: "", suffix: "", overlapping: [] };
  const bibEditState = { docId: null, docObj: null, returnToCite: false };
  const colorPop = $("#selColorPopover");
  const hoverBubble = $("#annHoverBubble");
  const commentPop = $("#annCommentPopover");
  const commentInput = $("#annCommentInput");
  const commentQuote = $("#annCommentQuote");
  const commentDelBtn = $("#btnDeleteAnnComment");
  let activeCommentTarget = null;

  const hideColorPop = () => { if (colorPop) colorPop.classList.add("hidden"); };
  const hideFloatBar = () => {
    floatBar.classList.add("hidden");
    hideColorPop();
  };
  const hideCommentPop = () => {
    if (commentPop) commentPop.classList.add("hidden");
    activeCommentTarget = null;
  };
  const hideHoverBubble = () => { if (hoverBubble) hoverBubble.classList.add("hidden"); };

  const findOverlappingAnns = (segId, field, start, end) => {
    const anns = (state.currentDoc && Array.isArray(state.currentDoc.annotations)) ? state.currentDoc.annotations : [];
    const segs = (state.currentDoc && state.currentDoc.segments) || [];
    const seg = segs[state.activeSegIndex];
    const fullText = seg ? String(seg[field] || "") : "";
    return anns.filter((a) => {
      if (!a || String(a.segment_id || "") !== segId || String(a.field || "") !== field) return false;
      const sp = resolveAnnotationSpanJs(fullText, a);
      if (!sp) return false;
      return sp[0] < end && sp[1] > start;
    });
  };

  const checkTextSelection = (ev) => {
    if (!state.currentDoc) return hideFloatBar();
    const segs = (state.currentDoc && state.currentDoc.segments) || [];
    const seg = segs[state.activeSegIndex];
    if (!seg) return hideFloatBar();

    let field = "";
    let start = 0;
    let end = 0;
    let fullText = "";
    let anchorRect = null;

    const richEl = ev.target && ev.target.closest ? ev.target.closest(".seg-rich-view") : null;
    const ta = ev.target && ev.target.closest ? ev.target.closest(".seg-orig-input, .seg-trans-input") : null;
    if (richEl) {
      const offs = getSelectionOffsetsInRichView(richEl);
      if (!offs || offs.end - offs.start < 1) return hideFloatBar();
      field = richEl.dataset.field || (richEl.classList.contains("seg-rich-orig") ? "original" : "translation");
      start = offs.start;
      end = offs.end;
      fullText = String(seg[field] || "");
      const sel = window.getSelection();
      if (sel && sel.rangeCount) anchorRect = sel.getRangeAt(0).getBoundingClientRect();
    } else if (ta) {
      start = ta.selectionStart;
      end = ta.selectionEnd;
      if (typeof start !== "number" || typeof end !== "number" || end - start < 1) return hideFloatBar();
      field = ta.classList.contains("seg-orig-input") ? "original" : "translation";
      fullText = String(ta.value || "");
      anchorRect = ta.getBoundingClientRect();
    } else {
      return;
    }

    const rawSlice = fullText.slice(start, end);
    const picked = rawSlice.trim();
    if (!picked) return hideFloatBar();

    // Trim leading/trailing whitespace from anchor range for cleaner Markdown output
    const leadWs = rawSlice.length - rawSlice.trimStart().length;
    const trailWs = rawSlice.length - rawSlice.trimEnd().length;
    const cleanStart = start + leadWs;
    const cleanEnd = Math.max(cleanStart + 1, end - trailWs);
    const segId = getActiveSegmentId(seg, state.activeSegIndex);
    const overlapping = findOverlappingAnns(segId, field, cleanStart, cleanEnd);

    selState.text = picked;
    selState.field = field;
    selState.start = cleanStart;
    selState.end = cleanEnd;
    selState.segmentId = segId;
    selState.prefix = fullText.slice(Math.max(0, cleanStart - 16), cleanStart);
    selState.suffix = fullText.slice(cleanEnd, Math.min(fullText.length, cleanEnd + 16));
    selState.overlapping = overlapping;

    const boldBtn = $("#btnSelBold");
    if (boldBtn) boldBtn.classList.toggle("active", overlapping.some((a) => a.is_bold));
    const clearBtn = $("#btnSelClearStyle");
    if (clearBtn) clearBtn.classList.toggle("hidden", overlapping.length === 0);

    floatBar.classList.remove("hidden");
    hideColorPop();
    const barW = floatBar.offsetWidth || 380;
    const barH = floatBar.offsetHeight || 38;
    const cx = ev.clientX || (anchorRect ? (anchorRect.left + anchorRect.width / 2) : 200);
    const cy = (anchorRect && anchorRect.top > 40) ? anchorRect.top : (ev.clientY || 120);
    const left = Math.max(10, Math.min(cx - barW / 2, window.innerWidth - barW - 10));
    const top = Math.max(10, cy - barH - 12);
    floatBar.style.left = `${Math.round(left)}px`;
    floatBar.style.top = `${Math.round(top)}px`;
  };

  const applyAnnotationUpdate = async (patch, { keepBar = false } = {}) => {
    if (!state.currentDoc) return;
    const targetDocId = state.currentDoc.id;
    const payload = {
      segment_id: selState.segmentId,
      field: selState.field,
      start_offset: selState.start,
      end_offset: selState.end,
      anchor_text: selState.text,
      prefix_context: selState.prefix,
      suffix_context: selState.suffix,
      ...patch,
    };
    try {
      const res = await api(`/api/documents/${encodeURIComponent(targetDocId)}/annotations`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.currentDoc.annotations = res.annotations || [];
      // If applied while in textarea edit mode, switch that column to rich view so styling is visible immediately
      const col = $(`#segmentsContainer .${selState.field === "original" ? "seg-col-orig" : "seg-col-trans"}`);
      const ta = col && col.querySelector(".seg-textarea");
      if (col && ta && !ta.classList.contains("hidden")) {
        setColumnEditMode(col, false);
      } else {
        refreshActiveRichViews();
      }
      if (!keepBar) hideFloatBar();
    } catch (e) {
      toast(`标注保存失败：${e.message}`, "error");
    }
  };

  const openCommentPopover = (target, anchorX, anchorY) => {
    if (!commentPop || !commentInput) return;
    hideFloatBar();
    hideHoverBubble();
    activeCommentTarget = target;
    const qText = target.anchorText || "";
    if (commentQuote) {
      commentQuote.textContent = qText ? `“${qText.length > 70 ? qText.slice(0, 70) + "…" : qText}”` : "";
      commentQuote.classList.toggle("hidden", !qText);
    }
    commentInput.value = target.comment || "";
    if (commentDelBtn) commentDelBtn.classList.toggle("hidden", !target.annId || !(target.comment || "").trim());
    commentPop.classList.remove("hidden");
    const popW = commentPop.offsetWidth || 310;
    const popH = commentPop.offsetHeight || 190;
    const left = Math.max(12, Math.min((anchorX || window.innerWidth / 2) - popW / 2, window.innerWidth - popW - 12));
    const top = Math.max(12, Math.min((anchorY || 180) + 12, window.innerHeight - popH - 12));
    commentPop.style.left = `${Math.round(left)}px`;
    commentPop.style.top = `${Math.round(top)}px`;
    commentInput.focus();
  };

  const saveActiveComment = async () => {
    if (!activeCommentTarget || !state.currentDoc) return hideCommentPop();
    const txt = (commentInput.value || "").trim();
    const targetDocId = state.currentDoc.id;
    try {
      let res;
      if (activeCommentTarget.annId) {
        res = await api(`/api/annotations/${encodeURIComponent(activeCommentTarget.annId)}`, {
          method: "PUT",
          body: JSON.stringify({ comment: txt }),
        });
      } else if (txt) {
        res = await api(`/api/documents/${encodeURIComponent(targetDocId)}/annotations`, {
          method: "POST",
          body: JSON.stringify({
            segment_id: activeCommentTarget.segmentId,
            field: activeCommentTarget.field,
            start_offset: activeCommentTarget.start,
            end_offset: activeCommentTarget.end,
            anchor_text: activeCommentTarget.anchorText,
            prefix_context: activeCommentTarget.prefix || "",
            suffix_context: activeCommentTarget.suffix || "",
            comment: txt,
          }),
        });
      } else {
        return hideCommentPop();
      }
      state.currentDoc.annotations = (res && res.annotations) || [];
      const col = $(`#segmentsContainer .${activeCommentTarget.field === "original" ? "seg-col-orig" : "seg-col-trans"}`);
      const ta = col && col.querySelector(".seg-textarea");
      if (col && ta && !ta.classList.contains("hidden")) setColumnEditMode(col, false);
      else refreshActiveRichViews();
      hideCommentPop();
      toast(txt ? "批注已保存" : "批注已清除", "success");
    } catch (e) {
      toast(`批注保存失败：${e.message}`, "error");
    }
  };

  if ($("#btnSelBold")) {
    $("#btnSelBold").addEventListener("click", (e) => {
      e.stopPropagation();
      const currentlyBold = selState.overlapping.some((a) => a.is_bold);
      applyAnnotationUpdate({ is_bold: !currentlyBold });
    });
  }
  if ($("#btnSelColorToggle") && colorPop) {
    $("#btnSelColorToggle").addEventListener("click", (e) => {
      e.stopPropagation();
      const opening = colorPop.classList.contains("hidden");
      if (!opening) return hideColorPop();
      const rect = floatBar.getBoundingClientRect();
      colorPop.classList.remove("hidden");
      const popW = colorPop.offsetWidth || 220;
      const left = Math.max(10, Math.min(rect.right - popW, window.innerWidth - popW - 10));
      const top = Math.min(rect.bottom + 6, window.innerHeight - (colorPop.offsetHeight || 90) - 10);
      colorPop.style.left = `${Math.round(left)}px`;
      colorPop.style.top = `${Math.round(top)}px`;
    });
    colorPop.addEventListener("click", (e) => {
      const btn = e.target.closest(".sel-swatch");
      if (!btn) return;
      e.stopPropagation();
      if ("hl" in btn.dataset) applyAnnotationUpdate({ highlight_color: btn.dataset.hl });
      else if ("tc" in btn.dataset) applyAnnotationUpdate({ text_color: btn.dataset.tc });
    });
  }
  if ($("#btnSelComment")) {
    $("#btnSelComment").addEventListener("click", (e) => {
      e.stopPropagation();
      const existing = selState.overlapping.find((a) => (a.comment || "").trim()) || selState.overlapping[0] || null;
      const rect = floatBar.getBoundingClientRect();
      openCommentPopover({
        annId: existing ? existing.id : null,
        segmentId: selState.segmentId,
        field: selState.field,
        start: selState.start,
        end: selState.end,
        anchorText: selState.text,
        prefix: selState.prefix,
        suffix: selState.suffix,
        comment: existing ? (existing.comment || "") : "",
      }, rect.left + rect.width / 2, rect.bottom);
    });
  }
  if ($("#btnSelClearStyle")) {
    $("#btnSelClearStyle").addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!state.currentDoc || !selState.overlapping.length) return hideFloatBar();
      try {
        let latest = state.currentDoc.annotations || [];
        for (const a of selState.overlapping) {
          const res = await api(`/api/annotations/${encodeURIComponent(a.id)}`, { method: "DELETE" });
          latest = res.annotations || [];
        }
        state.currentDoc.annotations = latest;
        refreshActiveRichViews();
        hideFloatBar();
        toast("已清除该处样式与批注", "success");
      } catch (err) {
        toast(`清除失败：${err.message}`, "error");
      }
    });
  }
  if ($("#btnSaveAnnComment")) $("#btnSaveAnnComment").addEventListener("click", saveActiveComment);
  if ($("#btnCancelAnnComment")) $("#btnCancelAnnComment").addEventListener("click", hideCommentPop);
  if ($("#btnCloseAnnComment")) $("#btnCloseAnnComment").addEventListener("click", hideCommentPop);
  if (commentDelBtn) {
    commentDelBtn.addEventListener("click", async () => {
      if (!activeCommentTarget || !activeCommentTarget.annId) return hideCommentPop();
      commentInput.value = "";
      await saveActiveComment();
    });
  }
  if (commentInput) {
    commentInput.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        e.preventDefault();
        saveActiveComment();
      }
    });
  }

  const segContainer = $("#segmentsContainer");
  if (segContainer) {
    segContainer.addEventListener("mouseup", (e) => setTimeout(() => checkTextSelection(e), 10));
    segContainer.addEventListener("keyup", (e) => {
      if (e.shiftKey || e.key === "ArrowLeft" || e.key === "ArrowRight") checkTextSelection(e);
    });
    // Hover bubble preview on commented spans
    segContainer.addEventListener("mouseover", (e) => {
      const sp = e.target && e.target.closest ? e.target.closest(".ann-has-comment") : null;
      if (!sp || !hoverBubble || (commentPop && !commentPop.classList.contains("hidden"))) return;
      const cm = sp.dataset.comment || "";
      if (!cm) return;
      hoverBubble.textContent = cm;
      hoverBubble.classList.remove("hidden");
      const rect = sp.getBoundingClientRect();
      const bw = hoverBubble.offsetWidth || 220;
      const bh = hoverBubble.offsetHeight || 50;
      const left = Math.max(10, Math.min(rect.left + rect.width / 2 - bw / 2, window.innerWidth - bw - 10));
      const top = rect.top > bh + 16 ? (rect.top - bh - 8) : (rect.bottom + 8);
      hoverBubble.style.left = `${Math.round(left)}px`;
      hoverBubble.style.top = `${Math.round(top)}px`;
    });
    segContainer.addEventListener("mouseout", (e) => {
      const sp = e.target && e.target.closest ? e.target.closest(".ann-has-comment") : null;
      if (sp) hideHoverBubble();
    });
    // Click on commented span to edit or delete comment (when not dragging to select)
    segContainer.addEventListener("click", (e) => {
      const sp = e.target && e.target.closest ? e.target.closest(".ann-has-comment") : null;
      if (!sp || !state.currentDoc) return;
      const sel = window.getSelection();
      if (sel && !sel.isCollapsed && sel.toString().trim().length > 0) return;
      const annId = sp.dataset.commentAnnId;
      const ann = (state.currentDoc.annotations || []).find((a) => a && a.id === annId);
      if (!ann) return;
      e.stopPropagation();
      const rect = sp.getBoundingClientRect();
      openCommentPopover({
        annId: ann.id,
        segmentId: ann.segment_id,
        field: ann.field,
        start: ann.start_offset,
        end: ann.end_offset,
        anchorText: ann.anchor_text || sp.textContent || "",
        comment: ann.comment || "",
      }, rect.left + rect.width / 2, rect.bottom);
    });
  }
  document.addEventListener("mousedown", (e) => {
    if (!e.target.closest("#selectionFloatBar") && !e.target.closest("#selColorPopover")) hideFloatBar();
    if (!e.target.closest("#annCommentPopover") && !e.target.closest(".ann-has-comment")) hideCommentPop();
  });
  window.addEventListener("scroll", () => { hideFloatBar(); hideHoverBubble(); }, true);

  const refreshCitePreview = () => {
    if (!state.currentDoc) return;
    const style = $("#citeStyleSelect").value || "auto";
    const page = ($("#citePageInput").value || "").trim();
    const bib = normalizeBibJs(state.currentDoc.bib, state.currentDoc);
    const fn = formatCitationByStyle(style, "footnote", bib, state.currentDoc, page);
    $("#citeFootnotePreview").dataset.rawMd = fn;
    $("#citeFootnotePreview").innerHTML = renderCitationMarkdownHtml(fn);
  };

  const openCitePopover = (quoteText = "") => {
    if (!state.currentDoc) return toast("请先打开一篇文献", "error");
    hideFloatBar();
    const excEl = $("#citeQuoteExcerpt");
    if (quoteText) {
      excEl.textContent = `“${quoteText.length > 160 ? quoteText.slice(0, 160) + "…" : quoteText}”`;
      excEl.classList.remove("hidden");
    } else {
      excEl.classList.add("hidden");
    }
    let savedStyle = "auto";
    try { savedStyle = localStorage.getItem("ss_cite_style") || "auto"; } catch (_) {}
    $("#citeStyleSelect").value = savedStyle;
    $("#citePageInput").value = getCalibratedPage(state.currentDoc, state.activeSegIndex, state.viewer.pdfPage);
    refreshCitePreview();
    citeModal.classList.remove("hidden");
  };

  $("#btnSelCite").addEventListener("click", (e) => {
    e.stopPropagation();
    openCitePopover(selState.text);
  });

  $("#btnSelAskQa").addEventListener("click", (e) => {
    e.stopPropagation();
    hideFloatBar();
    const drawer = $("#qaDrawer");
    const splitQa = $("#splitParallelQa");
    if (drawer) drawer.classList.remove("hidden");
    if (splitQa) splitQa.classList.remove("hidden");
    const qaIn = $("#qaInput");
    if (qaIn) {
      qaIn.value = `关于这段文字：「${selState.text}」，请结合上下文帮我考证/解释：`;
      qaIn.focus();
    }
  });

  $("#btnSelToNote").addEventListener("click", (e) => {
    e.stopPropagation();
    hideFloatBar();
    if (!state.currentDoc) return;
    let style = "auto";
    try { style = localStorage.getItem("ss_cite_style") || "auto"; } catch (_) {}
    const page = getCalibratedPage(state.currentDoc, state.activeSegIndex, state.viewer.pdfPage);
    const bib = normalizeBibJs(state.currentDoc.bib, state.currentDoc);
    const fn = formatCitationByStyle(style, "footnote", bib, state.currentDoc, page);
    const noteEl = $("#docNotesInput");
    if (noteEl) {
      const block = `> 「${selState.text}」\n> ——${fn}`;
      noteEl.value = noteEl.value.trim() ? `${noteEl.value.trim()}\n\n${block}` : block;
      noteEl.dispatchEvent(new Event("input"));
      toast("已摘录至本页个人研究笔记（附规范脚注）", "success");
    }
  });

  $("#citeStyleSelect").addEventListener("change", () => {
    try { localStorage.setItem("ss_cite_style", $("#citeStyleSelect").value); } catch (_) {}
    refreshCitePreview();
  });
  $("#citePageInput").addEventListener("input", refreshCitePreview);
  $("#btnCloseCiteModal").addEventListener("click", () => citeModal.classList.add("hidden"));
  citeModal.addEventListener("click", (e) => { if (e.target.id === "citePopoverModal") citeModal.classList.add("hidden"); });

  $("#btnCiteCopyFootnote").addEventListener("click", async () => {
    const fnMd = $("#citeFootnotePreview").dataset.rawMd || $("#citeFootnotePreview").textContent || "";
    await copyCitationRichText(fnMd);
    toast("已复制规范脚注（含斜体格式，粘贴至 Word 自动保留）！", "success");
    citeModal.classList.add("hidden");
  });

  $("#btnCiteCopyQuoteAndNote").addEventListener("click", async () => {
    const fnMd = $("#citeFootnotePreview").dataset.rawMd || $("#citeFootnotePreview").textContent || "";
    const combined = selState.text ? `“${selState.text}”\n——${fnMd}` : fnMd;
    await copyCitationRichText(combined);
    toast("已复制引文与规范脚注！", "success");
    citeModal.classList.add("hidden");
  });

  $("#btnCiteAppendNote").addEventListener("click", () => {
    const fn = $("#citeFootnotePreview").dataset.rawMd || $("#citeFootnotePreview").textContent || "";
    const noteEl = $("#docNotesInput");
    if (noteEl) {
      const block = selState.text ? `> 「${selState.text}」\n> ——${fn}` : `> ${fn}`;
      noteEl.value = noteEl.value.trim() ? `${noteEl.value.trim()}\n\n${block}` : block;
      noteEl.dispatchEvent(new Event("input"));
      toast("已摘入本页研究笔记", "success");
    }
    citeModal.classList.add("hidden");
  });

  // ---- Bibliography Editor Modal ----
  const readBibForm = () => {
    const doiIsbn = ($("#bibDoiIsbn").value || "").trim();
    const isDoi = doiIsbn.startsWith("10.") || doiIsbn.toLowerCase().includes("doi.org");
    const offset = parseInt($("#bibPageOffset").value, 10);
    return {
      category: $("#bibCategory").value || "archive",
      language: normalizeBibLanguageJs($("#bibLanguage")?.value || ""),
      author: $("#bibAuthor").value.trim(),
      title: $("#bibTitle").value.trim(),
      translator: $("#bibTranslator").value.trim(),
      year: $("#bibYear").value.trim(),
      publisher: $("#bibPublisher").value.trim(),
      place: $("#bibPlace").value.trim(),
      journal: $("#bibJournal").value.trim(),
      volume: $("#bibVolume").value.trim(),
      issue: $("#bibIssue").value.trim(),
      archive_info: $("#bibArchiveInfo").value.trim(),
      doi: isDoi ? doiIsbn : "",
      isbn: !isDoi ? doiIsbn : "",
      page_offset: isNaN(offset) ? 0 : offset,
      body_start_pdf: parseInt($("#bibBodyStartPdf")?.value, 10) || 0,
      roman_start_pdf: parseInt($("#bibRomanStartPdf")?.value, 10) || 0,
      roman_uppercase: !!($("#bibRomanUpper")?.checked),
      manual_edited: true,
    };
  };

  bibEditState.previewMode = "auto";
  if ($("#bibPreviewModeBar")) {
    $("#bibPreviewModeBar").addEventListener("click", (e) => {
      const pill = e.target.closest(".bib-mode-pill");
      if (!pill || !pill.dataset.mode) return;
      bibEditState.previewMode = pill.dataset.mode;
      $$("#bibPreviewModeBar .bib-mode-pill").forEach((el) => el.classList.toggle("active", el === pill));
      updateBibLivePreview();
    });
  }

  const updateBibLivePreview = () => {
    const b = readBibForm();
    const isZh = isChineseBibJs(b, bibEditState.docObj);
    const mode = bibEditState.previewMode || "auto";
    const effStyle = mode === "auto" ? (isZh ? "lishi" : "chicago") : mode;
    const styleLabel = effStyle === "chicago" ? "Chicago 18th" : "《历史研究》";
    const badgeText = mode === "auto"
      ? (b.language === "zh"
          ? "已指定语种：中文文献 → 《历史研究》规范"
          : (b.language === "en"
              ? "已指定语种：外文文献 → Chicago 18th 规范"
              : (isZh ? "自动识别：中文文献 → 《历史研究》规范" : "自动识别：外文文献 → Chicago 18th 规范")))
      : `当前手动预览：${styleLabel}`;
    const bibMd = formatCitationByStyle(effStyle, "bibliography", b, bibEditState.docObj);
    const fnMd = formatCitationByStyle(effStyle, "footnote", b, bibEditState.docObj, "");
    const previewEl = $("#bibLivePreview");
    previewEl.dataset.bibMd = bibMd;
    previewEl.dataset.fnMd = fnMd;
    previewEl.innerHTML = `
      <div class="bib-lang-badge">${escapeHtml(badgeText)}</div>
      <div class="bib-preview-row">
        <div class="bib-preview-row-head">
          <span class="bib-preview-label">参考文献（${escapeHtml(styleLabel)}）</span>
          <button type="button" class="bib-preview-copy-btn" data-copy="bib">📋 复制</button>
        </div>
        <div class="bib-preview-text">${renderCitationMarkdownHtml(bibMd)}</div>
      </div>
      <div class="bib-preview-row">
        <div class="bib-preview-row-head">
          <span class="bib-preview-label">脚注（${escapeHtml(styleLabel)}）</span>
          <button type="button" class="bib-preview-copy-btn" data-copy="fn">📋 复制</button>
        </div>
        <div class="bib-preview-text">${renderCitationMarkdownHtml(fnMd)}</div>
      </div>
    `;
  };

  if ($("#bibLivePreview")) {
    $("#bibLivePreview").addEventListener("click", async (e) => {
      const btn = e.target.closest(".bib-preview-copy-btn");
      if (!btn) return;
      const previewEl = $("#bibLivePreview");
      const raw = btn.dataset.copy === "fn" ? (previewEl.dataset.fnMd || "") : (previewEl.dataset.bibMd || "");
      if (!raw) return;
      await copyCitationRichText(raw);
      toast(btn.dataset.copy === "fn" ? "已复制规范脚注（含斜体格式）" : "已复制规范参考文献（含斜体格式）", "success");
    });
  }

  const fillBibForm = (bib, docObj) => {
    const b = normalizeBibJs(bib, docObj);
    $("#bibCategory").value = b.category;
    if ($("#bibLanguage")) $("#bibLanguage").value = b.language || "";
    $("#bibAuthor").value = b.author;
    $("#bibTitle").value = b.title;
    $("#bibTranslator").value = b.translator;
    $("#bibYear").value = b.year;
    $("#bibPublisher").value = b.publisher;
    $("#bibPlace").value = b.place;
    $("#bibJournal").value = b.journal;
    $("#bibVolume").value = b.volume;
    $("#bibIssue").value = b.issue;
    $("#bibArchiveInfo").value = b.archive_info;
    $("#bibDoiIsbn").value = b.doi || b.isbn || "";
    $("#bibPageOffset").value = String(b.page_offset || 0);
    if ($("#bibBodyStartPdf")) $("#bibBodyStartPdf").value = String(b.body_start_pdf || 0);
    if ($("#bibRomanStartPdf")) $("#bibRomanStartPdf").value = String(b.roman_start_pdf || 0);
    if ($("#bibRomanUpper")) $("#bibRomanUpper").checked = !!b.roman_uppercase;
    updateBibLivePreview();
  };

  const openBibEditor = (docObj, returnToCite = false) => {
    if (!docObj) return toast("请先选择一篇文献", "error");
    bibEditState.docId = docObj.id;
    bibEditState.docObj = docObj;
    bibEditState.returnToCite = returnToCite;
    $("#bibCandList").classList.add("hidden");
    $("#bibCandList").innerHTML = "";
    $("#bibLookupQuery").value = docObj.title || "";
    fillBibForm(docObj.bib || {}, docObj);
    $("#btnBibExtractPage").classList.toggle("hidden", !(state.currentDoc && state.currentDoc.id === docObj.id && state.currentDoc.has_file));
    bibModal.classList.remove("hidden");
  };

  ["#bibCategory", "#bibLanguage", "#bibAuthor", "#bibTitle", "#bibTranslator", "#bibYear", "#bibPublisher", "#bibPlace", "#bibJournal", "#bibVolume", "#bibIssue", "#bibArchiveInfo", "#bibDoiIsbn", "#bibPageOffset", "#bibBodyStartPdf", "#bibRomanStartPdf", "#bibRomanUpper"].forEach((sel) => {
    if ($(sel)) $(sel).addEventListener("input", updateBibLivePreview);
    if ($(sel)) $(sel).addEventListener("change", updateBibLivePreview);
  });

  if ($("#btnEditDocBib")) $("#btnEditDocBib").addEventListener("click", () => openBibEditor(state.currentDoc, false));
  $("#btnCiteEditBib").addEventListener("click", () => {
    citeModal.classList.add("hidden");
    openBibEditor(state.currentDoc, true);
  });
  const closeBibModal = () => bibModal.classList.add("hidden");
  $("#btnCloseBibModal").addEventListener("click", closeBibModal);
  $("#btnCancelBibModal").addEventListener("click", closeBibModal);
  bibModal.addEventListener("click", (e) => { if (e.target.id === "bibEditorModal") closeBibModal(); });

  $("#btnBibWebLookup").addEventListener("click", async () => {
    const q = ($("#bibLookupQuery").value || "").trim();
    if (!q) return toast("请先输入书名、篇名、DOI 或 ISBN", "error");
    const cat = ($("#bibCategory") && $("#bibCategory").value) || "";
    showLoading("正在直连哈佛图书馆 / 国会图书馆 / Crossref 检索规范书目...");
    try {
      const res = await api("/api/bib/lookup", { method: "POST", body: JSON.stringify({ query: q, category: cat }) });
      const cands = res.candidates || [];
      const list = $("#bibCandList");
      if (!cands.length) {
        list.classList.add("hidden");
        return toast("未在哈佛图书馆 / 国会图书馆 / Crossref 找到匹配条目，可尝试换原题、DOI/ISBN 或点击「👁️ 识读当前扉页」", "info");
      }
      list.innerHTML = cands.map((c, i) => {
        const b = normalizeBibJs(c);
        const preview = formatAutoBibliography(b);
        return `<div class="bib-cand-item" data-idx="${i}"><strong>[${escapeHtml(c.source || "Web")}]</strong> ${renderCitationMarkdownHtml(preview)}</div>`;
      }).join("");
      list._cands = cands;
      list.classList.remove("hidden");
      toast(`找到 ${cands.length} 条候选书目，点击即可自动填充`, "success");
    } catch (e) {
      toast(`联网查书目失败：${e.message}`, "error");
    } finally {
      hideLoading();
    }
  });

  $("#bibCandList").addEventListener("click", (e) => {
    const item = e.target.closest(".bib-cand-item");
    if (!item) return;
    const cands = $("#bibCandList")._cands || [];
    const picked = cands[Number(item.dataset.idx)];
    if (picked) {
      const curOffset = parseInt($("#bibPageOffset").value, 10) || 0;
      fillBibForm({ ...picked, page_offset: curOffset }, bibEditState.docObj);
      $("#bibCandList").classList.add("hidden");
      toast("已自动填入规范出版信息，请核对后保存", "success");
    }
  });

  $("#btnBibExtractPage").addEventListener("click", async () => {
    if (!state.currentDoc || !state.currentDoc.has_file) return toast("当前文献没有可识读的扫描页", "error");
    const imgData = await captureOptimizedImageForOcr();
    if (!imgData) return toast("无法读取当前页图像", "error");
    showLoading("正在让视觉模型识读当前扉页/版权页的出版信息...");
    try {
      const res = await api("/api/ai/extract-bib", {
        method: "POST",
        body: JSON.stringify({ document_id: state.currentDoc.id, image_b64: imgData.b64, image_mime: imgData.mime }),
      });
      if (res.bib) {
        const curOffset = parseInt($("#bibPageOffset").value, 10) || 0;
        fillBibForm({ ...res.bib, page_offset: curOffset }, bibEditState.docObj);
        toast(`已从当前页提取出版信息（模型：${res.used_model || ""}）`, "success");
      }
    } catch (e) {
      toast(e.message, "error");
    } finally {
      hideLoading();
    }
  });

  const formatStandardizedDocTitleJs = (b) => {
    if (!b || (b.category !== "book" && b.category !== "article")) return "";
    let author = String(b.author || b.authors || "").trim();
    let title = String(b.title || "").trim();
    const yrM = String(b.year || "").match(/\d{4}/);
    const yr = yrM ? yrM[0] : "";
    if (!author || !title) return "";
    if (author.includes(",") && author.length > 36) {
      const firstA = author.split(",")[0].trim();
      author = hasCjkText(firstA) ? `${firstA}等` : `${firstA} et al.`;
    }
    title = title.replace(/[\\/]/g, " ").trim();
    if (title.length > 72) title = title.slice(0, 72).trim() + "…";
    return [author, title, yr].filter(Boolean).join("-");
  };

  $("#btnSaveBibModal").addEventListener("click", async () => {
    if (!bibEditState.docId) return;
    const bib = readBibForm();
    const autoRename = $("#chkBibAutoRename") ? $("#chkBibAutoRename").checked : true;
    const stdTitle = autoRename ? formatStandardizedDocTitleJs(bib) : "";
    const nextTitle = stdTitle || bib.title || (bibEditState.docObj && bibEditState.docObj.title) || "未命名文献";
    try {
      const res = await api(`/api/documents/${encodeURIComponent(bibEditState.docId)}`, {
        method: "PUT",
        body: JSON.stringify({
          bib,
          title: nextTitle,
          era: bib.year || (bibEditState.docObj && bibEditState.docObj.era) || "",
          source_citation: bib.archive_info || (bibEditState.docObj && bibEditState.docObj.source_citation) || "",
        }),
      });
      const updated = res.document;
      if (state.currentDoc && state.currentDoc.id === updated.id) {
        state.currentDoc = updated;
        $("#docTitleInput").value = updated.title || "";
        $("#docEraInput").value = updated.era || "";
        $("#docCitationInput").value = updated.source_citation || "";
      }
      const dIdx = state.documents.findIndex((d) => d.id === updated.id);
      if (dIdx >= 0) state.documents[dIdx] = updated;
      const aIdx = (archiveState.docs || []).findIndex((d) => d.id === updated.id);
      if (aIdx >= 0) {
        archiveState.docs[aIdx].bib = updated.bib;
        archiveState.docs[aIdx].title = updated.title;
        archiveState.docs[aIdx].source_citation = updated.source_citation;
        renderArchiveList();
      }
      renderDocSelect();
      closeBibModal();
      toast("书目信息与页码偏移已保存！", "success");
      if (bibEditState.returnToCite) openCitePopover(selState.text);
    } catch (e) {
      toast(`保存书目失败：${e.message}`, "error");
    }
  });

  // ---- Project Archive Catalog Bibliography Buttons ----
  if ($("#bibExportStyleSelect")) {
    $("#bibExportStyleSelect").addEventListener("change", () => renderArchiveList());
  }
  if ($("#btnCopyProjectBib")) {
    $("#btnCopyProjectBib").addEventListener("click", async () => {
      const pid = state.selectedProjectEditId || state.currentProjectId;
      if (!pid) return;
      const style = ($("#bibExportStyleSelect") && $("#bibExportStyleSelect").value) || "auto";
      try {
        const res = await api(`/api/projects/${encodeURIComponent(pid)}/bibliography?style=${encodeURIComponent(style)}`);
        await copyCitationRichText(res.text || "");
        const styleName = style === "chicago" ? "Chicago 18th" : (style === "lishi" ? "《历史研究》" : "自动按语种");
        toast(`已按「${styleName}」复制本项目全部参考文献表（共 ${(res.entries || []).length} 条）`, "success");
      } catch (e) {
        toast(`复制参考文献表失败：${e.message}`, "error");
      }
    });
  }
  if ($("#projectProcessedList")) {
    $("#projectProcessedList").addEventListener("click", async (e) => {
      const editBtn = e.target.closest(".btn-card-edit-bib");
      if (editBtn) {
        e.stopPropagation();
        const docObj = (archiveState.docs || []).find((d) => d.id === editBtn.dataset.docid);
        if (docObj) openBibEditor(docObj, false);
        return;
      }
      const copyBtn = e.target.closest(".btn-card-copy-bib");
      if (copyBtn) {
        e.stopPropagation();
        const docObj = (archiveState.docs || []).find((d) => d.id === copyBtn.dataset.docid);
        if (!docObj) return;
        const style = ($("#bibExportStyleSelect") && $("#bibExportStyleSelect").value) || "auto";
        const bib = normalizeBibJs(docObj.bib, docObj);
        const text = formatCitationByStyle(style, "bibliography", bib, docObj);
        await copyCitationRichText(text);
        toast("已复制规范参考文献条目（含斜体格式）！", "success");
      }
    }, true);
  }
}

const _autoBibAttempted = new Set();
async function sniffPdfBibInBackground(docId, pdfDoc) {
  if (state.settings.ocr_provider_id === "minicpm") return;
  if (!docId || !pdfDoc || _autoBibAttempted.has(docId)) return;
  const doc = state.currentDoc && state.currentDoc.id === docId ? state.currentDoc : state.documents.find((d) => d.id === docId);
  if (!doc) return;
  const b = doc.bib || {};
  if (b.manual_edited || b.author || b.authors || b.publisher || b.journal || b.container_title) return;
  _autoBibAttempted.add(docId);
  try {
    const maxPages = Math.min(pdfDoc.numPages || 1, 5);
    const chunks = [];
    for (let p = 1; p <= maxPages; p++) {
      const page = await pdfDoc.getPage(p);
      const tc = await page.getTextContent();
      const txt = (tc.items || []).map((it) => it.str || "").join(" ").replace(/\s+/g, " ").trim();
      if (txt) chunks.push(txt);
      if (/10\.\d{4,9}\/[-._;()/:A-Za-z0-9]+/.test(txt)) break;
    }
    const sample = chunks.join("\n").slice(0, 8000);
    if (!sample) return;
    const res = await api(`/api/documents/${encodeURIComponent(docId)}/auto-bib`, {
      method: "POST",
      body: JSON.stringify({ text: sample }),
    });
    if (res && res.enriched && res.document) {
      const upd = res.document;
      const dIdx = state.documents.findIndex((d) => d.id === upd.id);
      if (dIdx >= 0) state.documents[dIdx] = upd;
      if (state.currentDoc && state.currentDoc.id === upd.id) {
        state.currentDoc.bib = upd.bib;
        if (upd.title) {
          state.currentDoc.title = upd.title;
          if ($("#docTitleInput")) $("#docTitleInput").value = upd.title;
        }
        if (upd.era && !$("#docEraInput").value) $("#docEraInput").value = upd.era;
      }
      renderDocSelect();
      const label = (upd.bib && (upd.bib.author || upd.bib.authors || upd.bib.publisher || upd.bib.journal)) || upd.title;
      toast(`📚 已在后台通过 ${res.method || "自动识别"} 补全规范书目并规范标题（${label}）`, "success");
    }
  } catch (_) {
  }
}


// =========================================================================
// DocuLab v3.4.0 & v3.5.0 Features Module
// =========================================================================

const v35State = {
  docSearchMatches: [],
  docSearchIdx: 0,
  projEntities: [],
  projNotesData: null,
};

function updateParamCapsuleLabel() {
  const lbl = $("#paramCapsuleLabel");
  if (!lbl) return;
  const dtMap = { handwritten: "手写体", print: "印刷体", mixed: "混排", historical_visual: "历史图像" };
  const stMap = { academic: "学术信达", fluent: "深度润色", literal: "逐句直译" };
  const dt = dtMap[$("#docTypeSelect")?.value] || "手写体";
  const slRaw = ($("#sourceLangSelect")?.value || "自动识别").split(" ")[0].split("(")[0].trim();
  const tl = $("#targetLangSelect")?.value || "简体中文";
  const st = stMap[$("#transStyleSelect")?.value] || "学术信达";
  lbl.textContent = `${dt} · ${slRaw} → ${tl} · ${st}`;
}

function runDocSearch(query) {
  const q = (query || "").trim().toLowerCase();
  const countEl = $("#docSearchCount");
  v35State.docSearchMatches = [];
  v35State.docSearchIdx = 0;
  if (!q || !state.currentDoc) {
    clearRichSearchHighlights();
    if (countEl) countEl.textContent = "";
    return;
  }
  const segs = state.currentDoc.segments || [];
  const fields = ["original", "translation", "note", "user_note"];
  segs.forEach((seg, segIdx) => {
    fields.forEach((f) => {
      const txt = String(seg[f] || "");
      const low = txt.toLowerCase();
      let pos = 0;
      while (pos < low.length) {
        const hit = low.indexOf(q, pos);
        if (hit === -1) break;
        v35State.docSearchMatches.push({ segIdx, field: f, start: hit, end: hit + q.length });
        pos = hit + Math.max(1, q.length);
      }
    });
  });
  if (!v35State.docSearchMatches.length) {
    clearRichSearchHighlights();
    if (countEl) countEl.textContent = "0 / 0";
    return;
  }
  jumpToDocSearchMatch(0);
}

function clearRichSearchHighlights() {
  const marks = $$("#segmentsContainer mark.doc-search-hit");
  marks.forEach((mk) => {
    const parent = mk.parentNode;
    if (!parent) return;
    while (mk.firstChild) parent.insertBefore(mk.firstChild, mk);
    parent.removeChild(mk);
    parent.normalize();
  });
}

function highlightRichViewMatch(richEl, startOffset, endOffset) {
  if (!richEl || endOffset <= startOffset) return false;
  const walker = document.createTreeWalker(richEl, NodeFilter.SHOW_TEXT, null);
  let pos = 0;
  const slices = [];
  let node;
  while ((node = walker.nextNode())) {
    const len = node.nodeValue ? node.nodeValue.length : 0;
    const nodeStart = pos;
    const nodeEnd = pos + len;
    if (nodeEnd > startOffset && nodeStart < endOffset && len > 0) {
      slices.push({
        node,
        s: Math.max(0, startOffset - nodeStart),
        e: Math.min(len, endOffset - nodeStart),
      });
    }
    pos = nodeEnd;
    if (pos >= endOffset) break;
  }
  if (!slices.length) return false;
  let firstMark = null;
  // Wrap in reverse order so earlier node offsets stay valid
  for (let i = slices.length - 1; i >= 0; i--) {
    const { node: tNode, s, e } = slices[i];
    const range = document.createRange();
    range.setStart(tNode, s);
    range.setEnd(tNode, e);
    const mk = document.createElement("mark");
    mk.className = "doc-search-hit";
    try {
      range.surroundContents(mk);
      firstMark = mk;
    } catch (_) {
      const frag = range.extractContents();
      mk.appendChild(frag);
      range.insertNode(mk);
      firstMark = mk;
    }
  }
  if (firstMark) {
    firstMark.scrollIntoView({ behavior: "smooth", block: "center" });
    return true;
  }
  return false;
}

async function jumpToDocSearchMatch(idx) {
  const list = v35State.docSearchMatches;
  const countEl = $("#docSearchCount");
  clearRichSearchHighlights();
  if (!list.length) {
    if (countEl) countEl.textContent = "0 / 0";
    return;
  }
  const n = ((idx % list.length) + list.length) % list.length;
  v35State.docSearchIdx = n;
  const m = list[n];
  if (countEl) countEl.textContent = `${n + 1} / ${list.length}`;
  if (state.activeSegIndex !== m.segIdx) {
    await switchToSegment(m.segIdx, { syncPdf: true });
  }
  setTimeout(() => {
    clearRichSearchHighlights();
    if (m.field === "original" || m.field === "translation") {
      const colSel = m.field === "original" ? ".seg-col-orig" : ".seg-col-trans";
      const col = $(`#segmentsContainer ${colSel}`);
      const richEl = col && col.querySelector(".seg-rich-view");
      if (richEl && !richEl.classList.contains("hidden")) {
        if (highlightRichViewMatch(richEl, m.start, m.end)) return;
      }
      const ta = col && col.querySelector("textarea");
      if (ta && !ta.classList.contains("hidden")) scrollTextareaToMatch(ta, m.start, m.end);
      return;
    }
    let ta = null;
    if (m.field === "note") ta = $("#activeSegNoteInput");
    else if (m.field === "user_note") ta = $("#docNotesInput");
    if (ta) scrollTextareaToMatch(ta, m.start, m.end);
  }, 40);
}

function openDocSearchBar() {
  const bar = $("#docSearchBar");
  const inp = $("#docSearchInput");
  if (!bar || !inp) return;
  bar.classList.remove("hidden");
  inp.focus();
  inp.select();
}

function closeDocSearchBar() {
  const bar = $("#docSearchBar");
  if (bar) bar.classList.add("hidden");
  clearRichSearchHighlights();
  v35State.docSearchMatches = [];
  if ($("#docSearchCount")) $("#docSearchCount").textContent = "";
}

const _ECAT_LABELS = {
  people: "人物",
  places: "地点",
  organizations: "机构",
  terms: "术语",
  dates: "纪年",
};

async function loadProjectEntities(projectId) {
  if (!projectId) return;
  try {
    const data = await api(`/api/projects/${encodeURIComponent(projectId)}/entities`);
    v35State.projEntities = data.entities || [];
    if ($("#projEntitiesCount")) {
      $("#projEntitiesCount").textContent = data.total ? `(${data.total})` : "";
    }
    renderProjectEntitiesList();
  } catch (e) {
    console.warn("loadProjectEntities failed:", e);
  }
}

function renderProjectEntitiesList() {
  const el = $("#projectEntitiesList");
  if (!el) return;
  const activeCatBtn = $("#entityCatFilterRow .filter-chip.active");
  const cat = activeCatBtn ? activeCatBtn.dataset.ecat : "all";
  const kw = ($("#projEntitySearch")?.value || "").trim().toLowerCase();
  const items = v35State.projEntities.filter((e) => {
    if (cat !== "all" && e.category !== cat) return false;
    if (kw && !e.display.toLowerCase().includes(kw) && !e.name.toLowerCase().includes(kw)) return false;
    return true;
  });
  if (!items.length) {
    el.innerHTML = `<div class="archive-empty">暂无跨文献实体索引（在「文献研读」中点击「更多 AI → 提取历史实体」后将自动汇总于此）。</div>`;
    return;
  }
  const pid = state.selectedProjectEditId;
  el.innerHTML = items.map((e) => {
    const occHtml = (e.occurrences || []).slice(0, 12).map((o) =>
      `<button type="button" class="entity-occ-chip" data-pid="${escapeHtml(pid)}" data-docid="${escapeHtml(o.doc_id)}" data-seg="${o.seg_idx}" data-page="${o.pdf_page}" title="${escapeHtml(o.snippet || "")}">${escapeHtml(o.doc_title)} · ${escapeHtml(o.page_label)}</button>`
    ).join("");
    return `
      <div class="entity-index-card">
        <div class="entity-index-top">
          <span class="entity-cat-pill">${escapeHtml(_ECAT_LABELS[e.category] || e.category)}</span>
          <span class="entity-index-name">${escapeHtml(e.display)}</span>
          <span class="entity-index-meta">${e.doc_count} 篇文献 · ${e.mention_count} 处提及</span>
        </div>
        <div class="entity-occ-list">${occHtml}</div>
      </div>`;
  }).join("");
}

async function loadProjectNotes(projectId) {
  if (!projectId) return;
  try {
    const data = await api(`/api/projects/${encodeURIComponent(projectId)}/notes`);
    v35State.projNotesData = data;
    if ($("#projNotesCount")) {
      $("#projNotesCount").textContent = data.total_notes ? `(${data.total_notes})` : "";
    }
    renderProjectNotesList();
  } catch (e) {
    console.warn("loadProjectNotes failed:", e);
  }
}

function renderProjectNotesList() {
  const el = $("#projectNotesList");
  if (!el) return;
  const data = v35State.projNotesData;
  const groups = (data && data.groups) || [];
  if (!groups.length) {
    el.innerHTML = `<div class="archive-empty">当前项目暂无个人研读笔记（在文献研读底部「本页个人校勘与研究笔记」记录后会自动汇总于此）。</div>`;
    return;
  }
  const pid = state.selectedProjectEditId;
  el.innerHTML = groups.map((g) => {
    const rows = (g.notes || []).map((n) => `
      <div class="notes-item-row" data-pid="${escapeHtml(pid)}" data-docid="${escapeHtml(g.doc_id)}" data-seg="${n.seg_idx}" data-page="${n.pdf_page}" title="点击跳转至该页">
        <div class="notes-item-page">${escapeHtml(n.page_label)}</div>
        <div class="notes-item-body">${escapeHtml(n.user_note)}</div>
        ${n.excerpt ? `<div class="notes-item-excerpt">摘录语境：${escapeHtml(n.excerpt)}</div>` : ""}
      </div>`).join("");
    return `
      <div class="notes-doc-group">
        <div class="notes-doc-title">
          <span>${escapeHtml(g.doc_title)}</span>
          <span style="font-size:11.5px;color:var(--text-muted);font-weight:500;">${g.note_count} 条笔记</span>
        </div>
        ${rows}
      </div>`;
  }).join("");
}

function initV34V35Features() {
  // 1. Parameter Capsule
  const capBtn = $("#btnParamCapsule");
  const capPop = $("#paramPopover");
  if (capBtn && capPop) {
    updateParamCapsuleLabel();
    capBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = capPop.classList.contains("hidden");
      capPop.classList.toggle("hidden", !willOpen);
      capBtn.classList.toggle("open", willOpen);
    });
    ["#docTypeSelect", "#sourceLangSelect", "#targetLangSelect", "#transStyleSelect"].forEach((sel) => {
      const el = $(sel);
      if (el) el.addEventListener("change", updateParamCapsuleLabel);
    });
    document.addEventListener("click", (e) => {
      if (!e.target.closest("#paramCapsuleWrap")) {
        capPop.classList.add("hidden");
        capBtn.classList.remove("open");
      }
      if (!e.target.closest("#pageGridWrap") && $("#pageGridPopover")) {
        $("#pageGridPopover").classList.add("hidden");
      }
    });
  }

  // 2. Focus Reading Mode
  const focusBtn = $("#btnFocusMode");
  if (focusBtn) {
    focusBtn.addEventListener("click", () => {
      document.body.classList.toggle("focus-mode");
      const active = document.body.classList.contains("focus-mode");
      focusBtn.innerHTML = active
        ? `<svg class="ui-ic ui-ic-sm"><use href="#ic-focus"/></svg>退出专注`
        : `<svg class="ui-ic ui-ic-sm"><use href="#ic-focus"/></svg>专注`;
    });
  }

  // 3. Long-Book Page Grid Picker
  const pgToggle = $("#btnPageGridToggle");
  const pgPop = $("#pageGridPopover");
  if (pgToggle && pgPop) {
    pgToggle.addEventListener("click", (e) => {
      e.stopPropagation();
      const opening = pgPop.classList.contains("hidden");
      pgPop.classList.toggle("hidden", !opening);
      if (opening) renderPageGridPopover();
    });
    if ($("#pageGridFilters")) {
      $("#pageGridFilters").addEventListener("click", (e) => {
        const btn = e.target.closest(".pg-filter-btn");
        if (!btn) return;
        $$("#pageGridFilters .pg-filter-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderPageGridPopover();
      });
    }
    if ($("#pageGridCells")) {
      $("#pageGridCells").addEventListener("click", async (e) => {
        const cell = e.target.closest(".pg-cell");
        if (!cell) return;
        pgPop.classList.add("hidden");
        if (cell.dataset.docId) {
          await selectDocument(cell.dataset.docId);
          return;
        }
        const idx = cell.dataset.idx !== undefined ? parseInt(cell.dataset.idx, 10) : NaN;
        const pdfPage = cell.dataset.pdfPage !== undefined ? parseInt(cell.dataset.pdfPage, 10) : NaN;
        if (!Number.isNaN(idx)) {
          await switchToSegment(idx, { syncPdf: true });
        } else if (!Number.isNaN(pdfPage) && state.viewer.isPdf) {
          await jumpToPdfPageAndSync(pdfPage);
        }
      });
    }
  }

  // 4. In-Document Fast Search (Cmd/Ctrl+F)
  if ($("#btnOpenDocSearch")) $("#btnOpenDocSearch").addEventListener("click", openDocSearchBar);
  if ($("#btnDocSearchClose")) $("#btnDocSearchClose").addEventListener("click", closeDocSearchBar);
  if ($("#btnDocSearchPrev")) $("#btnDocSearchPrev").addEventListener("click", () => jumpToDocSearchMatch(v35State.docSearchIdx - 1));
  if ($("#btnDocSearchNext")) $("#btnDocSearchNext").addEventListener("click", () => jumpToDocSearchMatch(v35State.docSearchIdx + 1));
  if ($("#docSearchInput")) {
    $("#docSearchInput").addEventListener("input", (e) => runDocSearch(e.target.value));
    $("#docSearchInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        jumpToDocSearchMatch(v35State.docSearchIdx + (e.shiftKey ? -1 : 1));
      } else if (e.key === "Escape") {
        closeDocSearchBar();
      }
    });
  }
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "f") {
      const wb = $("#view-workbench");
      if (wb && wb.classList.contains("active") && state.currentDoc && (state.currentDoc.segments || []).length) {
        e.preventDefault();
        openDocSearchBar();
      }
    } else if (e.key === "Escape") {
      if ($("#docSearchBar") && !$("#docSearchBar").classList.contains("hidden")) {
        closeDocSearchBar();
      } else if (document.body.classList.contains("focus-mode")) {
        document.body.classList.remove("focus-mode");
        if ($("#btnFocusMode")) $("#btnFocusMode").innerHTML = `<svg class="ui-ic ui-ic-sm"><use href="#ic-focus"/></svg>专注`;
      }
    }
  });

  // 5. Highlight-to-Glossary (存为术语)
  const qgModal = $("#quickGlossaryModal");
  if ($("#btnSelToGlossary") && qgModal) {
    $("#btnSelToGlossary").addEventListener("click", () => {
      const selText = (window.getSelection ? String(window.getSelection()) : "").trim();
      const activeTa = document.activeElement;
      let picked = selText;
      if (!picked && activeTa && (activeTa.tagName === "TEXTAREA" || activeTa.tagName === "INPUT")) {
        picked = activeTa.value.substring(activeTa.selectionStart || 0, activeTa.selectionEnd || 0).trim();
      }
      if ($("#selectionFloatBar")) $("#selectionFloatBar").classList.add("hidden");
      $("#qgSourceInput").value = picked;
      $("#qgTargetInput").value = "";
      $("#qgNoteInput").value = "";
      qgModal.classList.remove("hidden");
      (picked ? $("#qgTargetInput") : $("#qgSourceInput")).focus();
    });
    const closeQg = () => qgModal.classList.add("hidden");
    $("#btnCloseQuickGlossary").addEventListener("click", closeQg);
    $("#btnCancelQuickGlossary").addEventListener("click", closeQg);
    $("#btnConfirmQuickGlossary").addEventListener("click", async () => {
      const src = ($("#qgSourceInput").value || "").trim();
      const tgt = ($("#qgTargetInput").value || "").trim();
      const note = ($("#qgNoteInput").value || "").trim();
      if (!src || !tgt) return toast("请填写原文术语与统一标准译名", "error");
      const proj = state.projects.find((p) => p.id === state.currentProjectId);
      if (!proj) return toast("未找到当前研究项目", "error");
      const glossary = Array.isArray(proj.glossary) ? [...proj.glossary] : [];
      const existsIdx = glossary.findIndex((g) => (g.source || "").trim().toLowerCase() === src.toLowerCase());
      if (existsIdx >= 0) glossary[existsIdx] = { source: src, target: tgt, note: note || glossary[existsIdx].note || "" };
      else glossary.push({ source: src, target: tgt, note });
      try {
        const res = await api(`/api/projects/${encodeURIComponent(proj.id)}`, {
          method: "PUT",
          body: JSON.stringify({ glossary }),
        });
        const pIdx = state.projects.findIndex((p) => p.id === proj.id);
        if (pIdx >= 0 && res.project) state.projects[pIdx] = res.project;
        closeQg();
        toast(`已存入项目术语表：「${src} → ${tgt}」`, "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  // 5b. Highlight-to-Phrasebank (存为表达)
  if ($("#btnSelToPhrase")) {
    $("#btnSelToPhrase").addEventListener("click", async () => {
      const selText = (window.getSelection ? String(window.getSelection()) : "").trim();
      const activeTa = document.activeElement;
      let picked = selText;
      if (!picked && activeTa && (activeTa.tagName === "TEXTAREA" || activeTa.tagName === "INPUT")) {
        picked = activeTa.value.substring(activeTa.selectionStart || 0, activeTa.selectionEnd || 0).trim();
      }
      if ($("#selectionFloatBar")) $("#selectionFloatBar").classList.add("hidden");
      if (!picked) return toast("请先选中一段要收藏的学术表达", "error");
      if (!window.DocuLabWriter || typeof window.DocuLabWriter.saveQuickPhrase !== "function") {
        return toast("写作模块尚未就绪", "error");
      }
      try {
        await window.DocuLabWriter.saveQuickPhrase(picked, state.currentProjectId, state.currentDocId);
        toast("已存入论文写作「表达语料库」", "success");
      } catch (err) {
        toast(err.message || "保存表达失败", "error");
      }
    });
  }

  // 6. Project Memory Sub-Tabs (文献书目 / 实体索引 / 笔记总览)
  if ($("#projSubtabs")) {
    $("#projSubtabs").addEventListener("click", (e) => {
      const btn = e.target.closest(".proj-subtab");
      if (!btn) return;
      const tab = btn.dataset.projTab;
      $$("#projSubtabs .proj-subtab").forEach((b) => b.classList.toggle("active", b === btn));
      $("#projTabBib").classList.toggle("hidden", tab !== "bib");
      $("#projTabEntities").classList.toggle("hidden", tab !== "entities");
      $("#projTabNotes").classList.toggle("hidden", tab !== "notes");
      if ($("#projBibActions")) $("#projBibActions").classList.toggle("hidden", tab !== "bib");
      if ($("#projNotesActions")) $("#projNotesActions").classList.toggle("hidden", tab !== "notes");
    });
  }
  if ($("#entityCatFilterRow")) {
    $("#entityCatFilterRow").addEventListener("click", (e) => {
      const chip = e.target.closest(".filter-chip");
      if (!chip) return;
      $$("#entityCatFilterRow .filter-chip").forEach((c) => c.classList.toggle("active", c === chip));
      renderProjectEntitiesList();
    });
  }
  if ($("#projEntitySearch")) {
    $("#projEntitySearch").addEventListener("input", renderProjectEntitiesList);
  }
  if ($("#projectEntitiesList")) {
    $("#projectEntitiesList").addEventListener("click", (e) => {
      const chip = e.target.closest(".entity-occ-chip");
      if (!chip) return;
      jumpToKnowledgeHit(chip.dataset.pid, chip.dataset.docid, parseInt(chip.dataset.seg, 10) || 0, parseInt(chip.dataset.page, 10) || 1);
    });
  }
  if ($("#projectNotesList")) {
    $("#projectNotesList").addEventListener("click", (e) => {
      const row = e.target.closest(".notes-item-row");
      if (!row) return;
      jumpToKnowledgeHit(row.dataset.pid, row.dataset.docid, parseInt(row.dataset.seg, 10) || 0, parseInt(row.dataset.page, 10) || 1);
    });
  }
  if ($("#btnCopyAllProjectNotes")) {
    $("#btnCopyAllProjectNotes").addEventListener("click", async () => {
      const groups = (v35State.projNotesData && v35State.projNotesData.groups) || [];
      if (!groups.length) return toast("当前项目暂无可复制的个人笔记", "info");
      const lines = [];
      groups.forEach((g) => {
        lines.push(`## ${g.doc_title}`);
        (g.notes || []).forEach((n) => {
          lines.push(`- **${n.page_label}**：${n.user_note}`);
        });
        lines.push("");
      });
      await navigator.clipboard.writeText(lines.join("\n"));
      toast(`已复制本项目全部 ${v35State.projNotesData.total_notes} 条个人笔记`, "success");
    });
  }

  // 7. AI Suggest Glossary
  if ($("#btnSuggestGlossary")) {
    $("#btnSuggestGlossary").addEventListener("click", async () => {
      const pid = state.selectedProjectEditId;
      if (!pid) return;
      showLoading("正在扫描本项目已处理文献，提取候选专名术语...");
      try {
        const res = await api(`/api/projects/${encodeURIComponent(pid)}/suggest-glossary`, {
          method: "POST",
          body: JSON.stringify({}),
        });
        const list = res.suggestions || [];
        const box = $("#glossarySuggestBox");
        if (!box) return;
        if (!list.length) {
          toast("未发现新的候选术语（现有术语表已较完整）", "info");
          box.classList.add("hidden");
          return;
        }
        box.classList.remove("hidden");
        box.innerHTML = `
          <div class="glossary-suggest-head">
            <span>AI 提取到 ${list.length} 条新候选术语（勾选后批量加入）</span>
            <div class="btn-row" style="gap:6px;">
              <button type="button" class="btn btn-primary btn-xs" id="btnApplySuggestedGlossary">批量加入术语表</button>
              <button type="button" class="btn btn-ghost btn-xs" id="btnCloseSuggestBox">收起</button>
            </div>
          </div>
          <div class="glossary-suggest-list">
            ${list.map((item, i) => `
              <label class="glossary-suggest-item">
                <input type="checkbox" class="gs-chk" data-idx="${i}" checked />
                <strong>${escapeHtml(item.source)}</strong>
                <span style="color:var(--text-muted);">→</span>
                <span>${escapeHtml(item.target)}</span>
                ${item.note ? `<span style="color:var(--text-muted);font-size:11.5px;">（${escapeHtml(item.note)}）</span>` : ""}
              </label>`).join("")}
          </div>`;
        $("#btnCloseSuggestBox").addEventListener("click", () => box.classList.add("hidden"));
        $("#btnApplySuggestedGlossary").addEventListener("click", () => {
          const cur = collectGlossaryFromDOM();
          const existSet = new Set(cur.map((g) => (g.source || "").toLowerCase()));
          let added = 0;
          $$("#glossarySuggestBox .gs-chk:checked").forEach((chk) => {
            const item = list[parseInt(chk.dataset.idx, 10)];
            if (item && !existSet.has(item.source.toLowerCase())) {
              cur.push({ source: item.source, target: item.target, note: item.note || "" });
              existSet.add(item.source.toLowerCase());
              added++;
            }
          });
          renderGlossaryRows(cur);
          box.classList.add("hidden");
          toast(`已加入 ${added} 条术语，请点击上方「保存项目记忆」永久保存`, "success");
        });
      } catch (err) {
        toast(err.message, "error");
      } finally {
        hideLoading();
      }
    });
  }

  // 8. Obsidian Notes-Only Toggle & One-Click Project Sync + MOC
  if ($("#obsNotesOnly")) {
    $("#obsNotesOnly").addEventListener("change", refreshObsidianPreview);
  }
  if ($("#btnObsSyncProject")) {
    $("#btnObsSyncProject").addEventListener("click", async () => {
      const pid = state.currentProjectId;
      if (!pid) return toast("请先选择一个研究项目", "error");
      const vaultPath = ($("#obsVaultPath")?.value || "").trim();
      if (!vaultPath) return toast("请先填写 Obsidian Vault 本地绝对路径", "error");
      if (state.currentDoc) await saveCurrentDocument(true);
      try {
        const diff = await api("/api/obsidian/preview-sync-diff", {
          method: "POST",
          body: JSON.stringify({
            project_id: pid,
            vault_path: vaultPath,
            subfolder: ($("#obsSubfolder")?.value || "DocuLabSources").trim(),
            notes_only: $("#obsNotesOnly") ? $("#obsNotesOnly").checked : false,
          }),
        });
        const mocAct = diff.moc_exists ? "更新" : "新建";
        const ok = await window.DocuLabDialog.confirm(
          `同步前变动预览：\n· 将新建 ${diff.create_count} 篇文献笔记\n· 将增量更新 ${diff.update_count} 篇已有笔记（保留个人批注）\n· 跳过 ${diff.skip_count} 篇未处理/无笔记文献\n· 同时${mocAct}项目总览：${diff.moc_name}\n\n确认写入 Obsidian Vault 吗？`
        );
        if (!ok) return;
      } catch (e) {
        return toast(e.message, "error");
      }
      showLoading("正在增量同步当前项目全部已处理文献并更新项目总览 MOC...");
      try {
        const res = await api("/api/obsidian/sync-project", {
          method: "POST",
          body: JSON.stringify({
            project_id: pid,
            vault_path: vaultPath,
            subfolder: ($("#obsSubfolder")?.value || "DocuLabSources").trim(),
            template: $("#obsTemplate")?.value || "table",
            copy_image: $("#obsCopyImage") ? $("#obsCopyImage").checked : true,
            append_mode: $("#obsAppendMode") ? $("#obsAppendMode").checked : true,
            notes_only: $("#obsNotesOnly") ? $("#obsNotesOnly").checked : false,
            attachments_dir: ($("#obsAttachmentsDir")?.value || "attachments").trim() || "attachments",
          }),
        });
        const b = $("#obsSyncResult");
        if (b) {
          b.classList.remove("hidden");
          b.innerHTML = `✅ 项目整库同步完成：共扫描 ${res.synced_docs} 篇已处理文献（新建 ${res.created_docs} · 更新 ${res.updated_docs} · 无变动 ${res.unchanged_docs}），已生成总览 <strong>${escapeHtml(res.moc_filename)}</strong> · <a href="${escapeHtml(res.obsidian_uri)}" style="color:var(--primary);font-weight:700;">在 Obsidian 中打开总览 ↗</a>`;
        }
        toast(`项目同步完成：${res.synced_docs} 篇文献 + ${res.moc_filename}`, "success");
      } catch (err) {
        toast(err.message, "error");
      } finally {
        hideLoading();
      }
    });
  }
}



// =========================================================================
// DocuLab v3.5.1 Polish Module
// - Reader Font Size Controls (A- / A+, persisted)
// - Unified Minimalist Obsidian Rich Preview (strips sync comments, styles YAML/Callouts/Tables/Wikilinks)
// - Preview Target (Doc vs MOC) & Mode (Rendered vs Source) Switchers
// - Sync Status Hint & BibTeX / RIS Export
// =========================================================================

function applyReaderFontSize(px) {
  const clamped = Math.max(12, Math.min(22, Number(px) || 14));
  document.documentElement.style.setProperty("--reader-font-size", `${clamped}px`);
  const lbl = $("#fontSizeLabel");
  if (lbl) lbl.textContent = String(clamped);
  try { localStorage.setItem("doculab_reader_font_size", String(clamped)); } catch (_) {}
}

function updateObsidianSyncStatusHint() {
  const el = $("#obsSyncStatusHint");
  if (!el) return;
  const doc = state.currentDoc;
  if (!doc) {
    el.className = "obs-sync-hint";
    el.textContent = "请先选择文献，或直接点击「同步整项目 + 总览 MOC」";
    return;
  }
  const syncedAt = Number(doc.last_synced_at || 0);
  const updatedAt = Number(doc.updated_at || 0);
  if (!syncedAt) {
    el.className = "obs-sync-hint";
    el.textContent = `当前文献「${doc.title}」尚未同步至 Obsidian`;
    return;
  }
  const d = new Date(syncedAt * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  const ts = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (updatedAt > syncedAt + 2) {
    el.className = "obs-sync-hint dirty";
    el.textContent = `上次同步：${ts} · 自上次同步后有新校对或笔记待更新`;
  } else {
    el.className = "obs-sync-hint synced";
    el.textContent = `上次同步：${ts} · 当前文献已是最新同步状态`;
  }
}

function _obsInlineHtml(raw) {
  let s = escapeHtml(raw || "");
  s = s.replace(/&lt;br\s*\/?&gt;/gi, "<br>");
  s = s.replace(/\[\[([^\]]+)\]\]/g, (_, name) => `<span class="obs-wikilink">${name}</span>`);
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  return s;
}

function renderObsidianRichPreview(md) {
  if (!md || !md.trim()) return `<div class="archive-empty">暂无可预览内容</div>`;
  // Strip internal incremental sync HTML comments so preview stays clean
  let text = md.replace(/<!--\s*ss-(?:seg-start|seg-end|note):[^>]*-->\n?/g, "");
  const out = [];

  // Parse YAML frontmatter into a clean metadata & tag pill bar
  const fmMatch = text.match(/^---\n([\s\S]*?)\n---\n?/);
  if (fmMatch) {
    text = text.slice(fmMatch[0].length);
    const fmLines = fmMatch[1].split("\n");
    const kvs = [];
    const tags = [];
    let inTags = false;
    for (const ln of fmLines) {
      if (/^tags\s*:/i.test(ln)) { inTags = true; continue; }
      if (inTags && /^\s+-\s+(.+)$/.test(ln)) {
        tags.push(ln.replace(/^\s+-\s+/, "").trim());
        continue;
      }
      inTags = false;
      const m = ln.match(/^([a-zA-Z_]+)\s*:\s*"?(.*?)"?$/);
      if (m && ["project", "category", "era", "synced_at"].includes(m[1]) && m[2]) {
        const labelMap = { project: "课题", category: "类别", era: "年代", synced_at: "同步" };
        kvs.push(`<span class="obs-yaml-kv"><strong>${labelMap[m[1]]}：</strong>${escapeHtml(m[2])}</span>`);
      }
    }
    const tagHtml = tags.map((t) => `<span class="obs-yaml-tag">#${escapeHtml(t)}</span>`).join("");
    if (kvs.length || tagHtml) {
      out.push(`<div class="obs-yaml-bar">${kvs.join("")}${tagHtml}</div>`);
    }
  }

  const lines = text.split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();
    if (!trimmed || trimmed === "---") { i++; continue; }

    // Headings
    if (trimmed.startsWith("# ")) {
      out.push(`<h1>${_obsInlineHtml(trimmed.slice(2))}</h1>`); i++; continue;
    }
    if (trimmed.startsWith("## ")) {
      out.push(`<h2>${_obsInlineHtml(trimmed.slice(3))}</h2>`); i++; continue;
    }
    if (trimmed.startsWith("### ")) {
      out.push(`<h3>${_obsInlineHtml(trimmed.slice(4))}</h3>`); i++; continue;
    }
    if (trimmed.startsWith("<sub>") && trimmed.endsWith("</sub>")) {
      out.push(`<div class="obs-sub">${_obsInlineHtml(trimmed.slice(5, -6))}</div>`); i++; continue;
    }

    // Obsidian Callouts & Blockquotes
    if (trimmed.startsWith(">")) {
      const qLines = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        qLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i++;
      }
      const calloutM = qLines[0].match(/^\[!([a-zA-Z]+)\]([-+]?)\s*(.*)$/);
      if (calloutM) {
        const ctype = calloutM[1].toLowerCase();
        const fold = calloutM[2];
        const ctitle = calloutM[3] || ctype;
        const bodyLines = qLines.slice(1).map((bl) => {
          if (bl.startsWith("- ")) return `<li>${_obsInlineHtml(bl.slice(2))}</li>`;
          return `<div>${_obsInlineHtml(bl)}</div>`;
        });
        const bodyHtml = bodyLines.some((b) => b.startsWith("<li>"))
          ? `<ul>${bodyLines.join("")}</ul>`
          : bodyLines.join("");
        if (fold === "-" || fold === "+") {
          out.push(`<details class="obs-callout type-${escapeHtml(ctype)}" ${fold === "+" ? "open" : ""}><summary class="obs-callout-title">${_obsInlineHtml(ctitle)}</summary><div>${bodyHtml}</div></details>`);
        } else {
          out.push(`<div class="obs-callout type-${escapeHtml(ctype)}"><div class="obs-callout-title">${_obsInlineHtml(ctitle)}</div><div>${bodyHtml}</div></div>`);
        }
      } else {
        out.push(`<blockquote>${qLines.map((ql) => `<div>${_obsInlineHtml(ql)}</div>`).join("")}</blockquote>`);
      }
      continue;
    }

    // Markdown Table
    if (trimmed.startsWith("|") && i + 1 < lines.length && lines[i + 1].trim().startsWith("|")) {
      const parseRow = (rowStr) => rowStr.trim().replace(/^\|/, "").replace(/\|$/, "").split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
      const headers = parseRow(trimmed);
      i += 2; // skip header & separator
      const rows = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        rows.push(parseRow(lines[i]));
        i++;
      }
      const thead = `<thead><tr>${headers.map((hd) => `<th>${_obsInlineHtml(hd)}</th>`).join("")}</tr></thead>`;
      const tbody = `<tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${_obsInlineHtml(c)}</td>`).join("")}</tr>`).join("")}</tbody>`;
      out.push(`<table class="obs-rich-table">${thead}${tbody}</table>`);
      continue;
    }

    // Bullet list
    if (trimmed.startsWith("- ")) {
      const items = [];
      while (i < lines.length && lines[i].trim().startsWith("- ")) {
        items.push(`<li>${_obsInlineHtml(lines[i].trim().slice(2))}</li>`);
        i++;
      }
      out.push(`<ul>${items.join("")}</ul>`);
      continue;
    }

    out.push(`<p>${_obsInlineHtml(trimmed)}</p>`);
    i++;
  }
  return out.join("");
}

function initV351Features() {
  // 1. Reader Font Size (persisted)
  let savedSize = 14;
  try {
    const raw = localStorage.getItem("doculab_reader_font_size");
    if (raw) savedSize = parseInt(raw, 10) || 14;
  } catch (_) {}
  applyReaderFontSize(savedSize);

  if ($("#btnFontDec")) {
    $("#btnFontDec").addEventListener("click", () => {
      const cur = parseInt($("#fontSizeLabel")?.textContent || "14", 10) || 14;
      applyReaderFontSize(cur - 1);
    });
  }
  if ($("#btnFontInc")) {
    $("#btnFontInc").addEventListener("click", () => {
      const cur = parseInt($("#fontSizeLabel")?.textContent || "14", 10) || 14;
      applyReaderFontSize(cur + 1);
    });
  }

  // 2. Obsidian Preview Target (doc vs moc) & Mode (rendered vs source)
  if ($("#obsPreviewTargetGroup")) {
    $("#obsPreviewTargetGroup").addEventListener("click", (e) => {
      const btn = e.target.closest(".obs-seg-btn");
      if (!btn) return;
      $$("#obsPreviewTargetGroup .obs-seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      refreshObsidianPreview();
    });
  }
  if ($("#obsPreviewModeGroup")) {
    $("#obsPreviewModeGroup").addEventListener("click", (e) => {
      const btn = e.target.closest(".obs-seg-btn");
      if (!btn) return;
      $$("#obsPreviewModeGroup .obs-seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      const mode = btn.dataset.obsMode;
      if ($("#obsPreviewRendered")) $("#obsPreviewRendered").classList.toggle("hidden", mode !== "rendered");
      if ($("#obsPreviewCode")) $("#obsPreviewCode").classList.toggle("hidden", mode !== "source");
    });
  }

  // 3. BibTeX & RIS bibliography exports
  if ($("#btnObsExportBib")) {
    $("#btnObsExportBib").addEventListener("click", () => {
      if (!state.currentProjectId) return toast("请先选择一个研究项目", "error");
      window.location.href = `/api/projects/${encodeURIComponent(state.currentProjectId)}/export?format=bibtex`;
    });
  }
  if ($("#btnObsExportRis")) {
    $("#btnObsExportRis").addEventListener("click", () => {
      if (!state.currentProjectId) return toast("请先选择一个研究项目", "error");
      window.location.href = `/api/projects/${encodeURIComponent(state.currentProjectId)}/export?format=ris`;
    });
  }
}

document.addEventListener("DOMContentLoaded", () => {
  initApp();
  initV34V35Features();
initV36Features();
  initV351Features();
});



/* ==================== v3.6.0 Modular Enhancements ==================== */
let _autoSaveTimer = null;
let _lastTransUndo = null;
let _syncScrollLock = false;
const BATCH_CKPT_KEY = "doculab_v36_batch_ckpt";

function getCrossPagePrevContext() {
  const chk = $("#chkCrossPageContext");
  if (chk && !chk.checked) return "";
  if (!state.currentDoc) return "";
  if (state.viewer.isPdf) {
    const curP = state.viewer.pdfPage || 1;
    const segs = state.currentDoc.segments || [];
    let best = null;
    for (const s of segs) {
      const sp = getSegPdfPage(s);
      if (sp && sp < curP && ((s.original || "").trim() || (s.translation || "").trim())) {
        if (!best || sp > getSegPdfPage(best)) best = s;
      }
    }
    if (best) {
      const o = (best.original || "").trim().slice(-260);
      const t = (best.translation || "").trim().slice(-240);
      return `[PDF第${getSegPdfPage(best)}页末尾]\n原文：${o}${t ? "\n译文：" + t : ""}`;
    }
    return "";
  }
  const sib = getCurrentFolderSiblings(state.currentDoc);
  if (sib.docs.length > 1 && sib.index > 0) {
    for (let i = sib.index - 1; i >= Math.max(0, sib.index - 2); i--) {
      const prevDoc = sib.docs[i];
      const pSegs = (prevDoc && prevDoc.segments) || [];
      if (pSegs.length) {
        const lastS = pSegs[pSegs.length - 1];
        const o = (lastS.original || "").trim().slice(-260);
        const t = (lastS.translation || "").trim().slice(-240);
        if (o || t) return `[同文件夹上一张：${prevDoc.title}]\n原文：${o}${t ? "\n译文：" + t : ""}`;
      }
    }
  }
  return "";
}

function captureTranslationUndoSnapshot(segIdx) {
  if (!state.currentDoc) return;
  const segs = state.currentDoc.segments || [];
  const s = segs[segIdx];
  if (!s) return;
  _lastTransUndo = {
    docId: state.currentDoc.id,
    segIndex: segIdx,
    translation: s.translation || "",
    note: s.note || "",
  };
  const btn = $("#btnUndoTranslation");
  if (btn) btn.classList.remove("hidden");
}

function updateBottomDockIndicators() {
  const hasUser = Boolean(($("#docNotesInput")?.value || "").trim());
  const hasPage = Boolean(($("#activeSegNoteInput")?.value || "").trim());
  if ($("#dotUserNote")) $("#dotUserNote").classList.toggle("hidden", !hasUser);
  if ($("#dotPageNote")) $("#dotPageNote").classList.toggle("hidden", !hasPage);
}

function scheduleAutoSaveV36() {
  updateBottomDockIndicators();
  if (!state.currentDoc) return;
  if (_autoSaveTimer) clearTimeout(_autoSaveTimer);
  const badge = $("#autoSaveBadge");
  if (badge) {
    badge.textContent = "编辑中...";
    badge.classList.remove("hidden");
  }
  _autoSaveTimer = setTimeout(async () => {
    try {
      await saveCurrentDocument(true);
      if (badge) {
        badge.textContent = "已自动保存";
        badge.classList.remove("hidden");
        setTimeout(() => {
          if (badge.textContent === "已自动保存") badge.classList.add("hidden");
        }, 2200);
      }
    } catch (_) {}
  }, 2000);
}

function parseDocYearMonth(doc) {
  const candidates = [
    doc.era || "",
    (doc.bib && doc.bib.year) || "",
    doc.title || "",
    doc.summary || "",
  ].join(" ");
  const monthMap = {
    jan: 1, january: 1, feb: 2, february: 2, mar: 3, march: 3, apr: 4, april: 4,
    may: 5, jun: 6, june: 6, jul: 7, july: 7, aug: 8, august: 8,
    sep: 9, sept: 9, september: 9, oct: 10, october: 10, nov: 11, november: 11, dec: 12, december: 12,
  };
  let m = candidates.match(/\b(1[0-9]{3}|20[0-2][0-9])\s*[-/.年]\s*(1[0-2]|0?[1-9])(?:\s*月|\b)/);
  if (m) {
    const y = parseInt(m[1], 10), mo = parseInt(m[2], 10);
    return { key: y * 100 + mo, label: `${y}年${String(mo).padStart(2, "0")}月` };
  }
  m = candidates.match(/\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+(?:\d{1,2},?\s+)?(1[0-9]{3}|20[0-2][0-9])\b/i);
  if (m) {
    const mo = monthMap[m[1].toLowerCase()] || 0;
    const y = parseInt(m[2], 10);
    return { key: y * 100 + mo, label: `${y}年${String(mo).padStart(2, "0")}月` };
  }
  m = candidates.match(/\b(1[0-9]{3}|20[0-2][0-9])\b/);
  if (m) {
    const y = parseInt(m[1], 10);
    return { key: y * 100, label: `${y}年` };
  }
  return { key: 999999, label: "未标明日期" };
}

async function copyCurrentDocAsWordHtml() {
  if (!state.currentDoc) return toast("请先选择一篇文献", "error");
  const d = state.currentDoc;
  const segs = d.segments || [];
  if (!segs.length) return toast("当前文献尚无已识别内容", "info");
  const esc = (s) => String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/\n/g, "<br/>");
  const blocks = [
    `<h2 style="font-family:'PingFang SC','Microsoft YaHei',sans-serif;color:#14263d;">${esc(d.title)}</h2>`,
    d.era ? `<p style="color:#64748b;font-size:10.5pt;">年代：${esc(d.era)}</p>` : "",
    d.summary ? `<p style="background:#f1f5f9;padding:8px 12px;font-size:10.5pt;"><strong>提要：</strong>${esc(d.summary)}</p>` : "",
  ];
  segs.forEach((s, idx) => {
    const lbl = getSegLabel(s, idx);
    blocks.push(`<h4 style="margin-top:14px;color:#1a5bc4;font-family:'PingFang SC','Microsoft YaHei',sans-serif;">${esc(lbl)}</h4>`);
    if ((s.original || "").trim()) {
      blocks.push(`<p style="font-family:Cambria,Georgia,serif;font-size:11pt;line-height:1.65;">${esc(s.original)}</p>`);
    }
    if ((s.translation || "").trim()) {
      blocks.push(`<p style="font-family:'Songti SC',SimSun,serif;font-size:11pt;line-height:1.75;">${esc(s.translation)}</p>`);
    }
    if ((s.note || "").trim()) {
      blocks.push(`<p style="margin-left:18px;color:#475569;font-size:9.5pt;"><em>【校注】</em>${esc(s.note)}</p>`);
    }
    if ((s.user_note || "").trim()) {
      blocks.push(`<p style="margin-left:18px;color:#1e3a5f;font-size:10pt;"><strong>【研究笔记】</strong>${esc(s.user_note)}</p>`);
    }
  });
  const htmlStr = `<!DOCTYPE html><html><meta charset="utf-8"><body>${blocks.filter(Boolean).join("\n")}</body></html>`;
  const plainStr = segs.map((s, i) => `【${getSegLabel(s, i)}】\n${s.original || ""}\n\n${s.translation || ""}`).join("\n\n");
  try {
    if (window.ClipboardItem && navigator.clipboard && navigator.clipboard.write) {
      await navigator.clipboard.write([
        new ClipboardItem({
          "text/html": new Blob([htmlStr], { type: "text/html" }),
          "text/plain": new Blob([plainStr], { type: "text/plain" }),
        }),
      ]);
    } else {
      await navigator.clipboard.writeText(plainStr);
    }
    toast("已复制为 Word 友好富文本，直接粘贴进 Word 即可保留 Cambria 原文与中文排版", "success");
  } catch (e) {
    await navigator.clipboard.writeText(plainStr).catch(() => {});
    toast("已复制纯文本（浏览器限制富文本剪贴板时自动回退）", "info");
  }
}

function initV36Features() {
  // 1. Expandable single-line summary
  const sumEl = $("#docSummaryDisplay");
  if (sumEl) {
    sumEl.title = "点击展开或收起完整提要";
    sumEl.addEventListener("click", () => sumEl.classList.toggle("expanded"));
  }

  // 2. Unified bottom dual-tab collapsible dock
  const dockTabs = $("#bottomDockTabs");
  if (dockTabs) {
    dockTabs.addEventListener("click", (e) => {
      const btn = e.target.closest(".dock-tab");
      if (!btn) return;
      const tab = btn.dataset.dockTab;
      $$("#bottomDockTabs .dock-tab").forEach((b) => b.classList.toggle("active", b === btn));
      const isUser = tab === "user";
      if ($("#docNotesInput")) $("#docNotesInput").classList.toggle("hidden", !isUser);
      if ($("#pageNoteDock")) $("#pageNoteDock").classList.toggle("hidden", isUser);
      if ($("#userNoteBadge")) $("#userNoteBadge").classList.toggle("hidden", !isUser);
      if ($("#pageNoteBadge")) $("#pageNoteBadge").classList.toggle("hidden", isUser);
      if ($("#notesFooter") && $("#notesFooter").classList.contains("collapsed")) {
        $("#notesFooter").classList.remove("collapsed");
        localStorage.setItem("doculab_dock_collapsed", "0");
      }
    });
  }
  const toggleDockBtn = $("#btnToggleBottomDock");
  if (toggleDockBtn && $("#notesFooter")) {
    if (localStorage.getItem("doculab_dock_collapsed") === "1") {
      $("#notesFooter").classList.add("collapsed");
    }
    toggleDockBtn.addEventListener("click", () => {
      const collapsed = $("#notesFooter").classList.toggle("collapsed");
      localStorage.setItem("doculab_dock_collapsed", collapsed ? "1" : "0");
    });
  }

  // 3. Per-source prompt sync + thin-paper bleed-through quick chip
  const spInput = $("#docSourcePromptInput");
  if (spInput) {
    spInput.addEventListener("change", async () => {
      if (!state.currentDoc) return;
      state.currentDoc.source_prompt = spInput.value.trim();
      try {
        await api(`/api/documents/${encodeURIComponent(state.currentDoc.id)}`, {
          method: "PUT",
          body: JSON.stringify({ source_prompt: state.currentDoc.source_prompt }),
        });
        toast("已保存本文献专属识别提示", "success");
      } catch (_) {}
    });
  }
  if ($("#btnInsertBleedTip") && spInput) {
    $("#btnInsertBleedTip").addEventListener("click", () => {
      const tip = "仅识别表层深黑清晰文字，忽略浅灰虚化的背面或下一页透字。";
      if (!spInput.value.includes("透字")) {
        spInput.value = spInput.value.trim() ? `${spInput.value.trim()} ${tip}` : tip;
        spInput.dispatchEvent(new Event("change"));
      }
    });
  }
  if (typeof renderCurrentDocument === "function") {
    const origFn = renderCurrentDocument;
    renderCurrentDocument = function (opts = {}) {
      origFn(opts);
      if ($("#docSourcePromptInput")) {
        $("#docSourcePromptInput").value = (state.currentDoc && state.currentDoc.source_prompt) || "";
      }
      if ($("#btnUndoTranslation") && (!_lastTransUndo || !state.currentDoc || _lastTransUndo.docId !== state.currentDoc.id)) {
        $("#btnUndoTranslation").classList.add("hidden");
      }
      setTimeout(updateBottomDockIndicators, 30);
    };
  }

  // 4. Proportional gentle synced scrolling between Original & Translation textareas
  const segWrap = $("#segmentsContainer");
  if (segWrap) {
    segWrap.addEventListener("scroll", (e) => {
      const el = e.target;
      if (!el || _syncScrollLock) return;
      const isRich = el.classList && el.classList.contains("seg-rich-view");
      const isTa = el.tagName === "TEXTAREA";
      if (!isRich && !isTa) return;
      if (!segWrap.classList.contains("mode-side")) return;
      const card = el.closest(".segment-card");
      if (!card) return;
      const origCol = card.querySelector(".seg-col-orig");
      const transCol = card.querySelector(".seg-col-trans");
      if (!origCol || !transCol) return;
      const inOrig = origCol.contains(el);
      const inTrans = transCol.contains(el);
      if (!inOrig && !inTrans) return;
      const otherCol = inOrig ? transCol : origCol;
      const otherRich = otherCol.querySelector(".seg-rich-view");
      const otherTa = otherCol.querySelector("textarea");
      const other = (otherRich && !otherRich.classList.contains("hidden")) ? otherRich : otherTa;
      if (!other || other === el) return;
      const maxSelf = el.scrollHeight - el.clientHeight;
      const maxOther = other.scrollHeight - other.clientHeight;
      if (maxSelf <= 0 || maxOther <= 0) return;
      _syncScrollLock = true;
      other.scrollTop = Math.round((el.scrollTop / maxSelf) * maxOther);
      requestAnimationFrame(() => { _syncScrollLock = false; });
    }, true);

    // 5. Auto-save on edit is unified via scheduleAutoSave -> scheduleAutoSaveV36 above
  }

  // 6. Undo translation button
  if ($("#btnUndoTranslation")) {
    $("#btnUndoTranslation").addEventListener("click", async () => {
      if (!_lastTransUndo || !state.currentDoc || _lastTransUndo.docId !== state.currentDoc.id) return;
      const segs = state.currentDoc.segments || [];
      const s = segs[_lastTransUndo.segIndex];
      if (!s) return;
      s.translation = _lastTransUndo.translation;
      s.note = _lastTransUndo.note;
      state.activeSegIndex = _lastTransUndo.segIndex;
      renderSegments();
      await saveCurrentDocument(true);
      _lastTransUndo = null;
      $("#btnUndoTranslation").classList.add("hidden");
      toast("已撤回并恢复上一版译文", "success");
    });
  }

  // 7. PaddleOCR channel selector listener
  if ($("#batchPaddleChannelSelect")) {
    $("#batchPaddleChannelSelect").addEventListener("change", (e) => renderBatchPaddleModelOptions(e.target.value));
  }

  // 8. One-click safe local backup
  if ($("#btnQuickBackup")) {
    $("#btnQuickBackup").addEventListener("click", async () => {
      const includeUp = await window.DocuLabDialog.confirm("一键安全备份本地数据（.zip）：\n\n点「确定」：打包数据库 + 全部已导入扫描件（完整备份，文件较大）\n点「取消」：仅备份数据库 doculab.db（含全部项目、译文与笔记，极速轻量）");
      const url = `/api/backup/download?include_uploads=${includeUp ? "1" : "0"}`;
      window.open(url, "_blank");
      toast("正在生成并下载本地数据备份...", "success");
    });
  }

  // 9. Project Memory Pack Export & Import
  if ($("#btnExportMemoryPack")) {
    $("#btnExportMemoryPack").addEventListener("click", async () => {
      if (!state.currentProjectId) return toast("请先选择一个研究项目", "error");
      try {
        const pack = await api(`/api/projects/${encodeURIComponent(state.currentProjectId)}/memory-pack`);
        const blob = new Blob([JSON.stringify(pack, null, 2)], { type: "application/json;charset=utf-8" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `${(pack.project?.name || "DocuLab")}_课题记忆与术语包.json`;
        a.click();
        URL.revokeObjectURL(a.href);
        toast("已导出课题记忆与术语包（不含任何个人档案与笔记）", "success");
      } catch (e) { toast(e.message, "error"); }
    });
  }
  if ($("#btnImportMemoryPack") && $("#memoryPackFileInput")) {
    $("#btnImportMemoryPack").addEventListener("click", () => $("#memoryPackFileInput").click());
    $("#memoryPackFileInput").addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = "";
      if (!file || !state.currentProjectId) return;
      try {
        const pack = JSON.parse(await file.text());
        const res = await api(`/api/projects/${encodeURIComponent(state.currentProjectId)}/memory-pack`, {
          method: "POST",
          body: JSON.stringify(pack),
        });
        await loadProjects();
        renderProjectMemoryView();
        toast(`导入成功！已合并 ${res.added_glossary || 0} 条新术语并更新领域记忆`, "success");
      } catch (err) { toast(`导入失败：${err.message}`, "error"); }
    });
  }

  // 10. Year+Month chronological sort in Project Memory
  const chronoSel = $("#projChronoSortSelect");
  if (chronoSel) {
    chronoSel.addEventListener("change", () => {
      const mode = chronoSel.value;
      const listEl = $("#projTabBib .archive-list") || $("#projTabBib #archiveDocList") || $("#projTabBib");
      if (!listEl) return;
      if (mode === "default") {
        if (typeof renderProjectMemoryView === "function") renderProjectMemoryView();
        return;
      }
      const docs = [...(state.documents || [])];
      docs.sort((a, b) => {
        const ka = parseDocYearMonth(a).key;
        const kb = parseDocYearMonth(b).key;
        if (ka === 999999 && kb === 999999) return 0;
        if (ka === 999999) return 1;
        if (kb === 999999) return -1;
        return mode === "chrono_asc" ? ka - kb : kb - ka;
      });
      const groups = new Map();
      docs.forEach((d) => {
        const g = parseDocYearMonth(d).label;
        if (!groups.has(g)) groups.set(g, []);
        groups.get(g).push(d);
      });
      const htmlParts = [];
      for (const [label, items] of groups.entries()) {
        htmlParts.push(`<div class="chrono-group-head">📅 ${escapeHtml(label)}（${items.length} 篇）</div>`);
        items.forEach((d) => {
          const segs = d.segments || [];
          const segCount = typeof d.segment_count === "number" ? d.segment_count : segs.length;
          const noted = typeof d.noted_count === "number" ? d.noted_count : segs.filter((s) => (s.user_note || "").trim()).length;
          htmlParts.push(
            `<div class="bib-item-row" data-docid="${escapeHtml(d.id)}" style="display:flex;justify-content:space-between;align-items:center;padding:8px 10px;border-radius:8px;background:var(--surface-tint);margin-bottom:6px;cursor:pointer;">` +
            `<div><strong>${escapeHtml(d.title)}</strong> <span style="font-size:11.5px;color:var(--text-muted);">${escapeHtml(d.era || "")}</span></div>` +
            `<span style="font-size:11.5px;color:var(--text-muted);">已处理 ${segCount} 页${noted ? ` · ${noted} 条笔记` : ""}</span>` +
            `</div>`
          );
        });
      }
      listEl.innerHTML = htmlParts.join("") || `<div style="padding:16px;color:var(--text-muted);text-align:center;">当前项目暂无文献</div>`;
      listEl.querySelectorAll(".bib-item-row[data-docid]").forEach((row) => {
        row.addEventListener("click", () => {
          const did = row.dataset.docid;
          if (did) {
            switchView("workbench");
            selectDocument(did);
          }
        });
      });
    });
  }

  // 11. Word-friendly rich HTML copy
  if ($("#btnObsCopyWord")) {
    $("#btnObsCopyWord").addEventListener("click", copyCurrentDocAsWordHtml);
  }

  // 11b. Batch resume/discard & retry failed pages
  const showResumeIfNeeded = () => {
    const banner = $("#batchResumeBanner");
    if (!banner) return;
    try {
      const raw = localStorage.getItem(BATCH_CKPT_KEY);
      if (!raw) { banner.classList.add("hidden"); return; }
      const ck = JSON.parse(raw);
      if (ck && ck.docTitle) {
        if ($("#batchResumeText")) $("#batchResumeText").textContent = `上次处理「${ck.docTitle}」时中断（已完成 ${ck.done || 0}/${ck.total || "?"}），可继续从未处理页续跑`;
        banner.classList.remove("hidden");
      }
    } catch (_) { banner.classList.add("hidden"); }
  };
  if ($("#btnBatchDiscard")) {
    $("#btnBatchDiscard").addEventListener("click", () => {
      localStorage.removeItem(BATCH_CKPT_KEY);
      if ($("#batchResumeBanner")) $("#batchResumeBanner").classList.add("hidden");
      toast("已清除上次中断记录", "info");
    });
  }
  if ($("#btnBatchResume")) {
    $("#btnBatchResume").addEventListener("click", () => {
      if ($("#batchResumeBanner")) $("#batchResumeBanner").classList.add("hidden");
      if ($("#btnStartBatch")) $("#btnStartBatch").click();
    });
  }
  if ($("#btnRetryFailedBatch")) {
    $("#btnRetryFailedBatch").addEventListener("click", () => {
      $("#btnRetryFailedBatch").classList.add("hidden");
      if ($("#btnStartBatch")) $("#btnStartBatch").click();
    });
  }
  if ($("#btnOpenBatch")) {
    $("#btnOpenBatch").addEventListener("click", () => setTimeout(showResumeIfNeeded, 50));
  }

  // 12. Global deep-reading shortcuts (Cmd/Ctrl+S, Cmd/Ctrl+Shift+F, Esc)
  document.addEventListener("keydown", (e) => {
    const mod = e.metaKey || e.ctrlKey;
    if (mod && e.key.toLowerCase() === "s") {
      if ($("#view-workbench") && $("#view-workbench").classList.contains("active") && state.currentDoc) {
        e.preventDefault();
        saveCurrentDocument(false);
      }
    } else if (mod && e.shiftKey && e.key.toLowerCase() === "f") {
      if ($("#btnFocusMode")) {
        e.preventDefault();
        $("#btnFocusMode").click();
      }
    } else if (e.key === "Escape") {
      const openModal = document.querySelector(".modal-backdrop:not(.hidden)");
      if (openModal) {
        openModal.classList.add("hidden");
        return;
      }
      if (document.body.classList.contains("focus-mode") && $("#btnFocusMode")) {
        $("#btnFocusMode").click();
      }
    }
  });
}


/* ==================== v3.6.4 Batch Image Orientation Straightener (Concurrent + Background) ==================== */
const orientState = {
  docs: [],
  results: new Map(), // docId -> { rotate: 0|90|180|270, reason: string, checked: bool, thumbUrl: string }
  running: false,
  minimized: false,
  abortController: null,
};

function isImageDocItem(doc) {
  if (!doc || !doc.has_file) return false;
  const fn = String(doc.filename || doc.title || "").toLowerCase();
  const mime = String(doc.mime_type || "").toLowerCase();
  if (fn.endsWith(".pdf") || mime.includes("pdf") || fn.endsWith(".txt") || fn.endsWith(".md") || mime.startsWith("text/")) return false;
  return mime.startsWith("image/") || /\.(png|jpe?g|webp|gif|bmp)$/i.test(fn);
}

function getOrientScopeImageDocs() {
  const scope = ($("#batchScopeSelect") && $("#batchScopeSelect").value) || "current_folder";
  const docs = Array.isArray(state.documents) ? state.documents : [];
  let scoped = [];
  if (scope === "current_doc") {
    scoped = state.currentDoc ? [state.currentDoc] : [];
  } else if (scope === "current_folder") {
    const curFolder = getDocFolderName(state.currentDoc);
    scoped = curFolder ? docs.filter((d) => getDocFolderName(d) === curFolder) : (state.currentDoc ? [state.currentDoc] : []);
  } else if (scope === "unprocessed") {
    scoped = docs.filter((d) => !isDocProcessed(d));
  } else {
    scoped = docs;
  }
  return scoped.filter(isImageDocItem);
}

function populateOrientVisionModels() {
  const pSel = $("#orientProviderSelect");
  const mSel = $("#orientModelSelect");
  if (!pSel || !mSel) return;
  const visionProvs = (state.providers || []).filter((p) => !isOcrOnlyProvider(p) && p.id !== "xmu");
  const readyProvs = visionProvs.filter((p) => isProviderReady(p));
  const list = readyProvs.length ? readyProvs : visionProvs;
  if (!list.length) {
    pSel.innerHTML = `<option value="">未配置视觉模型</option>`;
    mSel.innerHTML = `<option value="">—</option>`;
    return;
  }
  const preferredPid = (list.find((p) => p.id === state.settings.ocr_provider_id)
    || list.find((p) => p.id === state.settings.translate_provider_id)
    || list[0]).id;
  pSel.innerHTML = list.map((p) => `<option value="${escapeHtml(p.id)}" ${p.id === preferredPid ? "selected" : ""}>${escapeHtml(p.name)}</option>`).join("");
  const fillModels = (pid) => {
    const prov = list.find((p) => p.id === pid) || list[0];
    const models = (prov && prov.models && prov.models.length) ? prov.models : [];
    const prefMid = (pid === state.settings.ocr_provider_id ? state.settings.ocr_model_id : "")
      || (models.find((m) => m.verified) || models[0] || {}).id || "";
    mSel.innerHTML = models.length
      ? models.map((m) => `<option value="${escapeHtml(m.id)}" ${m.id === prefMid ? "selected" : ""}>${escapeHtml(m.id)}</option>`).join("")
      : `<option value="">默认模型</option>`;
  };
  fillModels(preferredPid);
  pSel.onchange = () => fillModels(pSel.value);
}

function orientAngleLabel(deg) {
  if (deg === 90) return "顺时针 90°";
  if (deg === 180) return "旋转 180°";
  if (deg === 270) return "逆时针 90°";
  return "已正向 (0°)";
}

function setOrientProgress(pct, statusText, miniText) {
  if (typeof pct === "number" && !isNaN(pct)) {
    const clamped = Math.max(0, Math.min(100, Math.round(pct)));
    if ($("#orientBarFill")) $("#orientBarFill").style.width = `${clamped}%`;
    if ($("#orientMiniPct")) $("#orientMiniPct").textContent = `${clamped}%`;
  }
  if (statusText !== undefined && statusText !== null) {
    if ($("#orientStatusText")) $("#orientStatusText").textContent = statusText;
    if ($("#orientMiniText")) $("#orientMiniText").textContent = miniText || statusText;
  }
}

function minimizeOrientToBackground(silent = false) {
  $("#orientModal").classList.add("hidden");
  if ($("#batchModal")) $("#batchModal").classList.add("hidden");
  if (orientState.running) {
    orientState.minimized = true;
    if ($("#orientMiniPill")) $("#orientMiniPill").classList.remove("hidden");
    if (!silent) toast("图片方向检测已转入后台运行，你可以先去读其他文献，完成后会弹窗提醒去一键转正", "info");
  }
}

function restoreOrientModalFromBackground() {
  orientState.minimized = false;
  if ($("#orientMiniPill")) $("#orientMiniPill").classList.add("hidden");
  $("#orientModal").classList.remove("hidden");
  renderOrientGrid();
}

function updateOrientApplyBtn() {
  const btn = $("#btnApplyOrient");
  const sumEl = $("#orientSummaryText");
  let needCnt = 0;
  let checkedCnt = 0;
  for (const r of orientState.results.values()) {
    if (r.rotate !== 0) needCnt++;
    if (r.checked && r.rotate !== 0) checkedCnt++;
  }
  if (sumEl) {
    sumEl.textContent = orientState.results.size
      ? `已检 ${orientState.results.size}/${orientState.docs.length} 张 · 需旋转 ${needCnt} 张 · 已勾选 ${checkedCnt} 张`
      : "";
  }
  if (btn) {
    btn.disabled = orientState.running || checkedCnt === 0;
    btn.textContent = checkedCnt > 0 ? `一键转正选中图片（${checkedCnt} 张）` : "一键转正选中图片";
  }
}

function renderOrientGrid() {
  const grid = $("#orientGrid");
  if (!grid) return;
  const showAll = Boolean($("#orientShowAllToggle") && $("#orientShowAllToggle").checked);
  const items = [];
  for (const doc of orientState.docs) {
    const r = orientState.results.get(doc.id);
    if (!r) continue;
    if (showAll || r.rotate !== 0) items.push({ doc, r });
  }
  updateOrientApplyBtn();
  if (!orientState.results.size) {
    grid.innerHTML = `<div class="orient-empty">点击下方「开始 AI 方向检测」后，系统会并行扫描并列出需要旋转的图片缩略图供你核对。</div>`;
    return;
  }
  if (!items.length) {
    grid.innerHTML = `<div class="orient-empty">🎉 检测范围内的图片全部已是正向，无需旋转！（勾选上方「也显示无需旋转的正常图片」可手动微调）</div>`;
    return;
  }
  grid.innerHTML = items.map(({ doc, r }) => `
    <div class="orient-card ${r.rotate !== 0 ? "needs-rot" : ""}" data-doc-id="${escapeHtml(doc.id)}">
      <div class="orient-card-top">
        <label style="display:inline-flex;align-items:center;gap:4px;cursor:pointer;">
          <input type="checkbox" class="orient-check" data-doc-id="${escapeHtml(doc.id)}" ${r.checked && r.rotate !== 0 ? "checked" : ""} ${r.rotate === 0 ? "disabled" : ""} />
          <span class="orient-angle-pill">${orientAngleLabel(r.rotate)}</span>
        </label>
      </div>
      <div class="orient-thumb-box">
        <img class="orient-thumb" src="${escapeHtml(r.thumbUrl)}" style="transform:rotate(${r.rotate}deg);" alt="${escapeHtml(doc.title)}" />
      </div>
      <div class="orient-name" title="${escapeHtml(doc.filename || doc.title)}">${escapeHtml(doc.title || doc.filename)}</div>
      <div class="orient-card-actions">
        <span style="font-size:10.5px;color:var(--text-sub);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(r.reason || (r.rotate ? "建议转正" : "正向"))}</span>
        <button type="button" class="orient-cycle-btn" data-doc-id="${escapeHtml(doc.id)}" title="手动切换旋转角度">↻ 换角度</button>
      </div>
    </div>
  `).join("");

  grid.querySelectorAll(".orient-check").forEach((cb) => {
    cb.addEventListener("change", () => {
      const r = orientState.results.get(cb.dataset.docId);
      if (r) {
        r.checked = cb.checked;
        updateOrientApplyBtn();
      }
    });
  });
  grid.querySelectorAll(".orient-cycle-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const r = orientState.results.get(btn.dataset.docId);
      if (!r) return;
      const order = [0, 90, 180, 270];
      r.rotate = order[(order.indexOf(r.rotate) + 1) % order.length];
      r.checked = r.rotate !== 0;
      r.reason = r.rotate ? "手动指定" : "跳过旋转";
      renderOrientGrid();
    });
  });
}

function openOrientModal() {
  if (orientState.running) {
    restoreOrientModalFromBackground();
    return;
  }
  const docs = getOrientScopeImageDocs();
  if (!docs.length) {
    return toast("当前批处理范围内没有可检测的图片文件（仅支持图片；PDF 请直接运行批处理）", "info");
  }
  orientState.docs = docs;
  orientState.results = new Map();
  orientState.running = false;
  orientState.minimized = false;
  orientState.abortController = null;
  populateOrientVisionModels();
  if ($("#orientScopeInfo")) $("#orientScopeInfo").textContent = `当前范围共 ${docs.length} 张图片（3 路并发加速）`;
  setOrientProgress(0, "就绪，点击「开始 AI 方向检测」扫描当前范围的图片（可随时切到后台）。");
  if ($("#orientShowAllToggle")) $("#orientShowAllToggle").checked = false;
  if ($("#btnStartOrientDetect")) $("#btnStartOrientDetect").disabled = false;
  if ($("#btnStopOrientDetect")) $("#btnStopOrientDetect").classList.add("hidden");
  if ($("#btnMinimizeOrient")) $("#btnMinimizeOrient").classList.add("hidden");
  if ($("#orientMiniPill")) $("#orientMiniPill").classList.add("hidden");
  renderOrientGrid();
  $("#orientModal").classList.remove("hidden");
}

function closeOrientModal() {
  if (orientState.running) {
    minimizeOrientToBackground(false);
    return;
  }
  orientState.minimized = false;
  if ($("#orientMiniPill")) $("#orientMiniPill").classList.add("hidden");
  $("#orientModal").classList.add("hidden");
}

async function renderImageUrlToThumb(url, maxDim = 384) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      let w = img.naturalWidth || 1, h = img.naturalHeight || 1;
      if (Math.max(w, h) > maxDim) {
        const ratio = maxDim / Math.max(w, h);
        w = Math.max(1, Math.round(w * ratio));
        h = Math.max(1, Math.round(h * ratio));
      }
      const c = document.createElement("canvas");
      c.width = w; c.height = h;
      c.getContext("2d").drawImage(img, 0, 0, w, h);
      const dataUrl = c.toDataURL("image/jpeg", 0.72);
      resolve({ b64: dataUrl.split(",")[1], mime: "image/jpeg", dataUrl });
    };
    img.onerror = () => reject(new Error("图片读取失败"));
    img.src = url;
  });
}

async function runOrientDetection() {
  if (orientState.running || !orientState.docs.length) return;
  const pid = ($("#orientProviderSelect") && $("#orientProviderSelect").value) || "";
  const mid = ($("#orientModelSelect") && $("#orientModelSelect").value) || "";
  orientState.running = true;
  orientState.minimized = false;
  orientState.results = new Map();
  const ctrl = new AbortController();
  orientState.abortController = ctrl;
  if ($("#btnStartOrientDetect")) $("#btnStartOrientDetect").disabled = true;
  if ($("#btnStopOrientDetect")) $("#btnStopOrientDetect").classList.remove("hidden");
  if ($("#btnMinimizeOrient")) $("#btnMinimizeOrient").classList.remove("hidden");
  renderOrientGrid();

  const total = orientState.docs.length;
  let nextIdx = 0;
  let completed = 0;
  let errCount = 0;
  let fatalErr = "";
  const CONCURRENCY = Math.min(3, total);

  setOrientProgress(2, `正在 3 路并行检测方向 (0/${total})...`, `↻ 方向检测 (0/${total})`);

  const worker = async () => {
    while (!ctrl.signal.aborted) {
      const myIdx = nextIdx++;
      if (myIdx >= total) break;
      const doc = orientState.docs[myIdx];
      try {
        const thumb = await renderImageUrlToThumb(`/api/documents/${encodeURIComponent(doc.id)}/file?t=${Date.now()}`, 384);
        if (ctrl.signal.aborted) break;
        const res = await api("/api/ai/detect-orientation", {
          method: "POST",
          signal: ctrl.signal,
          body: JSON.stringify({
            image_b64: thumb.b64,
            image_mime: thumb.mime,
            provider_id: pid || undefined,
            model_id: mid || undefined,
          }),
        });
        const rot = [0, 90, 180, 270].includes(Number(res.rotate)) ? Number(res.rotate) : 0;
        orientState.results.set(doc.id, {
          rotate: rot,
          reason: res.reason || "",
          checked: rot !== 0,
          thumbUrl: thumb.dataUrl,
        });
      } catch (e) {
        if (ctrl.signal.aborted || (e && e.name === "AbortError")) break;
        errCount++;
        if (errCount >= 3 && orientState.results.size === 0) {
          fatalErr = e.message || String(e);
          try { ctrl.abort(); } catch (_) {}
          break;
        }
      }
      completed++;
      const pct = Math.round((completed / total) * 100);
      setOrientProgress(
        pct,
        `正在并行检测方向 (${completed}/${total})：${doc.title || doc.filename}`,
        `↻ 方向检测 (${completed}/${total})`
      );
      if (!orientState.minimized) renderOrientGrid();
      else updateOrientApplyBtn();
    }
  };

  try {
    await Promise.all(Array.from({ length: CONCURRENCY }, () => worker()));
    const wasMinimized = orientState.minimized || $("#orientModal").classList.contains("hidden");
    let needCnt = 0;
    for (const r of orientState.results.values()) {
      if (r.rotate !== 0) needCnt++;
    }
    if (fatalErr) {
      setOrientProgress(null, `❌ 检测失败：${fatalErr}`);
      toast(`方向检测失败：${fatalErr}`, "error");
    } else if (ctrl.signal.aborted) {
      setOrientProgress(null, `已停止检测（已扫描 ${orientState.results.size}/${total} 张），下方已检出图片仍可勾选转正。`);
    } else {
      setOrientProgress(100, `检测完成！共扫描 ${orientState.results.size}/${total} 张图片，发现 ${needCnt} 张需旋转。`);
      if (wasMinimized) {
        showBatchDonePopup({
          ok: true,
          title: needCnt > 0 ? "↻ 图片方向检测完成" : "✅ 图片方向全部正常",
          message: needCnt > 0
            ? `共检测 ${orientState.results.size} 张图片，发现 ${needCnt} 张需要旋转（90°/180°/270°），点击下方按钮立即预览并一键转正。`
            : `共检测 ${orientState.results.size} 张图片，全部已是正向，无需旋转！`,
          openLabel: needCnt > 0 ? "去一键转正" : "查看结果",
          onOpen: () => restoreOrientModalFromBackground(),
        });
        toast(
          needCnt > 0
            ? `方向检测完成：发现 ${needCnt} 张需旋转，点击右下角弹窗去一键转正`
            : `方向检测完成：全部 ${orientState.results.size} 张均为正向！`,
          "success"
        );
      }
    }
    renderOrientGrid();
  } finally {
    orientState.running = false;
    orientState.minimized = false;
    orientState.abortController = null;
    if ($("#orientMiniPill")) $("#orientMiniPill").classList.add("hidden");
    if ($("#btnStartOrientDetect")) $("#btnStartOrientDetect").disabled = false;
    if ($("#btnStopOrientDetect")) $("#btnStopOrientDetect").classList.add("hidden");
    if ($("#btnMinimizeOrient")) $("#btnMinimizeOrient").classList.add("hidden");
    updateOrientApplyBtn();
  }
}

async function rotateFullImageAndReplace(doc, angleDeg) {
  const url = `/api/documents/${encodeURIComponent(doc.id)}/file?t=${Date.now()}`;
  const img = await new Promise((resolve, reject) => {
    const im = new Image();
    im.crossOrigin = "anonymous";
    im.onload = () => resolve(im);
    im.onerror = () => reject(new Error(`加载原图失败：${doc.title}`));
    im.src = url;
  });
  const w = img.naturalWidth;
  const h = img.naturalHeight;
  const swap = angleDeg === 90 || angleDeg === 270;
  const c = document.createElement("canvas");
  c.width = swap ? h : w;
  c.height = swap ? w : h;
  const ctx = c.getContext("2d");
  ctx.translate(c.width / 2, c.height / 2);
  ctx.rotate((angleDeg * Math.PI) / 180);
  ctx.drawImage(img, -w / 2, -h / 2);

  const isPng = String(doc.mime_type || "").toLowerCase().includes("png") || String(doc.filename || "").toLowerCase().endsWith(".png");
  const outMime = isPng ? "image/png" : "image/jpeg";
  const blob = await new Promise((resolve) => c.toBlob(resolve, outMime, isPng ? undefined : 0.94));
  if (!blob) throw new Error("旋转导出图片失败");

  const res = await fetch(`/api/documents/${encodeURIComponent(doc.id)}/replace-file`, {
    method: "POST",
    headers: { "Content-Type": outMime },
    body: blob,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `保存旋转图片失败 (${res.status})`);
  return data;
}

async function applySelectedOrientRotations() {
  const targets = [];
  for (const doc of orientState.docs) {
    const r = orientState.results.get(doc.id);
    if (r && r.checked && r.rotate !== 0) targets.push({ doc, angle: r.rotate });
  }
  if (!targets.length) return;
  orientState.running = true;
  if ($("#btnMinimizeOrient")) $("#btnMinimizeOrient").classList.remove("hidden");
  updateOrientApplyBtn();
  let ok = 0;
  let curTouched = false;
  try {
    for (let i = 0; i < targets.length; i++) {
      const { doc, angle } = targets[i];
      const pct = Math.round(((i + 1) / targets.length) * 100);
      setOrientProgress(
        pct,
        `正在按原图分辨率转正保存 (${i + 1}/${targets.length})：${doc.title}`,
        `↻ 转正保存 (${i + 1}/${targets.length})`
      );
      await rotateFullImageAndReplace(doc, angle);
      ok++;
      if (state.currentDoc && String(state.currentDoc.id) === String(doc.id)) curTouched = true;
      const r = orientState.results.get(doc.id);
      if (r) { r.rotate = 0; r.checked = false; r.reason = "已转正保存"; }
    }
    toast(`已成功转正并保存 ${ok} 张原图！现在可以直接启动 MinerU 批量处理。`, "success");
    if (curTouched && state.currentDoc) {
      const imgEl = $("#docImage");
      if (imgEl && !imgEl.classList.contains("hidden")) {
        imgEl.src = `/api/documents/${encodeURIComponent(state.currentDoc.id)}/file?t=${Date.now()}`;
      }
    }
    orientState.running = false;
    orientState.minimized = false;
    if ($("#orientMiniPill")) $("#orientMiniPill").classList.add("hidden");
    $("#orientModal").classList.add("hidden");
  } catch (e) {
    toast(`转正保存中断：${e.message}`, "error");
  } finally {
    orientState.running = false;
    orientState.minimized = false;
    if ($("#orientMiniPill")) $("#orientMiniPill").classList.add("hidden");
    if ($("#btnMinimizeOrient")) $("#btnMinimizeOrient").classList.add("hidden");
    updateOrientApplyBtn();
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const openBtn = $("#btnOpenOrientModal");
  if (openBtn) openBtn.addEventListener("click", openOrientModal);
  if ($("#btnCloseOrient")) $("#btnCloseOrient").addEventListener("click", closeOrientModal);
  if ($("#btnCancelOrient")) $("#btnCancelOrient").addEventListener("click", closeOrientModal);
  if ($("#btnMinimizeOrient")) $("#btnMinimizeOrient").addEventListener("click", () => minimizeOrientToBackground(false));
  if ($("#orientMiniPill")) $("#orientMiniPill").addEventListener("click", restoreOrientModalFromBackground);
  if ($("#btnStartOrientDetect")) $("#btnStartOrientDetect").addEventListener("click", runOrientDetection);
  if ($("#btnStopOrientDetect")) $("#btnStopOrientDetect").addEventListener("click", () => {
    if (orientState.abortController) { try { orientState.abortController.abort(); } catch (_) {} }
  });
  if ($("#orientShowAllToggle")) $("#orientShowAllToggle").addEventListener("change", renderOrientGrid);
  if ($("#btnApplyOrient")) $("#btnApplyOrient").addEventListener("click", applySelectedOrientRotations);
});


/* ==================== v3.6.6 Background Silent Next-Page Pre-OCR & Translate ==================== */
const PREFETCH_STORAGE_KEY = "doculab_prefetch_next_page";
let _prefetchTimer = null;
let _prefetchBusy = false;
let _prefetchPendingRetry = false;
const _prefetchDoneKeys = new Set();

function isSilentPrefetchEnabled() {
  if (state.settings.ocr_provider_id === "minicpm") return false;
  const chk = $("#chkPrefetchNextPage");
  if (chk) return Boolean(chk.checked);
  try { return localStorage.getItem(PREFETCH_STORAGE_KEY) === "1"; } catch (_) { return false; }
}

function scheduleSilentNextPagePrefetch(delayMs = 2500) {
  if (_prefetchTimer) {
    clearTimeout(_prefetchTimer);
    _prefetchTimer = null;
  }
  if (!isSilentPrefetchEnabled()) return;
  _prefetchTimer = setTimeout(() => {
    _prefetchTimer = null;
    runSilentNextPagePrefetch();
  }, delayMs);
}

function getNextSiblingImageDoc(curDoc) {
  if (!curDoc) return null;
  const folder = getDocFolderName(curDoc);
  const rawPool = folder
    ? state.documents.filter((d) => getDocFolderName(d) === folder)
    : state.documents.filter((d) => !getDocFolderName(d));
  const pool = sortDocsByNaturalName(rawPool);
  const idx = pool.findIndex((d) => String(d.id) === String(curDoc.id));
  if (idx < 0 || idx + 1 >= pool.length) return null;
  for (let i = idx + 1; i < pool.length; i++) {
    const cand = pool[i];
    if (!cand || !cand.has_file) continue;
    const isCandPdf = (cand.mime_type || "").includes("pdf") || (cand.filename || "").toLowerCase().endsWith(".pdf");
    const isCandImg = !isCandPdf && (
      (cand.mime_type || "").startsWith("image/") ||
      /\.(png|jpe?g|webp|gif|bmp|tiff?)$/i.test(cand.filename || "")
    );
    if (isCandImg) return cand;
    // Stop at first non-image only if it's a direct neighbor PDF (avoid jumping past books)
    break;
  }
  return null;
}

function buildPrefetchPrevContext(sourceDoc, isPdf, curPdfPage) {
  const chk = $("#chkCrossPageContext");
  if (chk && !chk.checked) return "";
  if (!sourceDoc) return "";
  const segs = sourceDoc.segments || [];
  if (isPdf) {
    const match = segs.find((s) => getSegPdfPage(s) === curPdfPage && ((s.original || "").trim() || (s.translation || "").trim()));
    if (!match) return "";
    const o = (match.original || "").trim().slice(-260);
    const t = (match.translation || "").trim().slice(-240);
    return `[PDF第${curPdfPage}页末尾]\n原文：${o}${t ? "\n译文：" + t : ""}`;
  }
  const last = segs.length ? segs[segs.length - 1] : null;
  if (!last || (!(last.original || "").trim() && !(last.translation || "").trim())) return "";
  const o = (last.original || "").trim().slice(-260);
  const t = (last.translation || "").trim().slice(-240);
  return `[前图「${sourceDoc.title || sourceDoc.filename || ""}」末尾]\n原文：${o}${t ? "\n译文：" + t : ""}`;
}

async function runSilentNextPagePrefetch() {
  if (!isSilentPrefetchEnabled()) return;
  if (_prefetchBusy) {
    _prefetchPendingRetry = true;
    return;
  }
  if (!state.currentDoc) return;
  if ((typeof batchCtrl !== "undefined" && batchCtrl && batchCtrl.running) ||
      (typeof orientState !== "undefined" && orientState && orientState.running) ||
      (typeof _aiTaskStack !== "undefined" && _aiTaskStack.length > 0)) {
    // Busy with manual/batch/orientation task -> retry automatically after cooldown
    scheduleSilentNextPagePrefetch(4000);
    return;
  }

  const curDoc = state.currentDoc;
  const docType = ($("#docTypeSelect") && $("#docTypeSelect").value) || curDoc.doc_type || "handwritten";
  const sourceLang = ($("#sourceLangSelect") && $("#sourceLangSelect").value) || curDoc.source_lang || "自动识别";
  const targetLang = ($("#targetLangSelect") && $("#targetLangSelect").value) || curDoc.target_lang || "简体中文";
  const style = ($("#transStyleSelect") && $("#transStyleSelect").value) || "academic";
  const sourcePrompt = ($("#docSourcePromptInput")?.value || curDoc.source_prompt || "").trim();

  // Case A: Multi-page PDF -> pre-OCR & translate next page (or translate if already has original only)
  if (state.viewer.isPdf && state.viewer.pdfDoc && (state.viewer.pdfTotal || 1) > 1) {
    const curPage = state.viewer.pdfPage || 1;
    const nextPage = curPage + 1;
    if (nextPage > state.viewer.pdfTotal) return;

    const segs = curDoc.segments || [];
    const existIdx = segs.findIndex((s) => getSegPdfPage(s) === nextPage);
    const existSeg = existIdx >= 0 ? segs[existIdx] : null;
    const hasOrig = Boolean(existSeg && (existSeg.original || "").trim());
    const hasTrans = Boolean(existSeg && (existSeg.translation || "").trim());
    if (hasOrig && hasTrans) return;

    const key = `pdf:${curDoc.id}:${nextPage}:${hasOrig ? "tr" : "ocr_tr"}`;
    if (_prefetchDoneKeys.has(key)) return;

    const targetDocId = curDoc.id;
    const targetDocTitle = curDoc.title || curDoc.filename || "当前文献";
    const pdfDocRef = state.viewer.pdfDoc;
    const totalPages = state.viewer.pdfTotal;
    const srcRef = `${curDoc.filename || curDoc.title} · 第 ${nextPage}/${totalPages} 页`;
    const prevContext = buildPrefetchPrevContext(curDoc, true, curPage);

    _prefetchBusy = true;
    const actionText = hasOrig ? "预翻译中" : "预识别并翻译中";
    const taskId = beginAiTask(`${actionText}：${targetDocTitle} (第${nextPage}页)`, targetDocId, true);
    try {
      let data = null;
      if (hasOrig) {
        // Already has original text (e.g. native text / MinerU / PaddleOCR), pre-translate only
        data = await api("/api/ai/translate", {
          method: "POST",
          body: JSON.stringify({
            document_id: targetDocId,
            segments: segs,
            segment_index: existIdx,
            source_lang: sourceLang,
            target_lang: targetLang,
            style,
            deep_polish: false,
            prev_context: prevContext,
          }),
        });
      } else {
        const imgData = await renderPdfUrlPageToB64(pdfDocRef, nextPage, docType);
        if (!imgData || !imgData.b64) return;
        data = await api("/api/ai/ocr", {
          method: "POST",
          body: JSON.stringify({
            document_id: targetDocId,
            image_b64: imgData.b64,
            image_mime: imgData.mime,
            doc_type: docType,
            source_lang: sourceLang,
            target_lang: targetLang,
            style,
            include_translation: true,
            append: true,
            pdf_page: nextPage,
            source_ref: srcRef,
            prev_context: prevContext,
            source_prompt: sourcePrompt,
          }),
        });
      }
      _prefetchDoneKeys.add(key);
      if (data && data.document) {
        syncCompletedDocInList(data.document);
        if (String(state.currentDocId) === String(targetDocId) && state.currentDoc) {
          const newSeg = (data.document.segments || []).find((s) => getSegPdfPage(s) === nextPage);
          if (newSeg) {
            state.currentDoc.segments = state.currentDoc.segments || [];
            const curIdx = state.currentDoc.segments.findIndex((s) => getSegPdfPage(s) === nextPage);
            if (curIdx >= 0) {
              // Merge safely without clobbering if user is actively editing nextPage
              const viewingNext = state.viewer.isPdf && state.viewer.pdfPage === nextPage;
              if (!viewingNext || !(state.currentDoc.segments[curIdx].translation || "").trim()) {
                state.currentDoc.segments[curIdx] = newSeg;
              }
            } else {
              state.currentDoc.segments.push(newSeg);
            }
            if (state.viewer.isPdf && state.viewer.pdfPage === nextPage) {
              syncRightPaneToPdfPage(nextPage);
            }
          }
        }
        toast(`后台已备好下一页（第 ${nextPage} 页原文与译文）`, "info");
      }
    } catch (err) {
      const msg = (err && err.message ? String(err.message) : String(err || "")).slice(0, 80);
      console.warn("[DocuLab] 后台静默预识别跳过：", msg);
      if (msg) toast(`后台预识别暂时跳过：${msg}`, "warning");
    } finally {
      endAiTask(taskId);
      _prefetchBusy = false;
      if (_prefetchPendingRetry) {
        _prefetchPendingRetry = false;
        scheduleSilentNextPagePrefetch(900);
      }
    }
    return;
  }

  // Case B: Image sequence (same folder OR standalone root-level images)
  if (!state.viewer.isPdf) {
    const nextDoc = getNextSiblingImageDoc(curDoc);
    if (!nextDoc) return;

    const listSegs = Array.isArray(nextDoc.segments) ? nextDoc.segments : [];
    const listHasOrig = listSegs.some((s) => Boolean((s.original || "").trim()));
    const listHasTrans = listSegs.some((s) => Boolean((s.translation || "").trim()));
    if (listHasOrig && listHasTrans) return;

    const key = `doc:${nextDoc.id}:ocr_tr`;
    if (_prefetchDoneKeys.has(key)) return;

    _prefetchBusy = true;
    const nextTitle = nextDoc.title || nextDoc.filename || "下一张图片";
    const taskId = beginAiTask(`预识别并翻译中：${nextTitle}`, nextDoc.id, true);
    try {
      const detail = await api(`/api/documents/${encodeURIComponent(nextDoc.id)}`);
      const fullNext = detail && detail.document;
      const fullSegs = (fullNext && fullNext.segments) || [];
      const hasOrig = fullSegs.some((s) => Boolean((s.original || "").trim()));
      const hasTrans = fullSegs.some((s) => Boolean((s.translation || "").trim()));
      if (hasOrig && hasTrans) {
        _prefetchDoneKeys.add(key);
        return;
      }

      // v3.6.7: 对图片档案始终直接调用视觉大模型执行完整「识别并对照翻译」（等同点击一键识别并对照翻译），
      // 避免基于先前粗糙 OCR 文本直接翻译导致误差传递。
      const nextDocType = (fullNext && fullNext.doc_type) || docType;
      const prevContext = buildPrefetchPrevContext(curDoc, false, null);
      const imgData = await renderImageUrlToOptimizedB64(
        `/api/documents/${encodeURIComponent(nextDoc.id)}/file?t=${nextDoc.updated_at || Date.now()}`,
        nextDocType
      );
      if (!imgData || !imgData.b64) return;
      const data = await api("/api/ai/ocr", {
        method: "POST",
        body: JSON.stringify({
          document_id: nextDoc.id,
          image_b64: imgData.b64,
          image_mime: imgData.mime,
          doc_type: nextDocType,
          source_lang: sourceLang,
          target_lang: targetLang,
          style,
          include_translation: true,
          append: false,
          pdf_page: null,
          source_ref: nextDoc.filename || nextDoc.title,
          prev_context: prevContext,
          source_prompt: ((fullNext && fullNext.source_prompt) || sourcePrompt || "").trim(),
        }),
      });
      _prefetchDoneKeys.add(key);
      if (data && data.document) {
        syncCompletedDocInList(data.document);
        if (String(state.currentDocId) === String(nextDoc.id) && state.currentDoc) {
          const curHasTrans = (state.currentDoc.segments || []).some((s) => Boolean((s.translation || "").trim()));
          if (!curHasTrans) {
            state.currentDoc = data.document;
            state.activeSegIndex = Math.max(0, (data.document.segments || []).length - 1);
            renderCurrentDocument({ preserveViewer: true });
          }
        }
        toast(`后台已备好下一张：${nextTitle}`, "info");
      }
    } catch (err) {
      const msg = (err && err.message ? String(err.message) : String(err || "")).slice(0, 80);
      console.warn("[DocuLab] 后台静默预识别跳过：", msg);
      if (msg) toast(`后台预识别暂时跳过：${msg}`, "warning");
    } finally {
      endAiTask(taskId);
      _prefetchBusy = false;
      if (_prefetchPendingRetry) {
        _prefetchPendingRetry = false;
        scheduleSilentNextPagePrefetch(900);
      }
    }
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const chk = $("#chkPrefetchNextPage");
  if (!chk) return;
  try {
    chk.checked = localStorage.getItem(PREFETCH_STORAGE_KEY) === "1";
  } catch (_) {
    chk.checked = false;
  }
  chk.addEventListener("change", () => {
    try {
      localStorage.setItem(PREFETCH_STORAGE_KEY, chk.checked ? "1" : "0");
    } catch (_) {}
    if (chk.checked) {
      toast("已开启翻页后台静默预识别并翻译（停顿约 2.5 秒后自动处理下一页）", "info");
      scheduleSilentNextPagePrefetch(800);
    } else {
      if (_prefetchTimer) { clearTimeout(_prefetchTimer); _prefetchTimer = null; }
      toast("已关闭翻页后台静默预识别", "info");
    }
  });
});


/* ==================== v3.6.8 Windows Glass/Solid Mode Toggle ==================== */
const GLASS_MODE_KEY = "doculab_glass_mode";
function applyGlassMode(mode) {
  const isSolid = mode === "solid";
  document.body.dataset.glass = isSolid ? "solid" : "glass";
  const lbl = $("#glassModeLabel");
  if (lbl) lbl.textContent = isSolid ? "静谧实底" : "标准玻璃";
}
document.addEventListener("DOMContentLoaded", () => {
  let saved = "glass";
  try { saved = localStorage.getItem(GLASS_MODE_KEY) || "glass"; } catch (_) {}
  applyGlassMode(saved);
  const btn = $("#btnGlassToggle");
  if (btn) {
    btn.addEventListener("click", () => {
      const next = document.body.dataset.glass === "solid" ? "glass" : "solid";
      try { localStorage.setItem(GLASS_MODE_KEY, next); } catch (_) {}
      applyGlassMode(next);
      toast(next === "solid" ? "已切换为「静谧实底」护眼材质" : "已切换为「标准玻璃」Windows 质感", "info");
    });
  }
});


/* ==================== v3.7.0 Storage Management & One-Click ZIP Self-Updater ==================== */
function formatStorageBytes(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

async function loadStorageInfo() {
  try {
    const info = await api("/api/system/storage");
    state.storageInfo = info;
    const isFrozen = Boolean(info.is_frozen);
    if ($("#btnImportUpdateZip")) $("#btnImportUpdateZip").classList.toggle("hidden", isFrozen);
    if ($("#btnDownloadInstaller")) $("#btnDownloadInstaller").classList.toggle("hidden", !isFrozen);
    if ($("#btnAboutImportUpdateZip")) $("#btnAboutImportUpdateZip").classList.toggle("hidden", isFrozen);
    if ($("#btnAboutDownloadInstaller")) $("#btnAboutDownloadInstaller").classList.toggle("hidden", !isFrozen);
    // 旧版数据保留在「平台设置 → 常规与升级」中按需导入。
    if ($("#storageDataDirText")) {
      $("#storageDataDirText").textContent = info.data_dir || "—";
      $("#storageDataDirText").title = info.data_dir || "";
    }
    if ($("#storageSizeHint")) {
      const totalBytes = (info.db_size_bytes || 0) + (info.uploads_size_bytes || 0);
      $("#storageSizeHint").textContent = `文献附件 ${info.uploads_count || 0} 个 · 共 ${formatStorageBytes(totalBytes)}`;
    }
    if ($("#changeDirCurrentText")) {
      $("#changeDirCurrentText").textContent = info.data_dir || "—";
    }
    const bar = $("#legacyCleanupBar");
    const txt = $("#legacyCleanupText");
    const cleanBtn = $("#btnCleanupLegacyData");
    const hasCleanable = Boolean(info.legacy_data_exists || info.obsolete_db_exists);
    if (bar && txt) {
      if (hasCleanable) {
        const sizeStr = formatStorageBytes(info.cleanable_total_bytes || 0);
        const parts = [];
        if (info.legacy_data_exists) parts.push("旧版程序内 data/ 备份目录");
        if (info.obsolete_db_exists) parts.push("旧版遗留数据库文件");
        if (info.legacy_has_more_data) {
          const miss = Array.isArray(info.legacy_missing_projects) && info.legacy_missing_projects.length
            ? `（含当前库未收录项目：${info.legacy_missing_projects.slice(0, 4).join("、")}）`
            : "";
          txt.textContent = `⚠️ 安全提示：检测到旧版备份（${info.legacy_projects_count || 0} 个项目 / ${info.legacy_documents_count || 0} 篇文献）比当前库（${info.active_projects_count || 0} 个项目 / ${info.active_documents_count || 0} 篇文献）数据更完整${miss}，已自动禁用清理！建议先点「更改目录」接入旧目录核对。`;
          if (cleanBtn) {
            cleanBtn.disabled = true;
            cleanBtn.textContent = "已安全拦截";
          }
        } else {
          txt.textContent = `检测到 ${parts.join(" 与 ")}（共占用 ${sizeStr}；当前库 ${info.active_projects_count || 0} 个项目 / ${info.active_documents_count || 0} 篇文献）。清理将移入系统废纸篓/回收站，随时可还原。`;
          if (cleanBtn) {
            cleanBtn.disabled = false;
            cleanBtn.textContent = "移入废纸篓";
          }
        }
        bar.classList.remove("hidden");
        if ($("#settingsGeneralDot")) $("#settingsGeneralDot").classList.remove("hidden");
        if (!state._legacyCleanupPrompted && (info.cleanable_total_bytes || 0) > 0) {
          state._legacyCleanupPrompted = true;
          setTimeout(() => {
            if (info.legacy_has_more_data) {
              toast("检测到旧版目录包含更多项目或文献，请前往「平台设置 → 常规与升级」核对，系统已自动保护防止误删。", "info", 6500);
            } else {
              toast(`旧版数据已迁移完成，原有备份占用 ${sizeStr}，可前往「平台设置 → 常规与升级」移入废纸篓释放空间。`, "info", 5500);
            }
          }, 3800);
        }
      } else {
        bar.classList.add("hidden");
        if ($("#settingsGeneralDot")) $("#settingsGeneralDot").classList.add("hidden");
      }
    }
  } catch (_) {}
}

async function openDataDirInOS() {
  try {
    await api("/api/system/open-data-dir", { method: "POST", body: JSON.stringify({}) });
  } catch (e) {
    toast(`打开目录失败：${e.message}`, "error");
  }
}

async function handleZipUpgradeFile(file) {
  if (!file) return;
  if (!file.name.toLowerCase().endsWith(".zip")) {
    toast("请选择 .zip 格式的厦大专用版升级包", "error");
    return;
  }
  const ok = await window.DocuLabDialog.confirm(`确定要使用「${file.name}」进行一键升级吗？\n\n升级前系统会自动备份当前数据库，替换程序文件后自动重启并回到当前阅读位置（您的所有文献与笔记不会受影响）。`);
  if (!ok) return;

  saveLastSession(true);
  if ($("#aboutModal")) $("#aboutModal").classList.add("hidden");
  showLoading("正在校验升级包并自动备份数据库...");
  try {
    const updHeaders = { "Content-Type": "application/zip" };
    if (typeof window.getDocuLabExpectedUpdateSha256 === "function") {
      const sha = window.getDocuLabExpectedUpdateSha256();
      if (sha) updHeaders["X-DocuLab-SHA256"] = sha;
    }
    const resp = await fetch("/api/system/update-from-zip", {
      method: "POST",
      headers: updHeaders,
      body: file,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
      throw new Error(data.error || `升级失败 (HTTP ${resp.status})`);
    }
    const targetVer = data.target_version || "新版本";
    showLoading(`自动备份完成，正在升级至 v${targetVer} 并重启服务，请稍候...`);

    await new Promise((r) => setTimeout(r, 1500));
    const deadline = Date.now() + 35000;
    let recovered = false;
    while (Date.now() < deadline) {
      try {
        const hr = await fetch(`/api/health?t=${Date.now()}`, { cache: "no-store" });
        if (hr.ok) {
          const hd = await hr.json().catch(() => ({}));
          if (hd && hd.app === "DocuLab-XMU" && hd.version === targetVer) {
            recovered = true;
            break;
          }
        }
      } catch (_) {}
      await new Promise((r) => setTimeout(r, 700));
    }
    if (recovered) {
      showLoading(`已成功升级至 v${targetVer}，正在刷新界面...`);
      setTimeout(() => window.location.reload(), 350);
    } else {
      hideLoading();
      toast("新版本启动耗时较长，请手动刷新浏览器页面或点击桌面图标重新打开。", "info", 6000);
    }
  } catch (e) {
    hideLoading();
    toast(e.message || "一键升级失败", "error", 5000);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  if ($("#btnOpenDataDir")) $("#btnOpenDataDir").addEventListener("click", openDataDirInOS);
  if ($("#btnAboutOpenDataDir")) $("#btnAboutOpenDataDir").addEventListener("click", openDataDirInOS);

  const triggerZipPicker = () => {
    const inp = $("#updateZipFileInput");
    if (inp) {
      inp.value = "";
      inp.click();
    }
  };
  if ($("#btnImportUpdateZip")) $("#btnImportUpdateZip").addEventListener("click", triggerZipPicker);
  if ($("#btnAboutImportUpdateZip")) $("#btnAboutImportUpdateZip").addEventListener("click", triggerZipPicker);
  if ($("#updateZipFileInput")) {
    $("#updateZipFileInput").addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      if (f) handleZipUpgradeFile(f);
    });
  }

  const closeChangeDir = () => {
    if ($("#changeDataDirModal")) $("#changeDataDirModal").classList.add("hidden");
  };
  if ($("#btnChangeDataDir")) {
    $("#btnChangeDataDir").addEventListener("click", async () => {
      await loadStorageInfo();
      if ($("#newDataDirInput")) $("#newDataDirInput").value = "";
      if ($("#changeDataDirModal")) $("#changeDataDirModal").classList.remove("hidden");
    });
  }
  if ($("#btnCloseChangeDataDir")) $("#btnCloseChangeDataDir").addEventListener("click", closeChangeDir);
  if ($("#btnCancelChangeDataDir")) $("#btnCancelChangeDataDir").addEventListener("click", closeChangeDir);
  if ($("#btnPickNewDataDir")) {
    $("#btnPickNewDataDir").addEventListener("click", async () => {
      try {
        const res = await api("/api/system/pick-folder", {
          method: "POST",
          body: JSON.stringify({ prompt: "请选择新的 DocuLab 数据存储目录" }),
        });
        if (res && res.ok && res.path && $("#newDataDirInput")) {
          $("#newDataDirInput").value = res.path;
        }
      } catch (e) {
        toast(`打开文件夹选择器失败：${e.message}`, "error");
      }
    });
  }
  if ($("#btnCleanupLegacyData")) {
    $("#btnCleanupLegacyData").addEventListener("click", async () => {
      const info = state.storageInfo || {};
      const sizeStr = formatStorageBytes(info.cleanable_total_bytes || 0);
      const detailLines = [];
      if (info.legacy_data_exists && info.legacy_data_dir) detailLines.push(`· 旧版程序内目录：${info.legacy_data_dir}`);
      if (info.obsolete_db_exists) detailLines.push("· 当前数据目录中的旧版遗留数据库文件");
      if (info.legacy_has_more_data) {
        toast("旧版数据库包含更多项目或文献，系统已自动拦截清理以保护数据！", "error", 5000);
        return;
      }
      const cmpLine = `当前正在使用：${info.active_projects_count || 0} 个项目 / ${info.active_documents_count || 0} 篇文献\n旧版备份包含：${info.legacy_projects_count || 0} 个项目 / ${info.legacy_documents_count || 0} 篇文献`;
      const ok = await window.DocuLabDialog.confirm(`确认将以下旧版冗余数据移入系统废纸篓 / 回收站（约 ${sizeStr}）吗？\n\n${detailLines.join("\n")}\n\n${cmpLine}\n\n（非永久删除：系统会先在 backups/ 留存一份压缩备份，再移入系统废纸篓/回收站，随时可还原。）`);
      if (!ok) return;
      showLoading("正在备份并将旧版冗余数据移入废纸篓...");
      try {
        const res = await api("/api/system/cleanup-legacy-data", { method: "POST", body: JSON.stringify({}) });
        await loadStorageInfo();
        toast(`已将旧版冗余数据移入系统废纸篓/回收站（约 ${formatStorageBytes(res.freed_bytes || 0)}），清空废纸篓前随时可还原。`, "success", 5000);
      } catch (e) {
        toast(e.message || "清理失败", "error", 4500);
      } finally {
        hideLoading();
      }
    });
  }

  if ($("#btnConfirmChangeDataDir")) {
    $("#btnConfirmChangeDataDir").addEventListener("click", async () => {
      const newDir = ($("#newDataDirInput") ? $("#newDataDirInput").value : "").trim();
      if (!newDir) {
        toast("请先选择或输入新的数据目录路径", "error");
        return;
      }
      showLoading("正在切换并安全迁移数据目录...");
      try {
        const res = await api("/api/system/change-data-dir", {
          method: "POST",
          body: JSON.stringify({ new_dir: newDir, mode: "auto" }),
        });
        closeChangeDir();
        await Promise.all([loadProviders(), loadSettings(), loadProjects(), loadStorageInfo()]);
        if (state.projects.length) {
          state.currentProjectId = state.projects[0].id;
          state.selectedProjectEditId = state.currentProjectId;
        } else {
          state.currentProjectId = null;
        }
        renderProjectSelect();
        renderProvidersView();
        await loadDocuments();
        const verb = res.action === "attached" ? "已直接接入已有数据目录" : (res.action === "unchanged" ? "当前已在该目录" : "已完成数据迁移并切换至");
        toast(`${verb}：${res.data_dir}`, "success", 4500);
      } catch (e) {
        toast(e.message || "切换数据目录失败", "error", 4500);
      } finally {
        hideLoading();
      }
    });
  }
});

function switchSettingsSubtab(tabName) {
  const isGeneral = tabName === "general";
  $$("#settingsSubtabs .settings-subtab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.settingsTab === (isGeneral ? "general" : "models"));
  });
  if ($("#settingsPaneModels")) $("#settingsPaneModels").classList.toggle("hidden", isGeneral);
  if ($("#settingsPaneGeneral")) $("#settingsPaneGeneral").classList.toggle("hidden", !isGeneral);
  if ($("#settingsModelsTopbarRight")) $("#settingsModelsTopbarRight").classList.toggle("hidden", isGeneral);
  if ($("#settingsGeneralTopbarRight")) $("#settingsGeneralTopbarRight").classList.toggle("hidden", !isGeneral);
  if (isGeneral && typeof loadStorageInfo === "function") loadStorageInfo();
}

document.addEventListener("DOMContentLoaded", () => {
  $$("#settingsSubtabs .settings-subtab").forEach((btn) => {
    btn.addEventListener("click", () => switchSettingsSubtab(btn.dataset.settingsTab));
  });
});

async function openLegacyImportFlow() {
  try {
    const pick = await api("/api/system/pick-folder", {
      method: "POST",
      body: JSON.stringify({ prompt: "请选择旧版 DocuLab 文件夹（或其内部的 data 文件夹）" }),
    });
    if (!pick || !pick.ok || !pick.path) return;
    const ok = await window.DocuLabDialog.confirm(
      `确认从以下旧版目录导入研究数据吗？\n\n${pick.path}\n\n` +
      `· 系统会自动备份当前库后安全迁入旧版项目、文献与扫描原件；\n` +
      `· 原旧版文件夹完整保留，绝不删除任何文件。`
    );
    if (!ok) return;
    if ($("#onboardingImportModal")) $("#onboardingImportModal").classList.add("hidden");
    showLoading("正在安全导入旧版 DocuLab 数据库与扫描原件...");
    try {
      const res = await api("/api/system/import-legacy-dir", {
        method: "POST",
        body: JSON.stringify({ source_dir: pick.path }),
      });
      await Promise.all([loadProviders(), loadSettings(), loadProjects(), loadStorageInfo()]);
      if (state.projects.length) {
        state.currentProjectId = state.projects[0].id;
        state.selectedProjectEditId = state.currentProjectId;
      }
      renderProjectSelect();
      renderProvidersView();
      updateSidebarModelStatus();
      await loadDocuments();
      toast(
        `旧版数据导入完成！已迁入 ${res.imported_projects || 0} 个项目、${res.imported_documents || 0} 篇文献` +
        (res.copied_uploads ? `、${res.copied_uploads} 个扫描原件` : "") + `（原目录未作改动）。`,
        "success",
        6000
      );
    } finally {
      hideLoading();
    }
  } catch (e) {
    toast(e.message || "导入旧版数据失败", "error", 5500);
  }
}

async function dismissOnboardingModal() {
  if ($("#onboardingImportModal")) $("#onboardingImportModal").classList.add("hidden");
  try {
    await api("/api/system/dismiss-onboarding", { method: "POST", body: JSON.stringify({}) });
  } catch (_) {}
}

document.addEventListener("DOMContentLoaded", () => {
  const openReleasesPage = () => {
    const url = (state.storageInfo && state.storageInfo.releases_url) || "";
    if (url) window.open(url, "_blank", "noopener");
  };
  if ($("#btnDownloadInstaller")) $("#btnDownloadInstaller").addEventListener("click", openReleasesPage);
  if ($("#btnAboutDownloadInstaller")) $("#btnAboutDownloadInstaller").addEventListener("click", openReleasesPage);
  if ($("#btnImportLegacyDir")) $("#btnImportLegacyDir").addEventListener("click", openLegacyImportFlow);
  if ($("#btnOnboardingImportLegacy")) $("#btnOnboardingImportLegacy").addEventListener("click", openLegacyImportFlow);
  if ($("#btnOnboardingStartFresh")) $("#btnOnboardingStartFresh").addEventListener("click", dismissOnboardingModal);
  if ($("#btnCloseOnboarding")) $("#btnCloseOnboarding").addEventListener("click", dismissOnboardingModal);
});

window.doculabRefreshAfterBibImport = async function (targetProjectId, isNewProject) {
  try {
    await loadProjects();
    if (targetProjectId) {
      state.selectedProjectEditId = targetProjectId;
      if (isNewProject) {
        state.currentProjectId = targetProjectId;
      }
    }
    renderProjectSelect();
    if ($("#view-projects") && $("#view-projects").classList.contains("active")) {
      renderProjectsView();
    }
    await loadDocuments();
  } catch (_) {}
};
