/**
 * DocuLab v4.1 Foundation Module (Native ES Module, zero-build, CSP script-src 'self' compliant)
 * Handles: Strict Local Offline Mode toggle, local LLM & Offline OCR probe,
 * SQLite cold backup list/trigger/one-click restore, encrypted backup (.dlbak),
 * structured JSON export, hot-update SHA256 verification / rollback, and redacted diagnostic log.
 */

const $ = (id) => document.getElementById(id);

function showNotice(msg, isError = false) {
  if (typeof window.showToast === "function") {
    window.showToast(msg, isError ? "error" : "info");
    return;
  }
  const existing = document.getElementById("dlFoundationToast");
  if (existing) existing.remove();
  const el = document.createElement("div");
  el.id = "dlFoundationToast";
  el.textContent = msg;
  el.style.cssText = [
    "position:fixed", "bottom:20px", "right:20px", "z-index:9999",
    "padding:10px 14px", "border-radius:10px", "font-size:13px",
    "max-width:380px", "box-shadow:0 8px 24px rgba(0,0,0,0.18)",
    isError ? "background:#c63636;color:#fff;" : "background:#14263d;color:#fff;",
  ].join(";");
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

function formatSize(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

let _offlineEnabled = false;

function renderOfflineUI(enabled, runtimes) {
  _offlineEnabled = !!enabled;
  window.dispatchEvent(new CustomEvent("doculab:offline", { detail: _offlineEnabled }));
  const pill = $("btnOfflineModeToggle");
  const pillState = $("offlineModeStateText");
  const badge = $("v41OfflineBadge");
  const runtimeInfo = $("v41LocalRuntimeInfo");

  if (pill) {
    pill.classList.toggle("is-active", _offlineEnabled);
    pill.setAttribute("aria-pressed", _offlineEnabled ? "true" : "false");
  }
  if (pillState) {
    pillState.textContent = _offlineEnabled ? "已开启" : "未开启";
  }
  if (badge) {
    badge.textContent = _offlineEnabled ? "严格离线中" : "正常联网";
    badge.className = _offlineEnabled ? "dl-badge-safe" : "dl-badge-muted";
  }
  if (runtimeInfo && runtimes) {
    const parts = [];
    if (runtimes.ollama && runtimes.ollama.available) {
      parts.push(`Ollama 就绪（${(runtimes.ollama.models || []).length} 模型）`);
    } else if (runtimes.ollama) {
      parts.push("Ollama 未运行");
    }
    if (runtimes.lmstudio && runtimes.lmstudio.available) {
      parts.push(`LM Studio 就绪（${(runtimes.lmstudio.models || []).length} 模型）`);
    }
    if (runtimes.offline_ocr) {
      if (runtimes.offline_ocr.available) {
        const pref = runtimes.offline_ocr.preferred;
        const lbl = (runtimes.offline_ocr.engines && runtimes.offline_ocr.engines[pref] && runtimes.offline_ocr.engines[pref].label) || pref;
        parts.push(`离线识图：${lbl}`);
      } else {
        parts.push("未检测到 Apple Vision 或 Tesseract，MiniCPM 请在模型服务中测试");
      }
    }
    if (parts.length) runtimeInfo.textContent = parts.join(" · ");
  }
}

async function fetchOfflineStatus(probe = true) {
  try {
    const res = await fetch(`/api/system/offline-status?probe=${probe ? "1" : "0"}`);
    if (!res.ok) return;
    const data = await res.json();
    renderOfflineUI(data.strict_offline_mode, data.local_runtimes);
  } catch (_) {}
}

async function toggleOfflineMode() {
  const nextState = !_offlineEnabled;
  try {
    const res = await fetch("/api/system/offline-mode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: nextState }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "切换失败");
    renderOfflineUI(data.strict_offline_mode, data.local_runtimes);
    showNotice(data.message || (nextState ? "已开启严格本地离线模式" : "已关闭严格本地离线模式"));
  } catch (err) {
    showNotice(`切换离线模式失败：${err.message}`, true);
  }
}

async function restoreColdBackup(snapName) {
  const ok = window.confirm(
    `确定恢复冷备份「${snapName}」吗？\n\n恢复前系统会自动先为当前数据库留存一份 pre_restore 安全备份，确保零损失。`
  );
  if (!ok) return;
  try {
    const res = await fetch("/api/system/backups/restore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ snapshot: snapName }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "恢复失败");
    showNotice(data.message || `已恢复 ${snapName}，即将刷新页面`);
    await loadBackupsList();
    setTimeout(() => window.location.reload(), 900);
  } catch (err) {
    showNotice(`恢复冷备份失败：${err.message}`, true);
  }
}

async function loadBackupsList() {
  const listEl = $("v41BackupList");
  const codeInfoEl = $("v41CodeRollbackInfo");
  const rollbackBtn = $("btnV41RollbackCode");
  if (!listEl && !codeInfoEl) return;
  try {
    const res = await fetch("/api/system/backups");
    if (!res.ok) return;
    const data = await res.json();
    if (listEl) {
      const snaps = data.db_snapshots || [];
      listEl.innerHTML = "";
      if (!snaps.length) {
        const empty = document.createElement("div");
        empty.textContent = "尚无冷备份快照（启动时会自动创建每日备份）";
        listEl.appendChild(empty);
      } else {
        for (const s of snaps.slice(0, 7)) {
          const row = document.createElement("div");
          row.className = "dl-backup-item";
          const nameSpan = document.createElement("span");
          nameSpan.className = "dl-backup-name";
          nameSpan.textContent = s.name;
          const right = document.createElement("span");
          right.className = "dl-backup-right";
          const metaSpan = document.createElement("span");
          metaSpan.textContent = `${formatSize(s.size_bytes)} · ${s.mtime.slice(5, 16)}`;
          const btnRestore = document.createElement("button");
          btnRestore.type = "button";
          btnRestore.className = "btn btn-xs btn-ghost dl-backup-restore-btn";
          btnRestore.textContent = "恢复";
          btnRestore.addEventListener("click", () => restoreColdBackup(s.name));
          right.appendChild(metaSpan);
          right.appendChild(btnRestore);
          row.appendChild(nameSpan);
          row.appendChild(right);
          listEl.appendChild(row);
        }
      }
    }
    if (codeInfoEl) {
      const codes = data.code_backups || [];
      if (codes.length) {
        codeInfoEl.textContent = `最新源码回滚包：${codes[0].name}（共 ${codes.length} 份）`;
        if (rollbackBtn) rollbackBtn.disabled = false;
      } else {
        codeInfoEl.textContent = "暂无热更新源码回滚包（执行 ZIP 热升级时会自动创建）";
        if (rollbackBtn) rollbackBtn.disabled = true;
      }
    }
  } catch (_) {}
}

async function createManualBackup() {
  const btn = $("btnV41ManualBackup");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch("/api/system/backups", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label: "manual" }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "备份失败");
    showNotice(`已创建冷备份快照：${data.snapshot}`);
    await loadBackupsList();
  } catch (err) {
    showNotice(`创建备份失败：${err.message}`, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function exportEncryptedBackup() {
  const pwdInput = $("v41BackupPwdInput");
  const pwd = pwdInput ? pwdInput.value.trim() : "";
  if (pwd.length < 4) {
    showNotice("请先输入至少 4 位备份加密密码", true);
    if (pwdInput) pwdInput.focus();
    return;
  }
  const btn = $("btnV41ExportEncrypted");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch("/api/system/backup-encrypted", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: pwd, include_uploads: false }),
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.error || "加密导出失败");
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `DocuLab_XMU_backup_${new Date().toISOString().slice(0, 10)}.dlbak`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    if (pwdInput) pwdInput.value = "";
    showNotice("已导出密码保护备份包（.dlbak）");
  } catch (err) {
    showNotice(`导出加密备份失败：${err.message}`, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function downloadStructuredJson() {
  const a = document.createElement("a");
  a.href = "/api/system/export-json";
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
  showNotice("正在导出纯 JSON 结构化研究数据（已排除 API Key）");
}

async function rollbackLastUpdate() {
  const btn = $("btnV41RollbackCode");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch("/api/system/rollback-update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "回滚失败");
    showNotice(data.message || "已恢复上次热更新前的源码，请重启 DocuLab 生效");
    await loadBackupsList();
  } catch (err) {
    showNotice(`源码回滚失败：${err.message}`, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function downloadDiagnosticLog() {
  const a = document.createElement("a");
  a.href = "/api/system/diagnostic-log";
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
  showNotice("正在导出脱敏诊断日志（已自动隐藏 API Key）");
}

function bindEvents() {
  const pill = $("btnOfflineModeToggle");
  if (pill) pill.addEventListener("click", toggleOfflineMode);

  const settingsOfflineBtn = $("btnV41ToggleOffline");
  if (settingsOfflineBtn) settingsOfflineBtn.addEventListener("click", toggleOfflineMode);

  const probeBtn = $("btnV41ProbeLocalAI");
  if (probeBtn) {
    probeBtn.addEventListener("click", async () => {
      probeBtn.disabled = true;
      await fetchOfflineStatus(true);
      probeBtn.disabled = false;
      showNotice("已完成本机 Ollama / LM Studio / 离线 OCR 探测");
    });
  }

  const backupBtn = $("btnV41ManualBackup");
  if (backupBtn) backupBtn.addEventListener("click", createManualBackup);

  const encBtn = $("btnV41ExportEncrypted");
  if (encBtn) encBtn.addEventListener("click", exportEncryptedBackup);

  const jsonBtn = $("btnV41ExportJson");
  if (jsonBtn) jsonBtn.addEventListener("click", downloadStructuredJson);

  const diagBtn = $("btnV41ExportDiagLog");
  if (diagBtn) diagBtn.addEventListener("click", downloadDiagnosticLog);

  const rollbackBtn = $("btnV41RollbackCode");
  if (rollbackBtn) rollbackBtn.addEventListener("click", rollbackLastUpdate);

  document.querySelectorAll('[data-settings-tab="general"]').forEach((tabBtn) => {
    tabBtn.addEventListener("click", () => {
      fetchOfflineStatus(true);
      loadBackupsList();
    });
  });

  window.getDocuLabExpectedUpdateSha256 = () => {
    const inp = $("v41UpdateSha256Input");
    return inp ? inp.value.trim() : "";
  };

  window.addEventListener("unhandledrejection", (ev) => {
    const reason = ev && ev.reason ? (ev.reason.message || String(ev.reason)) : "未知异步错误";
    if (reason && !reason.includes("AbortError")) {
      showNotice(`操作异常：${reason.slice(0, 120)}`, true);
    }
  });
}

function initFoundation() {
  bindEvents();
  fetchOfflineStatus(false);
  loadBackupsList();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initFoundation);
} else {
  initFoundation();
}
