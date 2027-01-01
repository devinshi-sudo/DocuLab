/**
 * DocuLab v4.1 Pre-Submission Pure Citation Checklist (Native ES Module, CSP compliant)
 * Supports library footnotes, author custom footnotes, composite notes, editable author verification notes,
 * check-off persistence, and Markdown / printable HTML export.
 */

const $ = (id) => document.getElementById(id);

let _checklistData = null;
let _activeFilter = "all";
const _saveTimers = new Map();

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

function getCtx() {
  if (window.DocuLabWriterBridge && typeof window.DocuLabWriterBridge.getContext === "function") {
    return window.DocuLabWriterBridge.getContext();
  }
  return { manuscriptId: "", sectionId: "", sectionTitle: "" };
}

function statusLabel(st) {
  return (
    {
      exact: "原文一致",
      partial: "部分吻合",
      mismatch: "疑似偏差",
      manual: "作者自填",
      unlinked: "无原文比对",
    }[st] || st
  );
}

function updateSummaryBar() {
  const bar = $("v41ChecklistSummary");
  if (!bar || !_checklistData) return;
  const items = _checklistData.items || [];
  const checked = items.filter((x) => x.checked).length;
  const custom = items.filter((x) => x.source_kind === "author_custom").length;
  const mismatch = items.filter((x) => x.verify_status === "mismatch").length;
  bar.textContent = `共 ${items.length} 条脚注 · 已复核 ${checked} 条 · 作者自填注 ${custom} 条 · 疑似偏差 ${mismatch} 条`;
}

async function persistCheckItem(msId, fnId, patch) {
  try {
    const res = await fetch(`/api/manuscripts/${encodeURIComponent(msId)}/citation-checklist`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ fn_id: fnId, ...patch }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "保存失败");
  } catch (err) {
    toast(`保存核对备注失败：${err.message}`, true);
  }
}

function renderChecklistRows() {
  const container = $("v41ChecklistBody");
  if (!container || !_checklistData) return;
  const msId = _checklistData.manuscript_id;
  const all = _checklistData.items || [];
  const filtered = all.filter((it) => {
    if (_activeFilter === "unchecked") return !it.checked;
    if (_activeFilter === "custom") return it.source_kind === "author_custom" || it.source_kind === "composite";
    if (_activeFilter === "mismatch") return it.verify_status === "mismatch" || it.verify_status === "partial";
    return true;
  });

  container.innerHTML = "";
  if (!filtered.length) {
    const empty = document.createElement("div");
    empty.className = "dl-diff-empty";
    empty.textContent = all.length ? "当前筛选条件下没有匹配的脚注条目。" : "当前论文尚未插入任何脚注。";
    container.appendChild(empty);
    updateSummaryBar();
    return;
  }

  for (const it of filtered) {
    const row = document.createElement("div");
    row.className = "dl-ck-row" + (it.checked ? " is-checked" : "");

    const left = document.createElement("label");
    left.className = "dl-ck-check";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = !!it.checked;
    cb.addEventListener("change", () => {
      it.checked = cb.checked;
      row.classList.toggle("is-checked", it.checked);
      updateSummaryBar();
      persistCheckItem(msId, it.fn_id, { checked: it.checked });
    });
    const numSpan = document.createElement("span");
    numSpan.className = "dl-ck-num";
    numSpan.textContent = `[${it.index}]`;
    left.appendChild(cb);
    left.appendChild(numSpan);

    const main = document.createElement("div");
    main.className = "dl-ck-main";

    const head = document.createElement("div");
    head.className = "dl-ck-head";

    const kindBadge = document.createElement("span");
    kindBadge.className = "dl-ck-tag kind-" + it.source_kind;
    kindBadge.textContent = it.source_kind_label;
    head.appendChild(kindBadge);

    const stBadge = document.createElement("span");
    stBadge.className = "dl-ck-tag st-" + it.verify_status;
    stBadge.textContent = statusLabel(it.verify_status);
    head.appendChild(stBadge);

    if (it.page_number) {
      const pg = document.createElement("span");
      pg.className = "dl-ck-meta";
      pg.textContent = `p.${it.page_number}`;
      head.appendChild(pg);
    }
    if (it.section_title) {
      const sec = document.createElement("span");
      sec.className = "dl-ck-meta";
      sec.textContent = it.section_title;
      head.appendChild(sec);
    }

    const fnText = document.createElement("div");
    fnText.className = "dl-ck-fn";
    fnText.textContent = it.formatted_footnote || "（空白注释）";

    main.appendChild(head);
    main.appendChild(fnText);

    if (it.quote_excerpt) {
      const qEl = document.createElement("div");
      qEl.className = "dl-ck-quote";
      qEl.textContent = `正文引文：「${it.quote_excerpt.slice(0, 110)}」`;
      main.appendChild(qEl);
    }

    const noteWrap = document.createElement("div");
    noteWrap.className = "dl-ck-note-wrap";
    const noteInput = document.createElement("input");
    noteInput.type = "text";
    noteInput.className = "dl-ck-note-input";
    noteInput.placeholder = "添加作者核对备注（如：已核原档无误 / 待补卷号页码）...";
    noteInput.value = it.author_note || "";
    noteInput.maxLength = 2000;
    noteInput.addEventListener("input", () => {
      it.author_note = noteInput.value;
      const key = `${msId}:${it.fn_id}`;
      if (_saveTimers.has(key)) clearTimeout(_saveTimers.get(key));
      _saveTimers.set(
        key,
        setTimeout(() => {
          _saveTimers.delete(key);
          persistCheckItem(msId, it.fn_id, { author_note: it.author_note });
        }, 450)
      );
    });
    noteWrap.appendChild(noteInput);
    main.appendChild(noteWrap);

    row.appendChild(left);
    row.appendChild(main);
    container.appendChild(row);
  }
  updateSummaryBar();
}

