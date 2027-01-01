/**
 * DocuLab v4.1 Phase 2: External Bibliography Importer Modal (Native ES Module, CSP compliant)
 * Supports: Zotero local read-only direct connection + EndNote XML / .enw / RIS / BibTeX
 */

const $ = (id) => document.getElementById(id);

let _bibActiveTab = "zotero";
let _bibFileText = "";
let _bibFileName = "";
let _zoteroProbeData = null;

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
  setTimeout(() => el.remove(), 3400);
}

function syncNewProjectRow() {
  const sel = $("v41BibTargetProject");
  const row = $("v41BibNewProjectRow");
  if (!sel || !row) return;
  const isNew = sel.value === "__NEW__";
  row.classList.toggle("hidden", !isNew);
  if (isNew) {
    autoSuggestNewProjectName();
  }
}

function autoSuggestNewProjectName() {
  const inp = $("v41BibNewProjectName");
  if (!inp || inp.dataset.userEdited === "1") return;
  if (_bibActiveTab === "zotero") {
    const colSel = $("v41ZoteroCollectionSelect");
    if (colSel && colSel.value && colSel.value !== "all") {
      const rawLabel = colSel.options[colSel.selectedIndex]?.textContent || "";
      const cleanName = rawLabel.replace(/（\d+）\s*$/, "").trim();
      if (cleanName) {
        inp.value = cleanName;
        return;
      }
    }
    if (!inp.value.trim()) inp.value = "Zotero 导入书库";
  } else if (_bibFileName) {
    const stem = _bibFileName.replace(/\.[^.]+$/, "").trim();
    if (stem) inp.value = stem;
  }
}

async function populateProjectTargets() {
  const sel = $("v41BibTargetProject");
  if (!sel) return;
  try {
    const res = await fetch("/api/projects");
    const data = await res.json();
    const projs = Array.isArray(data.projects) ? data.projects : (Array.isArray(data) ? data : []);
    const activeSelect = document.getElementById("projectSelect");
    const curPid = activeSelect ? activeSelect.value : "";
    sel.innerHTML = "";

    const newOpt = document.createElement("option");
    newOpt.value = "__NEW__";
    newOpt.textContent = "＋ 新建研究项目并导入…";
    sel.appendChild(newOpt);

    let matchedExisting = false;
    for (const p of projs) {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = p.name;
      if (p.id === curPid) {
        opt.selected = true;
        matchedExisting = true;
      }
      sel.appendChild(opt);
    }
    if (!matchedExisting && projs.length > 0) {
      sel.value = projs[0].id;
    } else if (!projs.length) {
      sel.value = "__NEW__";
    }
    syncNewProjectRow();
  } catch (_) {}
}

function renderPreviewList(container, items, fmtLabel) {
  if (!container) return;
  container.innerHTML = "";
  if (!items || !items.length) {
    const empty = document.createElement("div");
    empty.className = "dl-diff-empty";
    empty.textContent = "暂无可预览的题录条目。";
    container.appendChild(empty);
    return;
  }
  const head = document.createElement("div");
  head.className = "dl-bib-preview-head";
  head.textContent = `已解析 ${items.length} 条题录${fmtLabel ? `（格式：${fmtLabel}）` : ""}，导入时将按题名+年份/DOI 自动去重`;
  container.appendChild(head);

  for (const it of items.slice(0, 40)) {
    const row = document.createElement("div");
    row.className = "dl-bib-preview-row";
    const t = document.createElement("div");
    t.className = "dl-bib-preview-title";
    t.textContent = it.title || "未命名文献";
    const meta = document.createElement("div");
    meta.className = "dl-bib-preview-meta";
    const bits = [it.authors, it.year, it.container_title || it.publisher, it.pdf_path ? "含本地PDF" : ""].filter(Boolean);
    meta.textContent = bits.join(" · ") || it.category;
    row.appendChild(t);
    row.appendChild(meta);
    container.appendChild(row);
  }
  if (items.length > 40) {
    const more = document.createElement("div");
    more.className = "dl-foundation-meta";
    more.textContent = `…… 其余 ${items.length - 40} 条将在导入时一并处理`;
    container.appendChild(more);
  }
}

