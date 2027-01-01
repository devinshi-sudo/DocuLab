/**
 * DocuLab v4.1 Manuscript Version Snapshots & Red/Green Diff Modal (Native ES Module, CSP compliant)
 */

const $ = (id) => document.getElementById(id);

let _activeRevId = "";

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

function getWriterContext() {
  if (window.DocuLabWriterBridge && typeof window.DocuLabWriterBridge.getContext === "function") {
    return window.DocuLabWriterBridge.getContext();
  }
  return { manuscriptId: "", sectionId: "", sectionTitle: "" };
}

async function openVersionModal() {
  const modal = $("v41VersionModal");
  if (!modal) return;
  const ctx = getWriterContext();
  if (!ctx.manuscriptId || !ctx.sectionId) {
    toast("请先选择或新建一篇论文并选中章节，再查看版本历史", true);
    return;
  }
  const sub = $("v41VersionSubtitle");
  if (sub) sub.textContent = `当前章节：${ctx.sectionTitle || "未命名章节"}`;
  modal.classList.remove("hidden");
  _activeRevId = "";
  const diffBox = $("v41DiffViewer");
  if (diffBox) {
    diffBox.innerHTML = "";
    const p = document.createElement("div");
    p.className = "dl-diff-empty";
    p.textContent = "点击左侧任意历史快照，即可对比其与当前正文的红绿增删变化。";
    diffBox.appendChild(p);
  }
  const btnRestore = $("btnV41RestoreRev");
  if (btnRestore) btnRestore.disabled = true;
  await refreshRevisionList();
}

function closeVersionModal() {
  const modal = $("v41VersionModal");
  if (modal) modal.classList.add("hidden");
}

async function refreshRevisionList() {
  const listEl = $("v41RevList");
  if (!listEl) return;
  const ctx = getWriterContext();
  if (!ctx.manuscriptId || !ctx.sectionId) return;
  try {
    const res = await fetch(
      `/api/manuscripts/${encodeURIComponent(ctx.manuscriptId)}/revisions?section_id=${encodeURIComponent(ctx.sectionId)}`
    );
    const data = await res.json();
    const items = data.revisions || [];
    listEl.innerHTML = "";
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "dl-diff-empty";
      empty.textContent = "本章节尚无历史快照。编辑保存时会自动留档，也可点击上方保存里程碑。";
      listEl.appendChild(empty);
      return;
    }
    items.forEach((rev) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "dl-rev-item" + (rev.id === _activeRevId ? " active" : "");

      const top = document.createElement("div");
      top.className = "dl-rev-item-top";
      const lbl = document.createElement("span");
      lbl.className = "dl-rev-label";
      lbl.textContent = rev.label || "快照";
      top.appendChild(lbl);
      if (rev.is_milestone) {
        const tag = document.createElement("span");
        tag.className = "dl-badge-safe";
        tag.textContent = "里程碑";
        top.appendChild(tag);
      }

      const meta = document.createElement("div");
      meta.className = "dl-rev-meta";
      meta.textContent = `${rev.created_at} · ${rev.word_count} 字`;

      btn.appendChild(top);
      btn.appendChild(meta);
      btn.addEventListener("click", () => loadDiff(rev.id));
      listEl.appendChild(btn);
    });
  } catch (err) {
    toast(`加载版本列表失败：${err.message}`, true);
  }
}

async function loadDiff(revId) {
  _activeRevId = revId;
  const listEl = $("v41RevList");
  if (listEl) {
    listEl.querySelectorAll(".dl-rev-item").forEach((el) => el.classList.remove("active"));
  }
  const diffBox = $("v41DiffViewer");
  const summaryEl = $("v41DiffSummary");
  const btnRestore = $("btnV41RestoreRev");
  if (diffBox) diffBox.textContent = "正在计算差异...";
  try {
    const res = await fetch(`/api/revisions/${encodeURIComponent(revId)}/diff`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "对比失败");
    if (summaryEl) {
      const s = data.summary || {};
      const delta = s.word_delta || 0;
      const sign = delta > 0 ? `+${delta}` : `${delta}`;
      summaryEl.textContent = `对比「${data.revision.label}」→ 当前正文：新增 ${s.added_paragraphs || 0} 段 / 删除 ${s.removed_paragraphs || 0} 段（字数变化 ${sign}）`;
    }
    if (diffBox) {
      diffBox.innerHTML = "";
      const blocks = data.blocks || [];
      if (!blocks.length) {
        const empty = document.createElement("div");
        empty.className = "dl-diff-empty";
        empty.textContent = "该版本与当前正文内容完全一致。";
        diffBox.appendChild(empty);
      } else {
        blocks.forEach((b) => {
          const line = document.createElement("div");
          line.className = `dl-diff-line is-${b.type}`;
          const prefix = b.type === "insert" ? "+ " : b.type === "delete" ? "− " : "  ";
          line.textContent = prefix + b.text;
          diffBox.appendChild(line);
        });
      }
    }
    if (btnRestore) btnRestore.disabled = false;
  } catch (err) {
    toast(`差异对比失败：${err.message}`, true);
  }
}

async function saveMilestone() {
  const ctx = getWriterContext();
  if (!ctx.manuscriptId || !ctx.sectionId) return;
  const inp = $("v41MilestoneInput");
  const label = (inp ? inp.value.trim() : "") || "手动里程碑";
  const btn = $("btnV41SaveMilestone");
  if (btn) btn.disabled = true;
  try {
    if (window.DocuLabWriterBridge && typeof window.DocuLabWriterBridge.flushSave === "function") {
      await window.DocuLabWriterBridge.flushSave();
    }
    const res = await fetch(`/api/manuscripts/${encodeURIComponent(ctx.manuscriptId)}/revisions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ section_id: ctx.sectionId, label }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "保存快照失败");
    if (inp) inp.value = "";
    toast(`已保存里程碑快照「${label}」`);
    await refreshRevisionList();
  } catch (err) {
    toast(`保存里程碑失败：${err.message}`, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function restoreActiveRevision() {
  if (!_activeRevId) return;
  const btn = $("btnV41RestoreRev");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch(`/api/revisions/${encodeURIComponent(_activeRevId)}/restore`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "回滚失败");
    toast(data.message || "已回滚章节内容");
    if (window.DocuLabWriterBridge && typeof window.DocuLabWriterBridge.reloadManuscript === "function") {
      await window.DocuLabWriterBridge.reloadManuscript();
    }
    closeVersionModal();
  } catch (err) {
    toast(`回滚失败：${err.message}`, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function initVersionDiff() {
  const openBtn = $("btnWriterVersions");
  if (openBtn) openBtn.addEventListener("click", openVersionModal);

  const closeBtn = $("btnV41CloseVersionModal");
  if (closeBtn) closeBtn.addEventListener("click", closeVersionModal);

  const backdrop = $("v41VersionModal");
  if (backdrop) {
    backdrop.addEventListener("click", (ev) => {
      if (ev.target === backdrop) closeVersionModal();
    });
  }

  const saveBtn = $("btnV41SaveMilestone");
  if (saveBtn) saveBtn.addEventListener("click", saveMilestone);

  const restoreBtn = $("btnV41RestoreRev");
  if (restoreBtn) restoreBtn.addEventListener("click", restoreActiveRevision);
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initVersionDiff);
} else {
  initVersionDiff();
}
