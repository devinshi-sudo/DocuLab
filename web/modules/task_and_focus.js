/**
 * DocuLab v4.1 Cancellable Task Queue Dock, Reader Compact/Pro Mode Toggle,
 * Local Offline OCR Trigger & Global Keyboard Shortcuts (Native ES Module, CSP compliant)
 */

const $ = (id) => document.getElementById(id);

let _pollTimer = null;

function toast(msg, isErr = false) {
  if (typeof window.showToast === "function") {
    window.showToast(msg, isErr ? "error" : "info");
    return;
  }
  const el = document.createElement("div");
  el.textContent = msg;
  el.style.cssText =
    "position:fixed;bottom:20px;right:20px;z-index:9999;padding:10px 14px;border-radius:10px;font-size:13px;color:#fff;background:" +
    (isErr ? "#c63636" : "#14263d");
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

// ── 1. Cancellable Background Task Queue Dock ────────────────────────────────
function renderTaskDock(tasks) {
  const dock = $("v41TaskDock");
  if (!dock) return;
  const active = (tasks || []).filter((t) => t.status === "running");
  const recentDone = (tasks || []).filter((t) => t.status !== "running").slice(0, 1);
  const visible = active.length ? active : [];
  if (!visible.length) {
    dock.classList.add("hidden");
    dock.innerHTML = "";
    if (_pollTimer) {
      clearInterval(_pollTimer);
      _pollTimer = null;
    }
    return;
  }

  dock.classList.remove("hidden");
  dock.innerHTML = "";
  for (const t of visible.slice(0, 3)) {
    const card = document.createElement("div");
    card.className = "dl-task-card";

    const head = document.createElement("div");
    head.className = "dl-task-head";
    const title = document.createElement("span");
    title.className = "dl-task-title";
    title.textContent = t.title || "后台任务";
    const btnCancel = document.createElement("button");
    btnCancel.type = "button";
    btnCancel.className = "btn btn-xs btn-ghost";
    btnCancel.textContent = "取消";
    btnCancel.addEventListener("click", async () => {
      btnCancel.disabled = true;
      try {
        await fetch(`/api/tasks/${encodeURIComponent(t.id)}/cancel`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        });
        toast("已请求取消任务");
        pollTasksOnce();
      } catch (err) {
        toast(`取消失败：${err.message}`, true);
      }
    });
    head.appendChild(title);
    head.appendChild(btnCancel);

    const msg = document.createElement("div");
    msg.className = "dl-task-msg";
    msg.textContent = t.message || "处理中...";

    const barWrap = document.createElement("div");
    barWrap.className = "dl-task-bar";
    const barFill = document.createElement("div");
    barFill.className = "dl-task-fill";
    const pct = Math.min(100, Math.round(((t.progress || 0) / Math.max(1, t.total || 1)) * 100));
    barFill.style.width = `${pct}%`;
    barWrap.appendChild(barFill);

    card.appendChild(head);
    card.appendChild(msg);
    card.appendChild(barWrap);
    dock.appendChild(card);
  }
  void recentDone;
}

async function pollTasksOnce() {
  try {
    const res = await fetch("/api/tasks");
    if (!res.ok) return;
    const data = await res.json();
    const tasks = data.tasks || [];
    renderTaskDock(tasks);
    if (tasks.some((t) => t.status === "running") && !_pollTimer) {
      _pollTimer = setInterval(pollTasksOnce, 1200);
    }
  } catch (_) {}
}

window.DocuLabTaskDock = {
  refresh: pollTasksOnce,
};

// ── 3. Local Offline OCR Trigger (Apple Vision / Tesseract) ─────────────────
function bindOfflineOcrButton() {
  const btn = $("btnOfflineOcrLocal");
  if (!btn) return;
  btn.addEventListener("click", async () => {
    const activeDocEl = document.querySelector(".doc-item.active");
    const docId = activeDocEl ? activeDocEl.getAttribute("data-id") || activeDocEl.dataset.docId : "";
    if (!docId) {
      toast("请先在左侧选中一份图片档案", true);
      return;
    }
    btn.disabled = true;
    toast("正在调用本机离线 OCR 识图（全程不联网）...");
    try {
      const res = await fetch("/api/ai/offline-ocr", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ doc_id: docId, engine: "auto" }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "离线识图失败");
      if (data.text) {
        try {
          await navigator.clipboard.writeText(data.text);
          toast(`${data.engine_label} 识别完成（${data.elapsed_ms}ms），全文已复制到剪贴板`);
        } catch (_) {
          toast(`${data.engine_label} 识别完成（${data.elapsed_ms}ms，共 ${data.text.length} 字）`);
        }
      } else {
        toast(`${data.engine_label} 未识别到文字内容`, true);
      }
    } catch (err) {
      toast(`离线识图失败：${err.message}`, true);
    } finally {
      btn.disabled = false;
    }
  });
}

// ── 4. Core Keyboard Shortcuts (Alt+1 / Alt+2 / Alt+S) ──────────────────────
function initKeyboardShortcuts() {
  document.addEventListener("keydown", (ev) => {
    if (!ev.altKey || ev.ctrlKey || ev.metaKey) return;
    if (ev.key === "1") {
      const tab = document.querySelector('[data-view="reader"], #navReaderBtn');
      if (tab) {
        ev.preventDefault();
        tab.click();
      }
    } else if (ev.key === "2") {
      const tab = document.querySelector('[data-view="writer"], #navWriterBtn');
      if (tab) {
        ev.preventDefault();
        tab.click();
      }
    } else if (ev.key.toLowerCase() === "s") {
      if (window.DocuLabWriterBridge && typeof window.DocuLabWriterBridge.flushSave === "function") {
        ev.preventDefault();
        window.DocuLabWriterBridge.flushSave(false);
        toast("已触发立即保存");
      }
    }
  });
}

function initAll() {
  bindOfflineOcrButton();
  initKeyboardShortcuts();
  pollTasksOnce();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initAll);
} else {
  initAll();
}