async function probeZoteroLocal() {
  const pathInput = $("v41ZoteroPathInput");
  const statusEl = $("v41ZoteroStatus");
  const colSel = $("v41ZoteroCollectionSelect");
  const customPath = pathInput ? pathInput.value.trim() : "";
  if (statusEl) statusEl.textContent = "正在只读探测本机 Zotero 数据库...";
  try {
    const res = await fetch(`/api/import/zotero/probe?db_path=${encodeURIComponent(customPath)}`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "探测失败");
    _zoteroProbeData = data;
    if (pathInput && data.db_path && !customPath) pathInput.value = data.db_path;
    if (!data.found) {
      if (statusEl) statusEl.textContent = `未在默认路径找到 zotero.sqlite（可手动输入路径后重测）`;
      if (colSel) colSel.innerHTML = '<option value="all">未检测到 Zotero 库</option>';
      return;
    }
    if (statusEl) statusEl.textContent = `已只读连接 Zotero（共 ${data.total_items} 条文献，${(data.collections || []).length} 个集合，绝不修改原库）`;
    if (colSel) {
      colSel.innerHTML = "";
      const allOpt = document.createElement("option");
      allOpt.value = "all";
      allOpt.textContent = `全部文献（${data.total_items} 条）`;
      colSel.appendChild(allOpt);
      for (const c of data.collections || []) {
        const opt = document.createElement("option");
        opt.value = String(c.id);
        opt.textContent = `${c.name}（${c.item_count}）`;
        colSel.appendChild(opt);
      }
    }
  } catch (err) {
    if (statusEl) statusEl.textContent = `探测失败：${err.message}`;
  }
}

async function previewZotero() {
  const pathInput = $("v41ZoteroPathInput");
  const colSel = $("v41ZoteroCollectionSelect");
  const box = $("v41BibPreviewBox");
  if (box) box.textContent = "正在只读读取 Zotero 题录...";
  try {
    const res = await fetch("/api/import/zotero/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        db_path: pathInput ? pathInput.value.trim() : "",
        collection_id: colSel ? colSel.value : "all",
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "读取失败");
    renderPreviewList(box, data.items || [], "Zotero 只读直连");
  } catch (err) {
    if (box) box.textContent = `预览失败：${err.message}`;
  }
}