async function openChecklistModal() {
  const modal = $("v41ChecklistModal");
  if (!modal) return;
  const ctx = getCtx();
  if (!ctx.manuscriptId) {
    toast("请先选择或新建一篇论文，再打开引文核对表", true);
    return;
  }
  if (window.DocuLabWriterBridge && typeof window.DocuLabWriterBridge.flushSave === "function") {
    try {
      await window.DocuLabWriterBridge.flushSave(false);
    } catch (_) {}
  }
  modal.classList.remove("hidden");
  const body = $("v41ChecklistBody");
  if (body) body.textContent = "正在生成引文核对清单...";
  try {
    const res = await fetch(`/api/manuscripts/${encodeURIComponent(ctx.manuscriptId)}/citation-checklist`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "加载失败");
    _checklistData = data;
    const titleEl = $("v41ChecklistTitle");
    if (titleEl) titleEl.textContent = `引文核对表 · ${data.manuscript_title}`;
    renderChecklistRows();
  } catch (err) {
    if (body) body.textContent = `加载失败：${err.message}`;
  }
}

function closeChecklistModal() {
  const modal = $("v41ChecklistModal");
  if (modal) modal.classList.add("hidden");
}

function exportChecklist(fmt) {
  if (!_checklistData || !_checklistData.manuscript_id) return;
  const a = document.createElement("a");
  a.href = `/api/manuscripts/${encodeURIComponent(_checklistData.manuscript_id)}/citation-checklist/export?format=${fmt}`;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
  toast(fmt === "html" ? "正在导出可打印 HTML 核对表" : "正在导出 Markdown 引文核对表");
}

function bindChecklistEvents() {
  const btnOpen = $("btnWriterChecklist");
  if (btnOpen) btnOpen.addEventListener("click", openChecklistModal);

  const btnClose = $("btnV41ChecklistClose");
  if (btnClose) btnClose.addEventListener("click", closeChecklistModal);

  const modal = $("v41ChecklistModal");
  if (modal) {
    modal.addEventListener("click", (ev) => {
      if (ev.target === modal) closeChecklistModal();
    });
  }

  document.querySelectorAll("[data-ck-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      _activeFilter = btn.getAttribute("data-ck-filter") || "all";
      document.querySelectorAll("[data-ck-filter]").forEach((b) => b.classList.toggle("active", b === btn));
      renderChecklistRows();
    });
  });

  const btnMd = $("btnV41ChecklistExportMd");
  if (btnMd) btnMd.addEventListener("click", () => exportChecklist("md"));

  const btnHtml = $("btnV41ChecklistExportHtml");
  if (btnHtml) btnHtml.addEventListener("click", () => exportChecklist("html"));
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bindChecklistEvents);
} else {
  bindChecklistEvents();
}