async function previewBibFile() {
  const textArea = $("v41BibPasteInput");
  const box = $("v41BibPreviewBox");
  const text = (_bibFileText || (textArea ? textArea.value : "")).trim();
  if (!text) {
    toast("请先选择 .xml / .enw / .ris / .bib 文件或粘贴题录内容", true);
    return;
  }
  if (box) box.textContent = "正在解析题录文件...";
  try {
    const res = await fetch("/api/import/bib/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, filename: _bibFileName }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "解析失败");
    renderPreviewList(box, data.items || [], (data.format || "").toUpperCase());
  } catch (err) {
    if (box) box.textContent = `解析失败：${err.message}`;
  }
}

async function executeImport() {
  const targetSel = $("v41BibTargetProject");
  const folderInp = $("v41BibFolderInput");
  const newProjInp = $("v41BibNewProjectName");
  const btn = $("btnV41BibDoImport");
  const pid = targetSel ? targetSel.value : "";
  if (!pid) {
    toast("请选择目标研究项目或新建研究项目", true);
    return;
  }
  const isNewProj = pid === "__NEW__";
  const createProjName = isNewProj && newProjInp ? newProjInp.value.trim() : "";
  const folderName = folderInp ? folderInp.value.trim() : "";
  const pdfCheck = $("v41BibImportPdfCheck");
  const importPdfs = Boolean(pdfCheck && pdfCheck.checked);
  if (btn) btn.disabled = true;
  try {
    let res;
    if (_bibActiveTab === "zotero") {
      const pathInput = $("v41ZoteroPathInput");
      const colSel = $("v41ZoteroCollectionSelect");
      res = await fetch("/api/import/zotero/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: pid,
          create_project_name: createProjName,
          db_path: pathInput ? pathInput.value.trim() : "",
          collection_id: colSel ? colSel.value : "all",
          folder_name: folderName,
          import_pdfs: importPdfs,
        }),
      });
    } else {
      const textArea = $("v41BibPasteInput");
      const text = (_bibFileText || (textArea ? textArea.value : "")).trim();
      if (!text) throw new Error("请先选择或粘贴题录文件");
      res = await fetch("/api/import/bib/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: pid,
          create_project_name: createProjName,
          text,
          filename: _bibFileName,
          folder_name: folderName,
          import_pdfs: importPdfs,
        }),
      });
    }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "导入失败");
    const pdfPart = importPdfs ? `，复制 PDF 附件 ${data.pdfs_imported || 0} 份` : "";
    const projPrefix = data.created_project ? `已新建项目「${data.created_project.name}」并导入：` : "导入完成：";
    toast(`${projPrefix}新增 ${data.imported} 条${pdfPart}，跳过重复 ${data.skipped_duplicates} 条`);
    closeBibModal();
    if (typeof window.doculabRefreshAfterBibImport === "function") {
      await window.doculabRefreshAfterBibImport(data.project_id || "", Boolean(data.created_project));
    } else if (typeof window.loadDocuments === "function") {
      window.loadDocuments();
    }
  } catch (err) {
    toast(`导入失败：${err.message}`, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function switchBibTab(tab) {
  _bibActiveTab = tab;
  document.querySelectorAll("[data-bib-tab]").forEach((b) => {
    b.classList.toggle("active", b.getAttribute("data-bib-tab") === tab);
  });
  const zPane = $("v41BibZoteroPane");
  const fPane = $("v41BibFilePane");
  if (zPane) zPane.classList.toggle("hidden", tab !== "zotero");
  if (fPane) fPane.classList.toggle("hidden", tab !== "file");
}

async function openBibModal() {
  const modal = $("v41BibImportModal");
  if (!modal) return;
  const newProjInp = $("v41BibNewProjectName");
  if (newProjInp) { newProjInp.value = ""; newProjInp.dataset.userEdited = ""; }
  modal.classList.remove("hidden");
  await populateProjectTargets();
  if (!_zoteroProbeData) {
    probeZoteroLocal();
  }
}

function closeBibModal() {
  const modal = $("v41BibImportModal");
  if (modal) modal.classList.add("hidden");
}

function bindBibImportEvents() {
  const openBtn = $("btnOpenBibImport");
  if (openBtn) openBtn.addEventListener("click", openBibModal);

  const targetSel = $("v41BibTargetProject");
  if (targetSel) targetSel.addEventListener("change", syncNewProjectRow);

  const newProjInp = $("v41BibNewProjectName");
  if (newProjInp) {
    newProjInp.addEventListener("input", () => {
      newProjInp.dataset.userEdited = newProjInp.value.trim() ? "1" : "";
    });
  }

  const colSel = $("v41ZoteroCollectionSelect");
  if (colSel) colSel.addEventListener("change", autoSuggestNewProjectName);

  const closeBtn = $("btnV41BibClose");
  if (closeBtn) closeBtn.addEventListener("click", closeBibModal);

  const cancelBtn = $("btnV41BibCancel");
  if (cancelBtn) cancelBtn.addEventListener("click", closeBibModal);

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      const m = $("v41BibImportModal");
      if (m && !m.classList.contains("hidden")) closeBibModal();
    }
  });

  const modal = $("v41BibImportModal");
  if (modal) {
    modal.addEventListener("click", (ev) => {
      if (ev.target === modal) closeBibModal();
    });
  }

  document.querySelectorAll("[data-bib-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchBibTab(btn.getAttribute("data-bib-tab") || "zotero"));
  });

  const probeBtn = $("btnV41ZoteroProbe");
  if (probeBtn) probeBtn.addEventListener("click", probeZoteroLocal);

  const zPrevBtn = $("btnV41ZoteroPreview");
  if (zPrevBtn) zPrevBtn.addEventListener("click", previewZotero);

  const fInput = $("v41BibFileInput");
  if (fInput) {
    fInput.addEventListener("change", () => {
      const file = fInput.files && fInput.files[0];
      if (!file) return;
      _bibFileName = file.name || "";
      autoSuggestNewProjectName();
      const reader = new FileReader();
      reader.onload = () => {
        _bibFileText = String(reader.result || "");
        const paste = $("v41BibPasteInput");
        if (paste) paste.value = _bibFileText.slice(0, 6000) + (_bibFileText.length > 6000 ? "\n...(已完整读取，仅预览前 6000 字符)" : "");
        previewBibFile();
      };
      reader.readAsText(file, "utf-8");
    });
  }

  const fPrevBtn = $("btnV41BibFilePreview");
  if (fPrevBtn) fPrevBtn.addEventListener("click", previewBibFile);

  const doImportBtn = $("btnV41BibDoImport");
  if (doImportBtn) doImportBtn.addEventListener("click", executeImport);
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bindBibImportEvents);
} else {
  bindBibImportEvents();
}
