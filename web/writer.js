/* =========================================================
   DocuLab v4.1.0-beta.3 — Layer 4: Academic Writing Studio
   - Continuous multi-section flow (default) + single-section toggle
   - Strict Chinese 2-char first-line indent (<p> default)
   - Zero-overlap paper + bottom live footnotes tray
   - Local system font & size/line-height (synced to .docx)
   - Cross-manuscript citation badges & uncited-only filter
   - Academic Phrasebank (表达语料库) + Chapter Distribution Board
   - 1-second source trace, verbatim quote verify, glossary AI assist
   ========================================================= */
(function () {
  "use strict";

  const PHRASE_CAT_LABELS = {
    intro: "引言与立意",
    review: "文献评述",
    analysis: "史料分析",
    transition: "转折与限定",
    conclusion: "结论与延伸",
  };

  const wState = {
    initialized: false,
    projectId: null,
    manuscripts: [],
    currentMs: null,
    currentSectionId: null,
    viewMode: "continuous", // "continuous" | "single"
    boardOpen: false,
    materials: { annotations: [], notes: [], excerpts: [], bibliography: [] },
    phrases: [],
    phraseCategory: "",
    systemFonts: null,
    activeRepoTab: "materials",
    repoKindFilter: "all",
    repoProjectScope: "__CURRENT__",
    allProjects: [],
    expandedRepoGroups: new Set(),
    repoGroupsInitialized: false,
    repoQuery: "",
    uncitedOnly: false,
    saveTimer: null,
    dirtySectionIds: new Set(),
    lastRange: null,
    history: [],
    historyIdx: -1,
    historyTimer: null,
    isApplyingHistory: false,
    focusMode: false,
    outlineCollapsed: false,
    repoCollapsed: false,
    zoomPct: 100,
    metaOpen: false,
    typoOpen: false,
    editingFnId: null,
    editingFnSources: [],
    traceFnId: null,
    traceMeta: null,
    traceSources: [],
    traceActiveIdx: 0,
    tracePdfDoc: null,
    tracePdfPage: 1,
    tracePdfNumPages: 1,
    aiSelectedRange: null,
    aiLastResult: "",
  };

  function $(id) {
    return document.getElementById(id);
  }

  function escHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderMarkdownItalicsHtml(text) {
    const safe = escHtml(text || "");
    return safe.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  }

  async function apiReq(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
    return data;
  }

  function notify(msg) {
    if (typeof window.showToast === "function") {
      window.showToast(msg);
    } else {
      console.log("[DocuLabWriter]", msg);
    }
  }

  function setSaveBadge(stateClass, text) {
    const el = $("writerSaveBadge");
    if (!el) return;
    el.className = "writer-save-badge" + (stateClass ? ` ${stateClass}` : "");
    el.textContent = text;
  }

  function genFnId() {
    return "fn_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 7);
  }

  function getActiveCanvas() {
    const container = $("writerSectionsContainer");
    if (!container) return null;
    if (wState.currentSectionId) {
      const target = container.querySelector(`.writer-canvas[data-sec-id="${CSS.escape(wState.currentSectionId)}"]`);
      if (target) return target;
    }
    return container.querySelector(".writer-canvas");
  }

  // ---------------- Selection & Caret Tracking ----------------
  function _resolveCanvasForRange(range, container) {
    if (!range || !container) return null;
    const anc = range.commonAncestorContainer;
    if (!anc || !anc.isConnected) return null;
    const node = anc.nodeType === 1 ? anc : anc.parentElement;
    const cvs = node && node.closest ? node.closest(".writer-canvas") : null;
    if (!cvs || !cvs.isConnected || !container.contains(cvs)) return null;
    if (!cvs.contains(range.startContainer) || !cvs.contains(range.endContainer)) return null;
    return cvs;
  }

  function getTargetCanvasForInsert() {
    const container = $("writerSectionsContainer");
    return _resolveCanvasForRange(wState.lastRange, container) || getActiveCanvas();
  }

  function canvasHasRealContent(canvas) {
    if (!canvas) return false;
    const clone = canvas.cloneNode(true);
    clone.querySelectorAll(".fn-ref").forEach((el) => el.remove());
    if (clone.querySelector(".writer-acad-block")) return true;
    const txt = (clone.textContent || "").replace(/[\u200B-\u200D\uFEFF\u00A0]/g, "").trim();
    return txt.length > 0;
  }

  // ---------------- Editor Undo / Redo Snapshot Stack ----------------
  function _captureEditorSnapshot() {
    if (!wState.currentMs) return null;
    const container = $("writerSectionsContainer");
    const liveHtmlMap = {};
    if (container) {
      container.querySelectorAll(".writer-canvas").forEach((cvs) => {
        if (cvs.dataset.secId) liveHtmlMap[cvs.dataset.secId] = cvs.innerHTML;
      });
    }
    const sections = (wState.currentMs.sections || []).map((s) => ({
      id: s.id,
      content_html: liveHtmlMap[s.id] !== undefined ? liveHtmlMap[s.id] : (s.content_html || ""),
    }));
    let footnotesCopy = {};
    try { footnotesCopy = JSON.parse(JSON.stringify(wState.currentMs.footnotes || {})); } catch (_) {}
    return {
      sections,
      footnotes: footnotesCopy,
      currentSectionId: wState.currentSectionId || null,
      sig: JSON.stringify(sections) + "|" + JSON.stringify(footnotesCopy),
    };
  }

  function updateUndoRedoButtons() {
    const uBtn = $("btnWriterUndo");
    const rBtn = $("btnWriterRedo");
    if (uBtn) uBtn.disabled = wState.historyIdx <= 0;
    if (rBtn) rBtn.disabled = wState.historyIdx < 0 || wState.historyIdx >= wState.history.length - 1;
  }

  function resetHistoryBaseline() {
    if (wState.historyTimer) {
      clearTimeout(wState.historyTimer);
      wState.historyTimer = null;
    }
    const snap = _captureEditorSnapshot();
    wState.history = snap ? [snap] : [];
    wState.historyIdx = snap ? 0 : -1;
    updateUndoRedoButtons();
  }

  function pushHistorySnapshot() {
    if (wState.isApplyingHistory || !wState.currentMs) return;
    const snap = _captureEditorSnapshot();
    if (!snap) return;
    const cur = wState.history[wState.historyIdx];
    if (cur && cur.sig === snap.sig) return;
    if (wState.historyIdx < wState.history.length - 1) {
      wState.history = wState.history.slice(0, wState.historyIdx + 1);
    }
    wState.history.push(snap);
    if (wState.history.length > 60) {
      wState.history.shift();
    }
    wState.historyIdx = wState.history.length - 1;
    updateUndoRedoButtons();
  }

  function scheduleHistorySnapshot() {
    if (wState.isApplyingHistory) return;
    if (wState.historyTimer) clearTimeout(wState.historyTimer);
    wState.historyTimer = setTimeout(() => {
      wState.historyTimer = null;
      pushHistorySnapshot();
    }, 500);
  }

  function _applyHistorySnapshot(snap) {
    if (!snap || !wState.currentMs) return;
    wState.isApplyingHistory = true;
    try {
      const htmlById = {};
      (snap.sections || []).forEach((s) => { htmlById[s.id] = s.content_html; });
      (wState.currentMs.sections || []).forEach((s) => {
        if (htmlById[s.id] !== undefined) {
          s.content_html = htmlById[s.id];
          wState.dirtySectionIds.add(s.id);
        }
      });
      wState.currentMs.footnotes = JSON.parse(JSON.stringify(snap.footnotes || {}));
      if (snap.currentSectionId) wState.currentSectionId = snap.currentSectionId;
      renderEditor();
      updateUndoRedoButtons();
      flushSave(true);
    } finally {
      wState.isApplyingHistory = false;
    }
  }

  function performUndo() {
    if (wState.boardOpen) return;
    if (wState.historyTimer) {
      clearTimeout(wState.historyTimer);
      wState.historyTimer = null;
      pushHistorySnapshot();
    }
    if (wState.historyIdx <= 0) {
      notify("已撤销到最早状态");
      return;
    }
    wState.historyIdx -= 1;
    _applyHistorySnapshot(wState.history[wState.historyIdx]);
    notify("已撤销上一步操作");
  }

  function performRedo() {
    if (wState.boardOpen) return;
    if (wState.historyIdx < 0 || wState.historyIdx >= wState.history.length - 1) {
      notify("已是最新状态");
      return;
    }
    wState.historyIdx += 1;
    _applyHistorySnapshot(wState.history[wState.historyIdx]);
    notify("已重做");
  }

  function syncBlockStyleSelect() {
    const selEl = $("writerBlockStyle");
    if (!selEl) return;
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0) return;
    const anc = sel.getRangeAt(0).commonAncestorContainer;
    const el = anc && (anc.nodeType === 1 ? anc : anc.parentElement);
    if (!el || !el.closest || !el.closest(".writer-canvas")) return;
    const blk = el.closest("h2, h3, blockquote, p");
    const tag = blk ? blk.tagName.toUpperCase() : "P";
    if (["P", "H2", "H3", "BLOCKQUOTE"].includes(tag)) {
      selEl.value = tag;
    } else {
      selEl.value = "P";
    }
  }

  function saveCurrentSelection() {
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0) return;
    const range = sel.getRangeAt(0);
    const container = $("writerSectionsContainer");
    const canvas = _resolveCanvasForRange(range, container);
    if (!canvas) return;
    wState.lastRange = range.cloneRange();
    if (canvas.dataset.secId && canvas.dataset.secId !== wState.currentSectionId) {
      wState.currentSectionId = canvas.dataset.secId;
      highlightOutlineActive();
    }
    syncBlockStyleSelect();
  }

  function restoreOrEndSelection() {
    const container = $("writerSectionsContainer");
    if (!container) return null;
    const sel = window.getSelection();
    if (!sel) return null;
    const savedCvs = _resolveCanvasForRange(wState.lastRange, container);
    if (savedCvs) {
      savedCvs.focus();
      if (savedCvs.dataset.secId && savedCvs.dataset.secId !== wState.currentSectionId) {
        wState.currentSectionId = savedCvs.dataset.secId;
        highlightOutlineActive();
      }
      sel.removeAllRanges();
      sel.addRange(wState.lastRange);
      return wState.lastRange;
    }
    wState.lastRange = null;
    const canvas = getActiveCanvas();
    if (!canvas) return null;
    canvas.focus();
    // Ensure insertion lands inside a <p> so first-line 2-char indent applies cleanly
    let targetP = canvas.querySelector("p:last-of-type");
    if (!targetP) {
      targetP = document.createElement("p");
      canvas.appendChild(targetP);
    }
    const range = document.createRange();
    if (targetP.childNodes.length === 1 && targetP.firstChild && targetP.firstChild.nodeName === "BR") {
      range.setStart(targetP, 0);
      range.collapse(true);
    } else {
      range.selectNodeContents(targetP);
      range.collapse(false);
    }
    sel.removeAllRanges();
    sel.addRange(range);
    wState.lastRange = range.cloneRange();
    return range;
  }

  // ---------------- Local Fonts & Typography ----------------
  async function loadSystemFontsOnce() {
    if (wState.systemFonts) return;
    try {
      const data = await apiReq("/api/system/fonts");
      wState.systemFonts = data;
      populateFontSelects();
    } catch (e) {
      console.warn("loadSystemFonts failed:", e);
    }
  }

  function populateFontSelects() {
    const fonts = wState.systemFonts || { cjk_fonts: [], latin_fonts: [] };
    const cnSel = $("writerFontCn");
    const enSel = $("writerFontEn");

    if (cnSel) {
      const cur = (wState.currentMs && wState.currentMs.typography && wState.currentMs.typography.font_cn) || "";
      cnSel.innerHTML = '<option value="">模板默认中文字体</option>';
      (fonts.cjk_fonts || []).forEach((fn) => {
        const opt = document.createElement("option");
        opt.value = fn;
        opt.textContent = fn;
        cnSel.appendChild(opt);
      });
      if (cur && !Array.from(cnSel.options).some((o) => o.value === cur)) {
        const opt = document.createElement("option");
        opt.value = cur;
        opt.textContent = cur;
        cnSel.appendChild(opt);
      }
      cnSel.value = cur;
    }

    if (enSel) {
      const cur = (wState.currentMs && wState.currentMs.typography && wState.currentMs.typography.font_en) || "";
      enSel.innerHTML = '<option value="">模板默认西文字体</option>';
      (fonts.latin_fonts || []).forEach((fn) => {
        const opt = document.createElement("option");
        opt.value = fn;
        opt.textContent = fn;
        enSel.appendChild(opt);
      });
      if (cur && !Array.from(enSel.options).some((o) => o.value === cur)) {
        const opt = document.createElement("option");
        opt.value = cur;
        opt.textContent = cur;
        enSel.appendChild(opt);
      }
      enSel.value = cur;
    }
  }

  function applyTypographyToAllCanvases() {
    const ms = wState.currentMs;
    if (!ms) return;
    const t = ms.typography || {};
    const parts = [];
    if (t.font_en) parts.push(`"${t.font_en.replace(/"/g, "")}"`);
    if (t.font_cn) parts.push(`"${t.font_cn.replace(/"/g, "")}"`);
    parts.push('"Songti SC"', '"SimSun"', '"Times New Roman"', "Georgia", "serif");
    const fontFamily = parts.join(", ");
    const pt = Number(t.font_size_pt) || 12;
    const basePx = `${Math.round(pt * (16 / 12) * 10) / 10}px`;
    const zoomPct = Math.max(85, Math.min(300, Number(wState.zoomPct) || 100));
    const pageScale = zoomPct / 100;
    const fontSize = `${Math.round(pt * (16 / 12) * pageScale * 10) / 10}px`;
    const lineHeight = String(Number(t.line_height) || 1.85);
    const noIndent = t.first_line_indent === false;

    const paperEl = $("writerPaper");
    if (paperEl) {
      paperEl.style.setProperty("--writer-base-size", basePx);
      paperEl.style.setProperty("--writer-page-scale", String(pageScale));
    }

    document.querySelectorAll("#writerSectionsContainer .writer-canvas").forEach((canvas) => {
      canvas.style.fontFamily = fontFamily;
      canvas.style.fontSize = fontSize;
      canvas.style.lineHeight = lineHeight;
      canvas.classList.toggle("no-indent", noIndent);
    });

    if ($("writerFontCn")) $("writerFontCn").value = t.font_cn || "";
    if ($("writerFontEn")) $("writerFontEn").value = t.font_en || "";
    if ($("writerFontSize")) $("writerFontSize").value = String(pt);
    if ($("writerLineHeight")) $("writerLineHeight").value = lineHeight;
    if ($("writerAutoIbid")) $("writerAutoIbid").checked = t.auto_ibid !== false;
    if ($("writerFirstIndent")) $("writerFirstIndent").checked = t.first_line_indent !== false;
  }

  async function onTypographyChanged() {
    if (!wState.currentMs) return;
    const typo = {
      font_cn: $("writerFontCn") ? $("writerFontCn").value : "",
      font_en: $("writerFontEn") ? $("writerFontEn").value : "",
      font_size_pt: $("writerFontSize") ? Number($("writerFontSize").value) : 12,
      line_height: $("writerLineHeight") ? Number($("writerLineHeight").value) : 1.85,
      auto_ibid: $("writerAutoIbid") ? $("writerAutoIbid").checked : true,
      first_line_indent: $("writerFirstIndent") ? $("writerFirstIndent").checked : true,
    };
    wState.currentMs.typography = typo;
    applyTypographyToAllCanvases();
    await saveManuscriptMeta({ typography: typo });
  }

  // ---------------- Rendering ----------------
  function renderManuscriptSelect() {
    const sel = $("writerMsSelect");
    if (!sel) return;
    sel.innerHTML = "";
    if (!wState.manuscripts.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "（尚无论文草稿，点击新建）";
      sel.appendChild(opt);
      return;
    }
    wState.manuscripts.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.id;
      opt.textContent = `${m.title} (${m.total_words || 0}字)`;
      if (wState.currentMs && wState.currentMs.id === m.id) opt.selected = true;
      sel.appendChild(opt);
    });
  }

  function highlightOutlineActive() {
    document.querySelectorAll("#writerSectionList .writer-sec-item").forEach((el) => {
      el.classList.toggle("active", el.dataset.secId === wState.currentSectionId);
    });
  }

  function renderOutline() {
    const list = $("writerSectionList");
    const statsEl = $("writerTotalStats");
    if (!list) return;
    list.innerHTML = "";

    const ms = wState.currentMs;
    if (!ms || !ms.sections || !ms.sections.length) {
      list.innerHTML = '<div class="writer-empty-state">暂无章节，点击上方「+ 章节」开始。</div>';
      if (statsEl) statsEl.textContent = "0 字 · 0 脚注";
      return;
    }

    ms.sections.forEach((sec, idx) => {
      const row = document.createElement("div");
      row.className = "writer-sec-item" + (sec.id === wState.currentSectionId ? " active" : "");
      row.dataset.secId = sec.id;

      const dot = document.createElement("span");
      dot.className = `writer-sec-dot status-${sec.status || "draft"}`;
      row.appendChild(dot);

      const titleSpan = document.createElement("span");
      titleSpan.className = "writer-sec-title";
      titleSpan.textContent = sec.title || "未命名章节";
      titleSpan.title = sec.title || "";
      row.appendChild(titleSpan);

      const wcSpan = document.createElement("span");
      wcSpan.className = "writer-sec-wc";
      wcSpan.textContent = `${sec.word_count || 0}`;
      row.appendChild(wcSpan);

      const acts = document.createElement("span");
      acts.className = "writer-sec-actions";

      if (idx > 0) {
        const upBtn = document.createElement("button");
        upBtn.type = "button";
        upBtn.className = "writer-mini-btn";
        upBtn.textContent = "↑";
        upBtn.title = "上移章节";
        upBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          moveSection(idx, idx - 1);
        });
        acts.appendChild(upBtn);
      }
      if (idx < ms.sections.length - 1) {
        const dnBtn = document.createElement("button");
        dnBtn.type = "button";
        dnBtn.className = "writer-mini-btn";
        dnBtn.textContent = "↓";
        dnBtn.title = "下移章节";
        dnBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          moveSection(idx, idx + 1);
        });
        acts.appendChild(dnBtn);
      }
      if (ms.sections.length > 1) {
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "writer-mini-btn danger";
        delBtn.textContent = "×";
        delBtn.title = "删除章节";
        delBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          deleteSection(sec.id, sec.title);
        });
        acts.appendChild(delBtn);
      }
      row.appendChild(acts);

      row.addEventListener("click", () => selectSection(sec.id));
      list.appendChild(row);
    });

    if (statsEl) {
      const fnCount = (ms.rendered_footnotes || []).length;
      statsEl.textContent = `全篇 ${ms.total_words || 0} 字 · ${fnCount} 条脚注`;
    }
  }

  function renderMetadataFields() {
    const ms = wState.currentMs;
    if (!ms) return;
    if ($("writerMetaTitle")) $("writerMetaTitle").value = ms.title || "";
    if ($("writerMetaSubtitle")) $("writerMetaSubtitle").value = ms.subtitle || "";
    if ($("writerMetaAuthor")) $("writerMetaAuthor").value = ms.author || "";
    if ($("writerMetaKeywords")) $("writerMetaKeywords").value = ms.keywords || "";
    if ($("writerMetaAbstract")) $("writerMetaAbstract").value = ms.abstract || "";
    if ($("writerCiteStyle")) $("writerCiteStyle").value = ms.citation_style || "auto";
    if ($("writerDocxPreset")) $("writerDocxPreset").value = ms.docx_preset || "lishi_journal";
    populateFontSelects();
    applyTypographyToAllCanvases();
  }

  function syncInlineFootnoteNumbers() {
    const container = $("writerSectionsContainer");
    const ms = wState.currentMs;
    if (!container || !ms) return;
    const numMap = ms.footnote_numbers || {};
    let localFallback = 1;
    container.querySelectorAll(".fn-ref").forEach((span) => {
      const fid = span.getAttribute("data-fn-id");
      const n = numMap[fid] || localFallback++;
      span.textContent = `[${n}]`;
      span.setAttribute("contenteditable", "false");
      span.title = "点击溯源查看原件扫描图与原文对照";
    });
  }

  function renderFootnotesTray() {
    const tray = $("writerFootnotesTray");
    const list = $("writerFootnotesList");
    const titleEl = $("writerFootnotesTrayTitle");
    if (!tray || !list) return;
    const ms = wState.currentMs;
    if (!ms) {
      tray.classList.add("hidden");
      return;
    }

    const allFns = ms.rendered_footnotes || [];
    const displayFns = wState.viewMode === "single" && wState.currentSectionId
      ? allFns.filter((f) => f.section_id === wState.currentSectionId)
      : allFns;

    if (!displayFns.length) {
      tray.classList.add("hidden");
      list.innerHTML = "";
      return;
    }

    if (titleEl) {
      titleEl.textContent = wState.viewMode === "single"
        ? "本节活体脚注预览（导出 Word 时自动生成页底真脚注）"
        : `全篇活体脚注预览（共 ${displayFns.length} 条 · 导出 Word 时自动生成页底真脚注）`;
    }

    tray.classList.remove("hidden");
    list.innerHTML = "";
    displayFns.forEach((fn) => {
      const item = document.createElement("div");
      item.className = "writer-fn-item";

      const num = document.createElement("span");
      num.className = "writer-fn-num";
      num.textContent = `[${fn.number}]`;
      item.appendChild(num);

      const text = document.createElement("div");
      text.className = "writer-fn-text";
      let badgeHtml = "";
      if (fn.cite_form === "ibid") badgeHtml = '<span class="writer-fn-tag">同前引</span>';
      else if (fn.cite_form === "short") badgeHtml = '<span class="writer-fn-tag">简写</span>';
      text.innerHTML = renderMarkdownItalicsHtml(fn.formatted_text || "") + badgeHtml;
      item.appendChild(text);

      const ops = document.createElement("div");
      ops.className = "writer-fn-ops";

      if (fn.doc_id) {
        const traceBtn = document.createElement("button");
        traceBtn.type = "button";
        traceBtn.className = "writer-mini-btn";
        traceBtn.textContent = "溯源";
        traceBtn.title = "查看原件扫描图与双语原文";
        traceBtn.addEventListener("click", () => openSourceTraceModal(fn.id));
        ops.appendChild(traceBtn);
      }

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "writer-mini-btn";
      editBtn.textContent = "编辑";
      editBtn.addEventListener("click", () => openFootnoteModal(fn.id));
      ops.appendChild(editBtn);

      const rmBtn = document.createElement("button");
      rmBtn.type = "button";
      rmBtn.className = "writer-mini-btn danger";
      rmBtn.textContent = "移除";
      rmBtn.addEventListener("click", () => removeFootnoteFromEditor(fn.id));
      ops.appendChild(rmBtn);

      item.appendChild(ops);
      list.appendChild(item);
    });
  }

  function renderDistributionBoard() {
    const board = $("writerBoardView");
    const ms = wState.currentMs;
    if (!board || !ms) return;
    const sections = ms.sections || [];
    const fns = ms.rendered_footnotes || [];
    const totalWords = Math.max(1, ms.total_words || 0);
    const uniqueDocs = new Set(fns.map((f) => f.doc_id).filter(Boolean));
    const colors = ["#2266cc", "#129468", "#d9822b", "#7c5cbf", "#c44569", "#2e86ab"];

    const segBars = sections
      .map((s, idx) => {
        const pct = Math.max(3, Math.round(((s.word_count || 0) / totalWords) * 100));
        return `<div class="writer-board-seg" style="width:${pct}%;background:${colors[idx % colors.length]}" title="${escHtml(s.title)}：${s.word_count || 0} 字"></div>`;
      })
      .join("");

    const zeroFnSecs = sections.filter((s) => !fns.some((f) => f.section_id === s.id));
    const docCounts = {};
    fns.forEach((f) => {
      if (!f.doc_id) return;
      const key = f.doc_title || f.doc_id;
      docCounts[key] = (docCounts[key] || 0) + 1;
    });
    const topDocs = Object.entries(docCounts)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3);

    board.innerHTML = `
      <div class="writer-board-summary">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
          <strong style="font-size:14px;color:var(--text-main);">章节—史料分布看板 · ${escHtml(ms.title)}</strong>
          <span style="font-size:12.5px;color:var(--text-sub);">全篇 ${ms.total_words || 0} 字 · ${sections.length} 个章节 · ${fns.length} 条脚注 · 涉及 ${uniqueDocs.size} 种独立文献</span>
        </div>
        <div class="writer-board-bar">${segBars}</div>
      </div>
      <div class="writer-board-cols" id="writerBoardCols"></div>
      <div class="writer-board-alerts">
        <div><strong>结构提示：</strong>${
          zeroFnSecs.length
            ? `尚无史料脚注支撑的章节（${zeroFnSecs.length} 个）：${zeroFnSecs.map((s) => `「${escHtml(s.title)}」`).join("、")}`
            : "所有章节均已有史料脚注支撑。"
        }</div>
        <div><strong>高频引用文献 Top 3：</strong>${
          topDocs.length
            ? topDocs.map(([t, c]) => `《${escHtml(t)}》（${c}次）`).join(" · ")
            : "暂无关联书库文献的引用记录。"
        }</div>
      </div>
    `;

    const colsEl = $("writerBoardCols");
    if (!colsEl) return;
    sections.forEach((sec) => {
      const secFns = fns.filter((f) => f.section_id === sec.id);
      const wc = sec.word_count || 0;
      const density = wc > 0 ? ((secFns.length / wc) * 1000).toFixed(1) : "0.0";

      const col = document.createElement("div");
      col.className = "writer-board-col";

      const head = document.createElement("div");
      head.className = "writer-board-col-head";
      head.innerHTML = `
        <span class="writer-board-col-title"><span class="writer-sec-dot status-${escHtml(sec.status || "draft")}" style="display:inline-block;margin-right:6px;"></span>${escHtml(sec.title || "未命名章节")}</span>
      `;
      head.title = "点击切回纸面编辑此章节";
      head.addEventListener("click", () => {
        wState.boardOpen = false;
        $("btnWriterBoardToggle")?.classList.remove("active");
        wState.currentSectionId = sec.id;
        renderEditor();
        scrollToSection(sec.id);
      });
      col.appendChild(head);

      const meta = document.createElement("div");
      meta.className = "writer-board-col-meta";
      meta.textContent = `${wc} 字 · ${secFns.length} 条脚注 · 密度 ${density} 注/千字`;
      col.appendChild(meta);

      if (!secFns.length) {
        const emp = document.createElement("div");
        emp.style.cssText = "font-size:12px;color:var(--text-muted);padding:10px 4px;";
        emp.textContent = "本节暂无挂载脚注";
        col.appendChild(emp);
      } else {
        secFns.forEach((f) => {
          const pill = document.createElement("div");
          pill.className = "writer-board-cite-pill";
          pill.innerHTML = `<strong>[${f.number}]</strong> ${renderMarkdownItalicsHtml(f.formatted_text || f.doc_title || "")}`;
          pill.title = "点击打开 1 秒原件溯源核对";
          pill.addEventListener("click", () => openSourceTraceModal(f.id));
          col.appendChild(pill);
        });
      }
      colsEl.appendChild(col);
    });
  }

  function renderEditor() {
    const emptyBox = $("writerNoMsState");
    const paper = $("writerPaper");
    const board = $("writerBoardView");
    const container = $("writerSectionsContainer");
    const ms = wState.currentMs;

    if (!ms) {
      emptyBox?.classList.remove("hidden");
      paper?.classList.add("hidden");
      board?.classList.add("hidden");
      return;
    }
    emptyBox?.classList.add("hidden");

    if (wState.boardOpen) {
      paper?.classList.add("hidden");
      board?.classList.remove("hidden");
      renderDistributionBoard();
      return;
    }

    board?.classList.add("hidden");
    paper?.classList.remove("hidden");
    paper?.classList.toggle("single-mode", wState.viewMode === "single");

    const sections = ms.sections || [];
    if (!sections.length || !container) return;
    if (!sections.some((s) => s.id === wState.currentSectionId)) {
      wState.currentSectionId = sections[0].id;
    }

    const toRender = wState.viewMode === "single"
      ? sections.filter((s) => s.id === wState.currentSectionId)
      : sections;

    wState.lastRange = null;
    container.innerHTML = "";
    toRender.forEach((sec) => {
      const blk = document.createElement("div");
      blk.className = "writer-sec-block";
      blk.dataset.secId = sec.id;

      const hdr = document.createElement("div");
      hdr.className = "writer-sec-header-row";

      const titleInp = document.createElement("input");
      titleInp.type = "text";
      titleInp.className = "writer-sec-title-input";
      titleInp.value = sec.title || "";
      titleInp.placeholder = "输入本节标题…";
      titleInp.addEventListener("focus", () => {
        wState.currentSectionId = sec.id;
        highlightOutlineActive();
      });
      titleInp.addEventListener("input", () => scheduleAutosave(sec.id));
      hdr.appendChild(titleInp);

      const statusSel = document.createElement("select");
      statusSel.className = "writer-sec-status-select";
      statusSel.title = "本节写作状态";
      [
        ["outline", "提纲"],
        ["draft", "草稿"],
        ["review", "核校"],
        ["final", "定稿"],
      ].forEach(([val, lbl]) => {
        const o = document.createElement("option");
        o.value = val;
        o.textContent = lbl;
        if ((sec.status || "draft") === val) o.selected = true;
        statusSel.appendChild(o);
      });
      statusSel.addEventListener("change", () => scheduleAutosave(sec.id));
      hdr.appendChild(statusSel);
      blk.appendChild(hdr);

      const canvas = document.createElement("div");
      canvas.className = "writer-canvas";
      canvas.contentEditable = "true";
      canvas.spellcheck = false;
      canvas.dataset.secId = sec.id;
      const rawHtml = (sec.content_html || "").trim();
      canvas.innerHTML = rawHtml && rawHtml !== "<p></p>" ? rawHtml : "<p><br></p>";

      canvas.addEventListener("focus", () => {
        try { document.execCommand("defaultParagraphSeparator", false, "p"); } catch (_) {}
        if (wState.currentSectionId !== sec.id) {
          wState.currentSectionId = sec.id;
          highlightOutlineActive();
        }
      });
      canvas.addEventListener("input", () => { scheduleAutosave(sec.id); scheduleHistorySnapshot(); });
      canvas.addEventListener("keyup", saveCurrentSelection);
      canvas.addEventListener("mouseup", saveCurrentSelection);
      canvas.addEventListener("paste", (e) => {
        e.preventDefault();
        const plain = (e.clipboardData || window.clipboardData).getData("text/plain");
        document.execCommand("insertText", false, plain);
      });
      canvas.addEventListener("click", (e) => {
        const actBtn = e.target.closest(".writer-acad-act");
        if (actBtn) {
          e.preventDefault();
          e.stopPropagation();
          const blockEl = actBtn.closest(".writer-acad-block");
          if (!blockEl) return;
          const act = actBtn.getAttribute("data-acad-act");
          if (act === "edit") openEditAcademicBlock(blockEl, canvas);
          else if (act === "delete") deleteAcademicBlock(blockEl, canvas);
          return;
        }
        const fnEl = e.target.closest(".fn-ref");
        if (fnEl) {
          const fid = fnEl.getAttribute("data-fn-id");
          if (fid) openSourceTraceModal(fid);
        }
      });
      canvas.addEventListener("dblclick", (e) => {
        const blockEl = e.target.closest(".writer-acad-block");
        if (blockEl) {
          e.preventDefault();
          openEditAcademicBlock(blockEl, canvas);
        }
      });

      blk.appendChild(canvas);
      container.appendChild(blk);
    });

    applyTypographyToAllCanvases();
    syncInlineFootnoteNumbers();
    renumberAcademicBlocks();
    renderFootnotesTray();
  }

  function scrollToSection(secId) {
    const blk = document.querySelector(`#writerSectionsContainer .writer-sec-block[data-sec-id="${CSS.escape(secId)}"]`);
    if (blk) {
      blk.scrollIntoView({ behavior: "smooth", block: "start" });
      const cvs = blk.querySelector(".writer-canvas");
      if (cvs) cvs.focus();
    }
  }

  function _parsePageSortKey(pg) {
    const s = String(pg || "").trim();
    if (!s) return Number.MAX_SAFE_INTEGER;
    const m = s.match(/\d+/);
    if (m) return parseInt(m[0], 10);
    return Number.MAX_SAFE_INTEGER - 1;
  }

  function renderMaterials() {
    const list = $("writerRepoList");
    const countEl = $("writerRepoCount");
    const filterBar = $("writerRepoFilterBar");
    const phraseBar = $("writerPhraseBar");
    const subfilterBar = $("writerRepoSubfilter");
    if (!list) return;
    list.innerHTML = "";

    const tab = wState.activeRepoTab === "annotations" || wState.activeRepoTab === "notes"
      ? "materials"
      : wState.activeRepoTab;
    const isPhraseTab = tab === "phrases";
    const isMaterialsTab = tab === "materials";
    filterBar?.classList.toggle("hidden", isPhraseTab);
    phraseBar?.classList.toggle("hidden", !isPhraseTab);
    subfilterBar?.classList.toggle("hidden", !isMaterialsTab);

    if (isPhraseTab) {
      const items = wState.phrases || [];
      if (!items.length) {
        list.innerHTML =
          '<div class="writer-empty-state">暂无学术表达语料。<br/>可在「文献研读」划词点击「存为表达」，或点击上方「+ 新增」收藏地道句式。</div>';
        return;
      }
      items.forEach((p) => {
        const card = document.createElement("div");
        card.className = "writer-mat-card";

        const head = document.createElement("div");
        head.className = "writer-mat-head";
        const catSpan = document.createElement("span");
        catSpan.className = "writer-mat-doc";
        catSpan.textContent = PHRASE_CAT_LABELS[p.category] || p.category || "学术表达";
        head.appendChild(catSpan);

        const langBadge = document.createElement("span");
        langBadge.className = "writer-mat-page";
        const projLabel = p.project_id
          ? (wState.repoProjectScope === "__ALL__" && p.project_name ? p.project_name : "本项目")
          : "全局";
        langBadge.textContent = (p.lang === "en" ? "EN · " : "中 · ") + projLabel;
        head.appendChild(langBadge);
        card.appendChild(head);

        const qDiv = document.createElement("div");
        qDiv.className = "writer-mat-quote";
        qDiv.textContent = p.text || "";
        card.appendChild(qDiv);

        if (p.note) {
          const nDiv = document.createElement("div");
          nDiv.className = "writer-mat-comment";
          nDiv.textContent = `用法：${p.note}`;
          card.appendChild(nDiv);
        }

        const acts = document.createElement("div");
        acts.className = "writer-mat-actions";
        const btnIns = document.createElement("button");
        btnIns.type = "button";
        btnIns.className = "writer-mat-btn";
        btnIns.textContent = "插入正文（不挂脚注）";
        btnIns.addEventListener("click", () => insertPlainPhraseIntoEditor(p.text || ""));
        acts.appendChild(btnIns);

        const btnDel = document.createElement("button");
        btnDel.type = "button";
        btnDel.className = "writer-mat-btn";
        btnDel.textContent = "删除";
        btnDel.addEventListener("click", async () => {
          await apiReq(`/api/phrases/${encodeURIComponent(p.id)}`, { method: "DELETE" });
          await loadPhrases();
          notify("已删除语料");
        });
        acts.appendChild(btnDel);

        card.appendChild(acts);
        list.appendChild(card);
      });
      return;
    }

    const curMid = wState.currentMs ? wState.currentMs.id : "";
    const queryStr = (wState.repoQuery || "").trim();

    function appendUsageBadges(container, item) {
      const usages = item.cited_in || [];
      if (!usages.length) return;
      const curUsages = usages.filter((u) => u.manuscript_id === curMid);
      const otherUsages = usages.filter((u) => u.manuscript_id !== curMid);
      if (curUsages.length) {
        const p1 = document.createElement("span");
        p1.className = "writer-usage-pill in-current";
        p1.textContent = "本篇已用";
        p1.title = curUsages.map((u) => `本篇 · ${u.section_title}`).join("\n");
        container.appendChild(p1);
      }
      if (otherUsages.length) {
        const uniqueOtherMs = new Set(otherUsages.map((u) => u.manuscript_id));
        const p2 = document.createElement("span");
        p2.className = "writer-usage-pill in-other";
        p2.textContent = `他文已用 (${uniqueOtherMs.size}篇)`;
        p2.title = otherUsages.map((u) => `《${u.manuscript_title}》· ${u.section_title}`).join("\n");
        container.appendChild(p2);
      }
    }

    function appendFlatCard(item, cardKind) {
      const card = document.createElement("div");
      card.className = "writer-mat-card";

      const head = document.createElement("div");
      head.className = "writer-mat-head";
      const docEl = document.createElement("span");
      docEl.className = "writer-mat-doc";
      docEl.textContent = item.doc_title || "未命名文献";
      docEl.title = item.doc_title || "";
      head.appendChild(docEl);

      if (wState.repoProjectScope === "__ALL__" && item.project_name) {
        const pBadge = document.createElement("span");
        pBadge.className = "writer-proj-badge";
        pBadge.textContent = item.project_name;
        pBadge.title = `所属项目：${item.project_name}`;
        head.appendChild(pBadge);
      }
      if (item.page_number) {
        const pgEl = document.createElement("span");
        pgEl.className = "writer-mat-page";
        pgEl.textContent = `第 ${item.page_number} 页`;
        head.appendChild(pgEl);
      }
      card.appendChild(head);

      const usages = item.cited_in || [];
      if (usages.length) {
        const bRow = document.createElement("div");
        bRow.className = "writer-mat-badges";
        appendUsageBadges(bRow, item);
        card.appendChild(bRow);
      }

      let quoteText = "";
      if (cardKind === "excerpts") {
        quoteText = item.translation || item.ocr_text || "";
        const qDiv = document.createElement("div");
        qDiv.className = "writer-mat-quote";
        qDiv.textContent = quoteText;
        card.appendChild(qDiv);
      } else if (cardKind === "bibliography") {
        const citeDiv = document.createElement("div");
        citeDiv.className = "writer-mat-quote";
        citeDiv.innerHTML = renderMarkdownItalicsHtml(item.footnote_preview || item.doc_title);
        card.appendChild(citeDiv);
      }

      if (cardKind !== "bibliography" && item.footnote_preview) {
        const cite = document.createElement("div");
        cite.className = "writer-mat-cite";
        cite.innerHTML = renderMarkdownItalicsHtml(item.footnote_preview);
        card.appendChild(cite);
      }

      const acts = document.createElement("div");
      acts.className = "writer-mat-actions";

      if (cardKind !== "bibliography" && quoteText) {
        const btnInline = document.createElement("button");
        btnInline.type = "button";
        btnInline.className = "writer-mat-btn";
        btnInline.textContent = "行内引用 + 脚注";
        btnInline.addEventListener("click", () => insertMaterialIntoEditor(item, quoteText, "inline"));
        acts.appendChild(btnInline);

        const btnBlock = document.createElement("button");
        btnBlock.type = "button";
        btnBlock.className = "writer-mat-btn";
        btnBlock.textContent = "块级引文 + 脚注";
        btnBlock.addEventListener("click", () => insertMaterialIntoEditor(item, quoteText, "block"));
        acts.appendChild(btnBlock);
      }

      const btnFnOnly = document.createElement("button");
      btnFnOnly.type = "button";
      btnFnOnly.className = "writer-mat-btn";
      btnFnOnly.textContent = "仅插脚注";
      btnFnOnly.addEventListener("click", () => insertMaterialIntoEditor(item, "", "footnote_only"));
      acts.appendChild(btnFnOnly);

      card.appendChild(acts);
      list.appendChild(card);
    }

    if (tab === "bibliography") {
      const rawItems = wState.materials.bibliography || [];
      const items = wState.uncitedOnly ? rawItems.filter((it) => !it.cited_in_current) : rawItems;
      if (countEl) {
        countEl.textContent = wState.uncitedOnly
          ? `未引用 ${items.length} / ${rawItems.length}`
          : `共 ${rawItems.length} 条`;
      }
      if (!items.length) {
        list.innerHTML = wState.uncitedOnly && rawItems.length > 0
          ? '<div class="writer-empty-state">当前分类下的素材均已在本篇论文中引用。</div>'
          : '<div class="writer-empty-state">当前范围暂无书籍或论文书目（图片档案已自动过滤）。</div>';
        return;
      }
      items.forEach((item) => appendFlatCard(item, "bibliography"));
      return;
    }

    // Merged "标注批注与笔记" tab: group by book/article or image-archive folder
    const anns = (wState.materials.annotations || []).map((a) => ({ ...a, item_type: "annotation" }));
    const notes = (wState.materials.notes || []).map((n) => ({ ...n, item_type: "note" }));
    const allCombined = [...anns, ...notes];
    const kindFiltered = wState.repoKindFilter === "all"
      ? allCombined
      : allCombined.filter((it) => it.item_type === wState.repoKindFilter);
    const items = wState.uncitedOnly ? kindFiltered.filter((it) => !it.cited_in_current) : kindFiltered;

    if (countEl) {
      countEl.textContent = wState.uncitedOnly
        ? `未引用 ${items.length} / ${kindFiltered.length}`
        : `共 ${kindFiltered.length} 条`;
    }

    const searchExcerpts = queryStr
      ? (wState.materials.excerpts || []).filter((it) => !wState.uncitedOnly || !it.cited_in_current)
      : [];

    if (!items.length && !searchExcerpts.length) {
      if (wState.uncitedOnly && kindFiltered.length > 0) {
        list.innerHTML = '<div class="writer-empty-state">当前筛选下的标注与笔记均已在本篇论文中引用。</div>';
        return;
      }
      const emptyMsg = wState.repoKindFilter === "annotation"
        ? "当前项目暂无划词高亮或批注。<br/>可在「文献研读」中划词标注后，直接在此引用。"
        : wState.repoKindFilter === "note"
          ? "当前项目暂无个人笔记。<br/>在「文献研读」底栏写下的本页笔记会自动汇入此处。"
          : "当前项目暂无标注批注或个人笔记。<br/>可在「文献研读」中划词标注或写下本页笔记，自动按文献与图片档案文件夹归类汇入此处。";
      list.innerHTML = `<div class="writer-empty-state">${emptyMsg}</div>`;
      return;
    }

    // Group items: true image files inside custom_folder -> folder group; all others (PDF/books/articles/unfiled images) -> document group
    const groupMap = new Map();
    items.forEach((it) => {
      const isFolderGroup = it.group_type === "folder" || (it.is_image && (it.custom_folder || "").trim());
      const gKey = it.group_key || (isFolderGroup ? `folder::${it.custom_folder}` : `doc::${it.doc_id}`);
      const gTitle = it.group_title || (isFolderGroup ? it.custom_folder : (it.doc_title || "未命名文献"));
      if (!groupMap.has(gKey)) {
        groupMap.set(gKey, {
          key: gKey,
          type: isFolderGroup ? "folder" : "document",
          title: gTitle,
          projectName: it.project_name || "",
          items: [],
          uncitedCount: 0,
        });
      }
      const grp = groupMap.get(gKey);
      grp.items.push(it);
      if (!it.cited_in_current) grp.uncitedCount += 1;
    });

    const groups = Array.from(groupMap.values());
    groups.forEach((grp) => {
      grp.items.sort((a, b) => {
        const pa = _parsePageSortKey(a.page_number);
        const pb = _parsePageSortKey(b.page_number);
        if (pa !== pb) return pa - pb;
        return String(a.filename || a.doc_title || "").localeCompare(String(b.filename || b.doc_title || ""), "zh-CN");
      });
    });

    // Default: expand first group on initial load; expand all matching groups while searching
    if (!wState.repoGroupsInitialized && groups.length > 0) {
      wState.expandedRepoGroups.add(groups[0].key);
      wState.repoGroupsInitialized = true;
    }

    groups.forEach((grp) => {
      const isExpanded = Boolean(queryStr) || wState.expandedRepoGroups.has(grp.key);
      const grpEl = document.createElement("div");
      grpEl.className = "writer-mat-group" + (isExpanded ? " expanded" : "");

      const headBtn = document.createElement("button");
      headBtn.type = "button";
      headBtn.className = "writer-mat-group-head";
      headBtn.setAttribute("aria-expanded", isExpanded ? "true" : "false");

      const chev = document.createElement("span");
      chev.className = "writer-mat-group-chev";
      chev.textContent = isExpanded ? "▾" : "▸";
      headBtn.appendChild(chev);

      const icon = document.createElement("span");
      icon.className = "writer-mat-group-icon";
      icon.textContent = grp.type === "folder" ? "📁" : "📖";
      icon.title = grp.type === "folder" ? "图片档案文件夹" : "文献 / 书目";
      headBtn.appendChild(icon);

      const titleSpan = document.createElement("span");
      titleSpan.className = "writer-mat-group-title";
      titleSpan.textContent = grp.title;
      titleSpan.title = grp.projectName && wState.repoProjectScope === "__ALL__"
        ? `[${grp.projectName}] ${grp.title}`
        : grp.title;
      headBtn.appendChild(titleSpan);

      if (wState.repoProjectScope === "__ALL__" && grp.projectName) {
        const pBadge = document.createElement("span");
        pBadge.className = "writer-proj-badge";
        pBadge.textContent = grp.projectName;
        pBadge.title = `所属项目：${grp.projectName}`;
        headBtn.appendChild(pBadge);
      }

      const statSpan = document.createElement("span");
      statSpan.className = "writer-mat-group-stat";
      if (wState.uncitedOnly) {
        statSpan.textContent = `${grp.items.length} 条`;
      } else if (grp.uncitedCount < grp.items.length) {
        statSpan.textContent = `未用 ${grp.uncitedCount} / ${grp.items.length}`;
      } else {
        statSpan.textContent = `共 ${grp.items.length} 条`;
      }
      headBtn.appendChild(statSpan);

      const bodyEl = document.createElement("div");
      bodyEl.className = "writer-mat-group-body" + (isExpanded ? "" : " hidden");

      headBtn.addEventListener("click", () => {
        const nowOpen = bodyEl.classList.toggle("hidden") === false;
        grpEl.classList.toggle("expanded", nowOpen);
        chev.textContent = nowOpen ? "▾" : "▸";
        headBtn.setAttribute("aria-expanded", nowOpen ? "true" : "false");
        if (nowOpen) wState.expandedRepoGroups.add(grp.key);
        else wState.expandedRepoGroups.delete(grp.key);
      });

      const BATCH_SIZE = 40;
      const renderItemRow = (item) => {
        const isAnn = item.item_type === "annotation";
        const row = document.createElement("div");
        row.className = "writer-mat-item " + (isAnn ? "is-annotation" : "is-note");
        row.tabIndex = 0;

        // Compact single-line muted metadata (no chunky pills, hide meaningless page 1 on image archives)
        const meta = document.createElement("div");
        meta.className = "writer-mat-item-meta";

        const metaParts = [];
        if (grp.type === "folder") {
          const rawFname = String(item.filename || item.doc_title || "").replace(/\\/g, "/").trim();
          const base = rawFname.includes("/") ? rawFname.split("/").filter(Boolean).pop() : rawFname;
          const cleanName = base ? base.replace(/\.(?:jpe?g|png|webp|gif|bmp|tiff?)$/i, "") : "";
          if (cleanName) {
            const fileSpan = document.createElement("span");
            fileSpan.className = "writer-mat-file-lite";
            fileSpan.textContent = cleanName;
            fileSpan.title = rawFname;
            meta.appendChild(fileSpan);
          }
          if (item.page_number && Number(item.page_number) > 1) {
            metaParts.push(`p.${item.page_number}`);
          }
        } else {
          if (item.page_number) metaParts.push(`p.${item.page_number}`);
        }
        metaParts.push(isAnn ? "批注" : "笔记");

        const infoSpan = document.createElement("span");
        infoSpan.className = "writer-mat-meta-lite";
        infoSpan.textContent = metaParts.join(" · ");
        meta.appendChild(infoSpan);

        const usageWrap = document.createElement("span");
        usageWrap.className = "writer-mat-usage-lite";
        appendUsageBadges(usageWrap, item);
        if (usageWrap.childNodes.length) meta.appendChild(usageWrap);

        row.appendChild(meta);

        let quoteText = "";
        const contentWrap = document.createElement("div");
        contentWrap.className = "writer-mat-content-click";
        contentWrap.title = "点击展开 / 收起全文与脚注预览";

        if (isAnn) {
          quoteText = item.anchor_text || "";
          if (quoteText) {
            const qDiv = document.createElement("div");
            qDiv.className = "writer-mat-quote";
            qDiv.textContent = quoteText;
            contentWrap.appendChild(qDiv);
          }
          if (item.comment) {
            const cDiv = document.createElement("div");
            cDiv.className = "writer-mat-comment";
            cDiv.textContent = item.comment;
            contentWrap.appendChild(cDiv);
            if (!quoteText) quoteText = item.comment;
          }
        } else {
          quoteText = item.note || "";
          if (quoteText) {
            const qDiv = document.createElement("div");
            qDiv.className = "writer-mat-quote";
            qDiv.textContent = quoteText;
            contentWrap.appendChild(qDiv);
          }
        }

        contentWrap.addEventListener("click", () => {
          row.classList.toggle("is-expanded");
        });
        row.appendChild(contentWrap);

        if (item.footnote_preview) {
          const cite = document.createElement("div");
          cite.className = "writer-mat-cite";
          cite.innerHTML = renderMarkdownItalicsHtml(item.footnote_preview);
          row.title = item.footnote_preview.replace(/\*/g, "");
          row.appendChild(cite);
        }

        const acts = document.createElement("div");
        acts.className = "writer-mat-actions";

        if (quoteText) {
          const btnInline = document.createElement("button");
          btnInline.type = "button";
          btnInline.className = "writer-mat-btn";
          btnInline.textContent = "行内引";
          btnInline.title = "插入行内引用并自动挂载脚注";
          btnInline.addEventListener("click", (e) => {
            e.stopPropagation();
            insertMaterialIntoEditor(item, quoteText, "inline");
          });
          acts.appendChild(btnInline);

          const btnBlock = document.createElement("button");
          btnBlock.type = "button";
          btnBlock.className = "writer-mat-btn";
          btnBlock.textContent = "块引";
          btnBlock.title = "插入独立块级引文并自动挂载脚注";
          btnBlock.addEventListener("click", (e) => {
            e.stopPropagation();
            insertMaterialIntoEditor(item, quoteText, "block");
          });
          acts.appendChild(btnBlock);
        }

        const btnFnOnly = document.createElement("button");
        btnFnOnly.type = "button";
        btnFnOnly.className = "writer-mat-btn";
        btnFnOnly.textContent = "仅脚注";
        btnFnOnly.title = "仅在光标处插入规范脚注";
        btnFnOnly.addEventListener("click", (e) => {
          e.stopPropagation();
          insertMaterialIntoEditor(item, "", "footnote_only");
        });
        acts.appendChild(btnFnOnly);

        row.appendChild(acts);
        return row;
      };

      let renderedCount = 0;
      const appendBatch = (moreBtn) => {
        if (moreBtn) moreBtn.remove();
        const slice = grp.items.slice(renderedCount, renderedCount + BATCH_SIZE);
        slice.forEach((it) => bodyEl.appendChild(renderItemRow(it)));
        renderedCount += slice.length;
        if (renderedCount < grp.items.length) {
          const rem = grp.items.length - renderedCount;
          const btnMore = document.createElement("button");
          btnMore.type = "button";
          btnMore.className = "writer-mat-load-more";
          btnMore.textContent = `展开更多（剩余 ${rem} 条）`;
          btnMore.addEventListener("click", () => appendBatch(btnMore));
          bodyEl.appendChild(btnMore);
        }
      };
      appendBatch(null);

      grpEl.appendChild(headBtn);
      grpEl.appendChild(bodyEl);
      list.appendChild(grpEl);
    });

    if (searchExcerpts.length) {
      const sep = document.createElement("div");
      sep.className = "writer-mat-comment";
      sep.style.margin = "10px 2px 6px";
      sep.style.fontWeight = "600";
      sep.textContent = `库内原文检索命中（${searchExcerpts.length} 页）`;
      list.appendChild(sep);
      searchExcerpts.forEach((item) => appendFlatCard(item, "excerpts"));
    }
  }
  // ---------------- Data Loading & Saving ----------------
  function getEffectiveRepoProjectId() {
    const sc = wState.repoProjectScope || "__CURRENT__";
    if (sc === "__ALL__") return "__ALL__";
    if (sc === "__CURRENT__") return wState.projectId || "__ALL__";
    return sc;
  }

  function renderProjectScopeSelect() {
    const sel = $("writerRepoProjectScope");
    if (!sel) return;
    const projects = Array.isArray(wState.allProjects) ? wState.allProjects : [];
    const curProj = projects.find((p) => p.id === wState.projectId);
    const curLabel = curProj ? `当前项目 · ${curProj.name}` : "当前项目";
    const prevVal = wState.repoProjectScope || "__CURRENT__";
    sel.innerHTML = "";

    const optCur = document.createElement("option");
    optCur.value = "__CURRENT__";
    optCur.textContent = curLabel;
    sel.appendChild(optCur);

    const optAll = document.createElement("option");
    optAll.value = "__ALL__";
    optAll.textContent = "全部项目（跨项目）";
    sel.appendChild(optAll);

    projects.forEach((p) => {
      if (!p || !p.id || p.id === wState.projectId) return;
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = p.name || p.id;
      sel.appendChild(opt);
    });

    const validVals = new Set(["__CURRENT__", "__ALL__", ...projects.map((p) => p.id)]);
    const nextVal = validVals.has(prevVal) ? prevVal : "__CURRENT__";
    wState.repoProjectScope = nextVal;
    sel.value = nextVal;
  }

  async function loadProjectScopeOptions() {
    try {
      const data = await apiReq("/api/projects");
      wState.allProjects = Array.isArray(data.projects) ? data.projects : (Array.isArray(data) ? data : []);
      renderProjectScopeSelect();
    } catch (e) {
      console.error("loadProjectScopeOptions error:", e);
    }
  }

  const LAST_MS_STORAGE_KEY = "doculab_last_manuscript_id";

  async function loadProjectManuscripts(projectId) {
    const nextPid = projectId || "";
    if (nextPid && wState.projectId !== nextPid) {
      wState.expandedRepoGroups.clear();
      wState.repoGroupsInitialized = false;
      wState.projectId = nextPid;
    }
    loadSystemFontsOnce();
    loadProjectScopeOptions();
    try {
      const data = await apiReq("/api/manuscripts?project_id=__ALL__");
      wState.manuscripts = data.manuscripts || [];
      if (wState.manuscripts.length) {
        const keepCur = wState.currentMs && wState.manuscripts.some((m) => m.id === wState.currentMs.id);
        const savedLastId = (() => {
          try { return localStorage.getItem(LAST_MS_STORAGE_KEY) || ""; } catch (_) { return ""; }
        })();
        const hasSaved = savedLastId && wState.manuscripts.some((m) => m.id === savedLastId);
        const targetId = keepCur
          ? wState.currentMs.id
          : (hasSaved ? savedLastId : wState.manuscripts[0].id);
        await openManuscript(targetId);
      } else {
        wState.currentMs = null;
        wState.currentSectionId = null;
        renderManuscriptSelect();
        renderOutline();
        renderEditor();
        await Promise.all([loadMaterials(), loadPhrases()]);
      }
    } catch (e) {
      notify("加载论文列表失败：" + e.message);
    }
  }

  async function openManuscript(manuscriptId) {
    if (!manuscriptId) return;
    await flushSave();
    wState.lastRange = null;
    try {
      const data = await apiReq(`/api/manuscripts/${encodeURIComponent(manuscriptId)}`);
      wState.currentMs = data.manuscript;
      if (wState.currentMs && wState.currentMs.id) {
        try { localStorage.setItem(LAST_MS_STORAGE_KEY, wState.currentMs.id); } catch (_) {}
      }
      if (wState.currentMs && wState.currentMs.sections && wState.currentMs.sections.length) {
        const keepSec = wState.currentMs.sections.some((s) => s.id === wState.currentSectionId);
        if (!keepSec) wState.currentSectionId = wState.currentMs.sections[0].id;
      } else {
        wState.currentSectionId = null;
      }
      renderManuscriptSelect();
      renderMetadataFields();
      renderOutline();
      renderEditor();
      resetHistoryBaseline();
      setSaveBadge("saved", "已同步");
      await Promise.all([loadMaterials(), loadPhrases()]);
    } catch (e) {
      notify("加载论文失败：" + e.message);
    }
  }

  async function loadMaterials() {
    const targetPid = getEffectiveRepoProjectId();
    if (!targetPid) return;
    const style = (wState.currentMs && wState.currentMs.citation_style) || "auto";
    const curMid = (wState.currentMs && wState.currentMs.id) || "";
    const q = wState.repoQuery || "";
    try {
      const data = await apiReq(
        `/api/projects/${encodeURIComponent(targetPid)}/materials?q=${encodeURIComponent(q)}&style=${encodeURIComponent(style)}&manuscript_id=${encodeURIComponent(curMid)}`
      );
      wState.materials = {
        annotations: data.annotations || [],
        notes: data.notes || [],
        excerpts: data.excerpts || [],
        bibliography: data.bibliography || [],
      };
      if (wState.activeRepoTab !== "phrases") renderMaterials();
    } catch (e) {
      console.error("loadMaterials error:", e);
    }
  }

  async function loadPhrases() {
    const pid = getEffectiveRepoProjectId();
    const cat = wState.phraseCategory || "";
    const q = wState.repoQuery || "";
    try {
      const data = await apiReq(
        `/api/phrases?project_id=${encodeURIComponent(pid)}&category=${encodeURIComponent(cat)}&q=${encodeURIComponent(q)}`
      );
      wState.phrases = data.phrases || [];
      if (wState.activeRepoTab === "phrases") renderMaterials();
    } catch (e) {
      console.error("loadPhrases error:", e);
    }
  }

  function scheduleAutosave(secId) {
    const sid = secId || wState.currentSectionId;
    if (sid) wState.dirtySectionIds.add(sid);
    setSaveBadge("saving", "待保存…");
    if (wState.saveTimer) clearTimeout(wState.saveTimer);
    wState.saveTimer = setTimeout(() => {
      flushSave();
    }, 1000);
  }

  async function flushSave(refreshMaterialsAfter = false) {
    if (wState.saveTimer) {
      clearTimeout(wState.saveTimer);
      wState.saveTimer = null;
    }
    if (!wState.dirtySectionIds.size || !wState.currentMs) return;

    const toSave = Array.from(wState.dirtySectionIds);
    wState.dirtySectionIds.clear();
    const prevFnSig = (wState.currentMs.rendered_footnotes || []).map((f) => f.id).join(",");
    setSaveBadge("saving", "保存中…");

    try {
      let latestMs = wState.currentMs;
      for (const sid of toSave) {
        const blk = document.querySelector(`#writerSectionsContainer .writer-sec-block[data-sec-id="${CSS.escape(sid)}"]`);
        if (!blk) continue;
        const titleInp = blk.querySelector(".writer-sec-title-input");
        const statusSel = blk.querySelector(".writer-sec-status-select");
        const canvas = blk.querySelector(".writer-canvas");
        const data = await apiReq(`/api/sections/${encodeURIComponent(sid)}`, {
          method: "PUT",
          body: JSON.stringify({
            title: titleInp ? titleInp.value.trim() : "",
            status: statusSel ? statusSel.value : "draft",
            content_html: canvas ? canvas.innerHTML : "",
            footnotes: wState.currentMs.footnotes || {},
          }),
        });
        if (data.manuscript) latestMs = data.manuscript;
      }

      wState.currentMs = latestMs;
      const idx = wState.manuscripts.findIndex((m) => m.id === wState.currentMs.id);
      if (idx >= 0) {
        wState.manuscripts[idx].total_words = wState.currentMs.total_words;
        wState.manuscripts[idx].title = wState.currentMs.title;
      }
      renderManuscriptSelect();
      renderOutline();
      syncInlineFootnoteNumbers();
      renderFootnotesTray();
      setSaveBadge("saved", "已自动保存");
      const nextFnSig = (wState.currentMs.rendered_footnotes || []).map((f) => f.id).join(",");
      if (refreshMaterialsAfter || prevFnSig !== nextFnSig) {
        await loadMaterials();
      }
    } catch (e) {
      toSave.forEach((id) => wState.dirtySectionIds.add(id));
      setSaveBadge("", "保存失败");
      notify("自动保存失败：" + e.message);
    }
  }

  async function saveManuscriptMeta(extraPatch = {}) {
    if (!wState.currentMs) return;
    const payload = {
      title: $("writerMetaTitle") ? $("writerMetaTitle").value.trim() : wState.currentMs.title,
      subtitle: $("writerMetaSubtitle") ? $("writerMetaSubtitle").value.trim() : wState.currentMs.subtitle,
      author: $("writerMetaAuthor") ? $("writerMetaAuthor").value.trim() : wState.currentMs.author,
      keywords: $("writerMetaKeywords") ? $("writerMetaKeywords").value.trim() : wState.currentMs.keywords,
      abstract: $("writerMetaAbstract") ? $("writerMetaAbstract").value.trim() : wState.currentMs.abstract,
      citation_style: $("writerCiteStyle") ? $("writerCiteStyle").value : wState.currentMs.citation_style,
      docx_preset: $("writerDocxPreset") ? $("writerDocxPreset").value : wState.currentMs.docx_preset,
      ...extraPatch,
    };
    try {
      setSaveBadge("saving", "更新中…");
      const data = await apiReq(`/api/manuscripts/${encodeURIComponent(wState.currentMs.id)}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      if (data.manuscript) {
        wState.currentMs = data.manuscript;
        const idx = wState.manuscripts.findIndex((m) => m.id === wState.currentMs.id);
        if (idx >= 0) wState.manuscripts[idx].title = wState.currentMs.title;
        renderManuscriptSelect();
        renderOutline();
        applyTypographyToAllCanvases();
        syncInlineFootnoteNumbers();
        renderFootnotesTray();
      }
      setSaveBadge("saved", "已保存");
    } catch (e) {
      notify("更新论文信息失败：" + e.message);
    }
  }

  // ---------------- Section Operations ----------------
  async function selectSection(secId) {
    if (wState.boardOpen) {
      wState.boardOpen = false;
      $("btnWriterBoardToggle")?.classList.remove("active");
      wState.currentSectionId = secId;
      renderOutline();
      renderEditor();
      scrollToSection(secId);
      return;
    }
    wState.currentSectionId = secId;
    highlightOutlineActive();
    if (wState.viewMode === "continuous") {
      scrollToSection(secId);
    } else {
      await flushSave();
      wState.lastRange = null;
      renderEditor();
    }
  }

  async function addNewSection() {
    if (!wState.currentMs) return;
    await flushSave();
    const title = await window.DocuLabDialog.prompt("请输入新章节标题：", `第 ${(wState.currentMs.sections || []).length + 1} 节`, { title: "新增章节" });
    if (title === null) return;
    try {
      const data = await apiReq(`/api/manuscripts/${encodeURIComponent(wState.currentMs.id)}/sections`, {
        method: "POST",
        body: JSON.stringify({ title: title.trim() || "未命名章节", status: "draft" }),
      });
      if (data.manuscript) {
        wState.currentMs = data.manuscript;
        wState.currentSectionId = data.section ? data.section.id : wState.currentSectionId;
        renderOutline();
        renderEditor();
        if (wState.currentSectionId) scrollToSection(wState.currentSectionId);
      }
    } catch (e) {
      notify("新增章节失败：" + e.message);
    }
  }

  async function moveSection(fromIdx, toIdx) {
    if (!wState.currentMs || !wState.currentMs.sections) return;
    await flushSave();
    const ids = wState.currentMs.sections.map((s) => s.id);
    const [moved] = ids.splice(fromIdx, 1);
    ids.splice(toIdx, 0, moved);
    try {
      const data = await apiReq(
        `/api/manuscripts/${encodeURIComponent(wState.currentMs.id)}/sections/reorder`,
        { method: "PUT", body: JSON.stringify({ section_ids: ids }) }
      );
      if (data.manuscript) {
        wState.currentMs = data.manuscript;
        renderOutline();
        renderEditor();
      }
    } catch (e) {
      notify("调整章节顺序失败：" + e.message);
    }
  }

  async function deleteSection(secId, title) {
    if (!wState.currentMs) return;
    if (!(await window.DocuLabDialog.confirm(`确定删除章节「${title || "未命名章节"}」吗？该章节正文将被移除。`, { title: "删除章节" }))) return;
    try {
      await apiReq(`/api/sections/${encodeURIComponent(secId)}`, { method: "DELETE" });
      wState.dirtySectionIds.delete(secId);
      if (wState.currentSectionId === secId) wState.currentSectionId = null;
      await openManuscript(wState.currentMs.id);
    } catch (e) {
      notify("删除章节失败：" + e.message);
    }
  }

  // ---------------- Insertion & Formatting ----------------
  function createFootnoteSpan(fnId) {
    const span = document.createElement("span");
    span.className = "fn-ref";
    span.setAttribute("data-fn-id", fnId);
    span.setAttribute("contenteditable", "false");
    span.textContent = "[*]";
    return span;
  }

  function insertPlainPhraseIntoEditor(text) {
    if (!wState.currentMs || !text) {
      notify("请先新建或选择一篇论文");
      return;
    }
    if (wState.boardOpen) {
      wState.boardOpen = false;
      $("btnWriterBoardToggle")?.classList.remove("active");
      renderEditor();
    }
    pushHistorySnapshot();
    const range = restoreOrEndSelection();
    if (!range) return;
    range.deleteContents();
    const tn = document.createTextNode(text);
    range.insertNode(tn);
    range.setStartAfter(tn);
    range.collapse(true);
    const sel = window.getSelection();
    if (sel) {
      sel.removeAllRanges();
      sel.addRange(range);
    }
    wState.lastRange = range.cloneRange();
    pushHistorySnapshot();
    scheduleAutosave(wState.currentSectionId);
    notify("已插入学术表达语料");
  }

  function cleanQuoteForInsertion(rawText) {
    const raw = String(rawText || "").trim();
    if (!raw) return "";
    const lines = raw.split(/\r?\n/);
    const kept = [];
    for (const ln of lines) {
      let s = ln.trim();
      if (!s) continue;
      if (/^(?:>\s*)?(?:——|—{1,2}|--+)\s*/.test(s)) continue;
      s = s.replace(/\s*(?:>\s*)?(?:——|—{2}|--+)\s*.+$/, "").trim();
      s = s.replace(/^(?:>\s*)+/, "").trim();
      if (s) kept.push(s);
    }
    let out = kept.join("\n").trim();
    const pairs = [["「", "」"], ["『", "』"], ["“", "”"], ['"', '"']];
    for (const [op, cl] of pairs) {
      if (out.length >= 2 && out.startsWith(op) && out.endsWith(cl)) {
        out = out.slice(1, -1).trim();
        break;
      }
    }
    return out;
  }

  function insertMaterialIntoEditor(item, text, mode) {
    if (!wState.currentMs || !wState.currentSectionId) {
      notify("请先新建或选择一篇论文");
      return;
    }
    if (wState.boardOpen) {
      wState.boardOpen = false;
      $("btnWriterBoardToggle")?.classList.remove("active");
      renderEditor();
    }
    const canvas = getTargetCanvasForInsert();
    if (!canvas) return;

    const cleanText = mode === "footnote_only" ? "" : cleanQuoteForInsertion(text);
    if ((mode === "footnote_only" || !cleanText) && !canvasHasRealContent(canvas)) {
      notify("当前章节暂无正文或标题，请先输入内容后再插入脚注");
      return;
    }

    pushHistorySnapshot();
    const fnId = genFnId();
    wState.currentMs.footnotes = wState.currentMs.footnotes || {};
    wState.currentMs.footnotes[fnId] = {
      id: fnId,
      material_id: item.id || "",
      doc_id: item.doc_id || "",
      doc_title: item.doc_title || "",
      page_number: item.page_number || "",
      pdf_page: item.pdf_page || "",
      segment_id: item.segment_id || "",
      custom_text: "",
      quote_excerpt: cleanText.slice(0, 300),
    };

    const fnSpan = createFootnoteSpan(fnId);

    if (mode === "block") {
      const bq = document.createElement("blockquote");
      bq.appendChild(document.createTextNode(cleanText));
      bq.appendChild(fnSpan);
      const afterP = document.createElement("p");
      afterP.appendChild(document.createElement("br"));
      canvas.appendChild(bq);
      canvas.appendChild(afterP);
    } else {
      const range = restoreOrEndSelection();
      if (range) {
        range.deleteContents();
        const frag = document.createDocumentFragment();
        if (mode === "inline" && cleanText) {
          frag.appendChild(document.createTextNode(`“${cleanText}”`));
        }
        frag.appendChild(fnSpan);
        const spaceNode = document.createTextNode(" ");
        frag.appendChild(spaceNode);
        range.insertNode(frag);
        range.setStartAfter(spaceNode);
        range.collapse(true);
        const sel = window.getSelection();
        if (sel) {
          sel.removeAllRanges();
          sel.addRange(range);
        }
        wState.lastRange = range.cloneRange();
      }
    }

    const activeCvs = getActiveCanvas() || canvas;
    wState.dirtySectionIds.add((activeCvs && activeCvs.dataset.secId) || wState.currentSectionId);
    pushHistorySnapshot();
    flushSave(true);
    notify("已插入正文并挂载活体脚注");
  }

  function applyFormatCmd(cmd, value = null) {
    if (wState.boardOpen) return;
    pushHistorySnapshot();
    restoreOrEndSelection();
    document.execCommand(cmd, false, value);
    saveCurrentSelection();
    pushHistorySnapshot();
    scheduleAutosave(wState.currentSectionId);
  }

  function removeFootnoteFromEditor(fnId) {
    pushHistorySnapshot();
    const container = $("writerSectionsContainer");
    if (container) {
      container.querySelectorAll(`.fn-ref[data-fn-id="${CSS.escape(fnId)}"]`).forEach((el) => {
        const cvs = el.closest(".writer-canvas");
        if (cvs && cvs.dataset.secId) wState.dirtySectionIds.add(cvs.dataset.secId);
        el.remove();
      });
    }
    if (wState.currentMs && wState.currentMs.footnotes) {
      delete wState.currentMs.footnotes[fnId];
    }
    if (!wState.dirtySectionIds.size && wState.currentSectionId) {
      wState.dirtySectionIds.add(wState.currentSectionId);
    }
    pushHistorySnapshot();
    flushSave(true);
  }

  // ---------------- 1-Second Source Trace Modal (Single, Composite & PDF Stepper) ----------------
  function renderTraceTextBlocks(formattedFn, entry, pageCtx) {
    const textBox = $("writerTraceText");
    if (!textBox) return;
    const blocks = [];
    blocks.push(
      `<div><div class="writer-trace-label">当前脚注格式</div><div class="writer-trace-block">${renderMarkdownItalicsHtml(formattedFn || "")}</div></div>`
    );
    if (entry.kind === "manual") {
      if (entry.formatted_cite) {
        blocks.push(
          `<div><div class="writer-trace-label">库外手工录入文献</div><div class="writer-trace-block">${renderMarkdownItalicsHtml(entry.formatted_cite)}</div></div>`
        );
      }
      blocks.push('<div class="writer-empty-state">该条为库外手工录入档案/书目，未关联本地扫描原件。</div>');
      textBox.innerHTML = blocks.join("");
      return;
    }
    const orig = pageCtx ? pageCtx.original : entry.original;
    const trans = pageCtx ? pageCtx.translation : entry.translation;
    const note = pageCtx ? pageCtx.user_note : entry.user_note;
    if (orig) {
      blocks.push(
        `<div><div class="writer-trace-label">第一层原始识别文本（OCR 原文）</div><div class="writer-trace-block">${escHtml(orig)}</div></div>`
      );
    }
    if (trans) {
      blocks.push(
        `<div><div class="writer-trace-label">精译文本</div><div class="writer-trace-block">${escHtml(trans)}</div></div>`
      );
    }
    if (note) {
      blocks.push(
        `<div><div class="writer-trace-label">个人研读笔记</div><div class="writer-trace-block">${escHtml(note)}</div></div>`
      );
    }
    if (!entry.has_source) {
      blocks.push('<div class="writer-empty-state">该脚注为自定义文本，未关联书库原件。</div>');
    } else if (!orig && !trans && pageCtx && !pageCtx.found) {
      blocks.push('<div class="writer-empty-state">当前物理页尚未在第一层执行 OCR 识别，可直接核对左侧扫描原件。</div>');
    }
    textBox.innerHTML = blocks.join("");
  }

  async function renderTracePdfPage(pageNum, entry) {
    const scanBox = $("writerTraceScan");
    const navBar = $("writerTracePdfNav");
    const lbl = $("tracePdfPageLabel");
    if (!wState.tracePdfDoc || !scanBox) return;
    const p = Math.max(1, Math.min(wState.tracePdfNumPages, pageNum));
    wState.tracePdfPage = p;
    if (navBar) navBar.classList.remove("hidden");
    if (lbl) lbl.textContent = `PDF 第 ${p} / ${wState.tracePdfNumPages} 页`;
    if ($("btnTracePrevPage")) $("btnTracePrevPage").disabled = p <= 1;
    if ($("btnTraceNextPage")) $("btnTraceNextPage").disabled = p >= wState.tracePdfNumPages;

    scanBox.innerHTML = '<div class="writer-empty-state">正在渲染 PDF 原件页面…</div>';
    try {
      const page = await wState.tracePdfDoc.getPage(p);
      const vp = page.getViewport({ scale: 1.35 });
      const cvs = document.createElement("canvas");
      cvs.width = vp.width;
      cvs.height = vp.height;
      await page.render({ canvasContext: cvs.getContext("2d"), viewport: vp }).promise;
      scanBox.innerHTML = "";
      scanBox.appendChild(cvs);
    } catch (pe) {
      scanBox.innerHTML = `<div class="writer-empty-state">PDF 预览加载失败：${escHtml(pe.message)}</div>`;
    }
  }

  async function stepTracePdfPage(delta) {
    const entry = wState.traceSources[wState.traceActiveIdx];
    if (!entry || !wState.tracePdfDoc) return;
    const nextP = Math.max(1, Math.min(wState.tracePdfNumPages, wState.tracePdfPage + delta));
    if (nextP === wState.tracePdfPage) return;
    await renderTracePdfPage(nextP, entry);
    if (entry.doc_id) {
      try {
        const ctx = await apiReq(`/api/documents/${encodeURIComponent(entry.doc_id)}/page-context?pdf_page=${nextP}`);
        renderTraceTextBlocks(wState.traceMeta?.formatted_text || "", entry, ctx);
      } catch (_) {}
    }
  }

  async function activateTraceSource(idx) {
    const entry = wState.traceSources[idx];
    if (!entry) return;
    wState.traceActiveIdx = idx;
    wState.tracePdfDoc = null;
    const titleEl = $("writerTraceTitle");
    const scanBox = $("writerTraceScan");
    const navBar = $("writerTracePdfNav");
    const tabsEl = $("writerTraceTabs");
    if (tabsEl) {
      tabsEl.querySelectorAll(".writer-trace-tab").forEach((b, i) => b.classList.toggle("active", i === idx));
    }
    if (navBar) navBar.classList.add("hidden");

    const num = wState.traceMeta?.number || "";
    const dispPg = entry.page_number || (entry.pdf_page ? String(entry.pdf_page) : "");
    const pdfHint = entry.pdf_page && dispPg && String(entry.pdf_page) !== String(dispPg) ? `（PDF P.${entry.pdf_page}）` : "";
    const pgLabel = dispPg ? ` · 第 ${dispPg} 页${pdfHint}` : "";
    if (titleEl) {
      titleEl.textContent = `原件溯源核对 [${num}] ${entry.doc_title || "自定义脚注"}${pgLabel}`;
    }

    renderTraceTextBlocks(wState.traceMeta?.formatted_text || "", entry, null);

    if (entry.kind === "manual") {
      if (scanBox) scanBox.innerHTML = '<div class="writer-empty-state">库外手工录入文献（无扫描原件）</div>';
      return;
    }
    if (entry.is_image && entry.file_url) {
      scanBox.innerHTML = "";
      const img = document.createElement("img");
      img.src = entry.file_url;
      img.alt = entry.doc_title || "原件扫描图";
      scanBox.appendChild(img);
    } else if (entry.is_pdf && entry.file_url && window.pdfjsLib) {
      scanBox.innerHTML = '<div class="writer-empty-state">正在加载 PDF 原件…</div>';
      try {
        const pdf = await window.pdfjsLib.getDocument(entry.file_url).promise;
        wState.tracePdfDoc = pdf;
        wState.tracePdfNumPages = pdf.numPages || 1;
        const rawPageNum = parseInt(entry.pdf_page, 10) || parseInt(entry.page_number, 10) || 1;
        await renderTracePdfPage(rawPageNum, entry);
      } catch (pe) {
        scanBox.innerHTML = `<div class="writer-empty-state">PDF 预览加载失败：${escHtml(pe.message)}</div>`;
      }
    } else if (scanBox) {
      scanBox.innerHTML = '<div class="writer-empty-state">当前脚注无关联扫描图片或 PDF 原件</div>';
    }
  }

  async function openSourceTraceModal(fnId) {
    if (!wState.currentMs || !fnId) return;
    await flushSave();
    wState.traceFnId = fnId;
    const modal = $("writerTraceModal");
    const scanBox = $("writerTraceScan");
    const textBox = $("writerTraceText");
    const tabsEl = $("writerTraceTabs");
    const navBar = $("writerTracePdfNav");
    if (!modal || !scanBox || !textBox) return;

    scanBox.innerHTML = '<div class="writer-empty-state">正在加载原件扫描图…</div>';
    textBox.innerHTML = '<div class="writer-empty-state">正在读取双语原文…</div>';
    if (tabsEl) { tabsEl.innerHTML = ""; tabsEl.classList.add("hidden"); }
    if (navBar) navBar.classList.add("hidden");
    modal.classList.remove("hidden");

    try {
      const data = await apiReq(
        `/api/manuscripts/${encodeURIComponent(wState.currentMs.id)}/footnotes/${encodeURIComponent(fnId)}/source`
      );
      const src = data.source;
      if (!src) throw new Error("未找到脚注来源");
      wState.traceMeta = src;

      const list = Array.isArray(src.sources) && src.sources.length ? src.sources : [src];
      wState.traceSources = list;

      if (tabsEl && list.length > 1) {
        tabsEl.classList.remove("hidden");
        list.forEach((entry, idx) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "writer-trace-tab";
          const tag = entry.kind === "manual" ? "手工" : (entry.page_number ? `P.${entry.page_number}` : "原件");
          btn.textContent = `[${idx + 1}] ${(entry.doc_title || "文献").slice(0, 18)} · ${tag}`;
          btn.addEventListener("click", () => activateTraceSource(idx));
          tabsEl.appendChild(btn);
        });
      }
      const firstLibIdx = list.findIndex((s) => s.has_source);
      await activateTraceSource(firstLibIdx >= 0 ? firstLibIdx : 0);
    } catch (e) {
      scanBox.innerHTML = "";
      textBox.innerHTML = `<div class="writer-empty-state">加载溯源信息失败：${escHtml(e.message)}</div>`;
    }
  }

  // ---------------- Verbatim Quote Verification Modal ----------------
  async function openQuoteVerifyModal() {
    if (!wState.currentMs) {
      notify("请先新建或选择一篇论文");
      return;
    }
    await flushSave();
    const modal = $("writerVerifyModal");
    const sumEl = $("writerVerifySummary");
    const listEl = $("writerVerifyList");
    if (!modal || !sumEl || !listEl) return;

    sumEl.textContent = "正在将全篇引文与第一层原件逐字核对…";
    listEl.innerHTML = "";
    modal.classList.remove("hidden");

    try {
      const report = await apiReq(
        `/api/manuscripts/${encodeURIComponent(wState.currentMs.id)}/verify-quotes`,
        { method: "POST", body: JSON.stringify({}) }
      );
      const s = report.summary || {};
      sumEl.textContent = `全篇共 ${s.total || 0} 条脚注 · 完全一致 ${s.exact || 0} · 细微差异 ${s.minor_diff || 0} · 差异较大 ${s.mismatch || 0} · 无直接引文/自定义 ${s.no_source || 0}`;

      const items = report.items || [];
      if (!items.length) {
        listEl.innerHTML = '<div class="writer-empty-state">当前论文尚未插入任何脚注。</div>';
        return;
      }

      const labelMap = {
        exact: "逐字一致",
        minor_diff: "细微差异",
        mismatch: "需核对原件",
        no_source: "仅标注/自定义",
      };

      items.forEach((it) => {
        const card = document.createElement("div");
        card.className = "writer-verify-item";

        const head = document.createElement("div");
        head.className = "writer-mat-head";
        const left = document.createElement("span");
        left.innerHTML = `<strong>[${it.number}]</strong> ${escHtml(it.doc_title || "")}${it.page_number ? `（第 ${escHtml(it.page_number)} 页）` : ""} · <span style="color:var(--text-muted)">${escHtml(it.section_title || "")}</span>`;
        head.appendChild(left);

        const badge = document.createElement("span");
        badge.className = `writer-verify-badge st-${it.status}`;
        badge.textContent = labelMap[it.status] || it.status;
        head.appendChild(badge);
        card.appendChild(head);

        const noteDiv = document.createElement("div");
        noteDiv.style.color = "var(--text-sub)";
        noteDiv.textContent = it.note || "";
        card.appendChild(noteDiv);

        if (it.quoted_text) {
          const qd = document.createElement("div");
          qd.className = "writer-mat-quote";
          qd.textContent = `正文引文：${it.quoted_text}`;
          card.appendChild(qd);
        }
        if (it.source_snippet && it.status !== "exact") {
          const sd = document.createElement("div");
          sd.className = "writer-mat-comment";
          sd.textContent = `原件参考：${it.source_snippet}`;
          card.appendChild(sd);
        }

        const actRow = document.createElement("div");
        actRow.className = "writer-mat-actions";
        const btnTrace = document.createElement("button");
        btnTrace.type = "button";
        btnTrace.className = "writer-mat-btn";
        btnTrace.textContent = "打开原件溯源核对";
        btnTrace.addEventListener("click", () => {
          modal.classList.add("hidden");
          openSourceTraceModal(it.fn_id);
        });
        actRow.appendChild(btnTrace);
        card.appendChild(actRow);

        listEl.appendChild(card);
      });
    } catch (e) {
      sumEl.textContent = "核校失败：" + e.message;
    }
  }

  // ---------------- Glossary-Locked AI Polish / Translate Modal ----------------
  function openAiAssistModal() {
    if (!wState.currentMs) {
      notify("请先新建或选择一篇论文");
      return;
    }
    const container = $("writerSectionsContainer");
    const sel = window.getSelection();
    let selectedText = "";
    wState.aiSelectedRange = null;
    if (sel && sel.rangeCount > 0 && container && container.contains(sel.getRangeAt(0).commonAncestorContainer)) {
      selectedText = sel.toString().trim();
      if (selectedText) {
        wState.aiSelectedRange = sel.getRangeAt(0).cloneRange();
      }
    }
    wState.aiLastResult = "";
    if ($("writerAiInput")) $("writerAiInput").value = selectedText;
    if ($("writerAiHint")) $("writerAiHint").value = "";
    if ($("writerAiResult")) $("writerAiResult").textContent = "点击下方「开始处理」后，将自动加载当前项目的专属术语表（Glossary）以锁定专有名词译法。";
    if ($("writerAiMetaInfo")) $("writerAiMetaInfo").textContent = "";
    $("writerAiModal")?.classList.remove("hidden");
  }

  async function runAiAssist() {
    if (!wState.currentMs) return;
    const text = ($("writerAiInput") ? $("writerAiInput").value : "").trim();
    if (!text) {
      notify("请输入或先选中一段需要润色/英译的文字");
      return;
    }
    const mode = $("writerAiMode") ? $("writerAiMode").value : "polish";
    const instruction = ($("writerAiHint") ? $("writerAiHint").value : "").trim();
    const resBox = $("writerAiResult");
    const runBtn = $("btnWriterAiRun");
    if (resBox) resBox.textContent = "正在调用已配置的研读模型并锁定项目术语表，请稍候…";
    if (runBtn) runBtn.disabled = true;

    try {
      const data = await apiReq(`/api/manuscripts/${encodeURIComponent(wState.currentMs.id)}/ai-assist`, {
        method: "POST",
        body: JSON.stringify({ mode, text, instruction }),
      });
      wState.aiLastResult = data.result || "";
      if (resBox) resBox.textContent = wState.aiLastResult || "（无返回内容）";
      if ($("writerAiMetaInfo")) {
        $("writerAiMetaInfo").textContent = `模型：${data.model || "默认"} · 已注入项目术语表 ${data.glossary_count || 0} 条`;
      }
    } catch (e) {
      if (resBox) resBox.textContent = "处理失败：" + e.message;
    } finally {
      if (runBtn) runBtn.disabled = false;
    }
  }

  function applyAiResultToEditor() {
    if (!wState.aiLastResult) {
      notify("暂无可替换的生成结果");
      return;
    }
    const container = $("writerSectionsContainer");
    if (wState.aiSelectedRange && container && container.contains(wState.aiSelectedRange.commonAncestorContainer)) {
      pushHistorySnapshot();
      const sel = window.getSelection();
      if (sel) {
        sel.removeAllRanges();
        sel.addRange(wState.aiSelectedRange);
        wState.aiSelectedRange.deleteContents();
        wState.aiSelectedRange.insertNode(document.createTextNode(wState.aiLastResult));
        wState.aiSelectedRange.collapse(false);
      }
      wState.dirtySectionIds.add(wState.currentSectionId);
      pushHistorySnapshot();
      flushSave();
      $("writerAiModal")?.classList.add("hidden");
      notify("已替换为润色/英译后的文本");
    } else {
      navigator.clipboard?.writeText(wState.aiLastResult).then(
        () => notify("未锁定原选区，已将结果复制到剪贴板"),
        () => notify("请手动复制下方结果")
      );
    }
  }

  // ---------------- Standard & Phrase Modals ----------------
  function openNewManuscriptModal() {
    if ($("writerNewMsTitle")) $("writerNewMsTitle").value = "";
    if ($("writerNewMsAuthor")) $("writerNewMsAuthor").value = "";
    $("writerNewMsModal").classList.remove("hidden");
    if ($("writerNewMsTitle")) $("writerNewMsTitle").focus();
  }

  async function confirmCreateManuscript() {
    const title = ($("writerNewMsTitle") ? $("writerNewMsTitle").value : "").trim() || "未命名论文草稿";
    const author = ($("writerNewMsAuthor") ? $("writerNewMsAuthor").value : "").trim();
    const style = $("writerNewMsStyle") ? $("writerNewMsStyle").value : "auto";
    const preset = style === "chicago" ? "chicago_en" : "lishi_journal";
    $("writerNewMsModal").classList.add("hidden");
    try {
      const data = await apiReq("/api/manuscripts", {
        method: "POST",
        body: JSON.stringify({
          project_id: wState.projectId || "",
          title,
          author,
          citation_style: style,
          docx_preset: preset,
        }),
      });
      if (data.manuscript) {
        wState.currentMs = data.manuscript;
        wState.currentSectionId = (data.manuscript.sections && data.manuscript.sections[0] && data.manuscript.sections[0].id) || null;
        await loadProjectManuscripts(wState.projectId);
        notify(`已创建论文「${title}」`);
      }
    } catch (e) {
      notify("创建论文失败：" + e.message);
    }
  }

  function openNewPhraseModal(prefillText = "") {
    if ($("writerNewPhraseText")) $("writerNewPhraseText").value = prefillText || "";
    if ($("writerNewPhraseNote")) $("writerNewPhraseNote").value = "";
    $("writerNewPhraseModal")?.classList.remove("hidden");
    if ($("writerNewPhraseText")) $("writerNewPhraseText").focus();
  }

  async function confirmCreatePhrase() {
    const text = ($("writerNewPhraseText") ? $("writerNewPhraseText").value : "").trim();
    if (!text) {
      notify("请输入学术表达句式");
      return;
    }
    const category = $("writerNewPhraseCat") ? $("writerNewPhraseCat").value : "analysis";
    const note = ($("writerNewPhraseNote") ? $("writerNewPhraseNote").value : "").trim();
    const isGlobal = $("writerNewPhraseGlobal") ? $("writerNewPhraseGlobal").checked : true;
    $("writerNewPhraseModal")?.classList.add("hidden");
    try {
      await apiReq("/api/phrases", {
        method: "POST",
        body: JSON.stringify({
          text,
          category,
          note,
          is_global: isGlobal,
          project_id: isGlobal ? "" : (wState.projectId || ""),
        }),
      });
      await loadPhrases();
      notify("已存入表达语料库");
    } catch (e) {
      notify("保存语料失败：" + e.message);
    }
  }

  function renderFnSourcesChips() {
    const box = $("writerFnSourcesList");
    if (!box) return;
    box.innerHTML = "";
    const list = wState.editingFnSources || [];
    if (!list.length) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    list.forEach((s, idx) => {
      const chip = document.createElement("span");
      chip.className = "writer-fn-chip" + (s.kind === "manual" ? " is-manual" : "");
      const pgTxt = s.page_number ? ` · P.${s.page_number}` : "";
      const tag = s.kind === "manual" ? (s.include_in_bib ? "库外·入参考文献" : "库外") : "书库可溯源";
      const lbl = document.createElement("span");
      lbl.textContent = `[${tag}] ${(s.doc_title || s.title || "文献").slice(0, 22)}${pgTxt}`;
      chip.appendChild(lbl);

      const del = document.createElement("button");
      del.type = "button";
      del.className = "writer-fn-chip-del";
      del.textContent = "×";
      del.title = "移除该关联文献";
      del.addEventListener("click", () => {
        wState.editingFnSources.splice(idx, 1);
        renderFnSourcesChips();
      });
      chip.appendChild(del);
      box.appendChild(chip);
    });
  }

  function populateFnLibDocSelect() {
    const sel = $("writerFnLibDocSelect");
    if (!sel) return;
    sel.innerHTML = "";
    const bibs = (wState.materials && wState.materials.bibliography) || [];
    if (!bibs.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "（当前项目书库暂无文献）";
      sel.appendChild(opt);
      return;
    }
    bibs.forEach((b) => {
      const opt = document.createElement("option");
      opt.value = b.doc_id;
      opt.textContent = b.doc_title + (b.authors ? ` — ${b.authors}` : "");
      sel.appendChild(opt);
    });
  }

  function appendTextToFnTextarea(citeText) {
    const ta = $("writerFnTextInput");
    if (!ta || !citeText) return;
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? ta.value.length;
    const before = ta.value.slice(0, start);
    const after = ta.value.slice(end);
    const needSep = before.trim() && !/[：:；;，,（(\s]$/.test(before) ? "；" : "";
    const inserted = needSep + citeText;
    ta.value = before + inserted + after;
    const pos = before.length + inserted.length;
    ta.focus();
    ta.setSelectionRange(pos, pos);
  }

  async function insertLibSourceIntoFn() {
    const docId = ($("writerFnLibDocSelect")?.value || "").trim();
    const pageStr = ($("writerFnLibPageInput")?.value || "").trim();
    if (!docId) {
      notify("请先选择一条书库文献");
      return;
    }
    try {
      const res = await apiReq("/api/citations/format-preview", {
        method: "POST",
        body: JSON.stringify({
          doc_id: docId,
          page_number: pageStr,
          style: wState.currentMs?.citation_style || "auto",
        }),
      });
      wState.editingFnSources.push({
        kind: "library",
        doc_id: docId,
        doc_title: res.doc_title || "",
        page_number: pageStr,
        pdf_page: res.pdf_page || "",
        formatted_cite: res.formatted_cite || "",
      });
      appendTextToFnTextarea(res.formatted_cite || "");
      renderFnSourcesChips();
      if ($("writerFnLibPageInput")) $("writerFnLibPageInput").value = "";
      $("writerFnLibPanel")?.classList.add("hidden");
    } catch (e) {
      notify("插入书库文献失败：" + e.message);
    }
  }

  async function insertManualSourceIntoFn() {
    const title = ($("writerFnManTitle")?.value || "").trim();
    if (!title) {
      notify("请填写文献题名或档案名称");
      return;
    }
    const cat = $("writerFnManCat")?.value || "archive";
    const authors = ($("writerFnManAuthor")?.value || "").trim();
    const pub = ($("writerFnManPub")?.value || "").trim();
    const year = ($("writerFnManYear")?.value || "").trim();
    const pageStr = ($("writerFnManPage")?.value || "").trim();
    const includeInBib = !!($("writerFnManInBib")?.checked);

    const manualBib = {
      category: cat,
      authors,
      title,
      year,
      publisher: cat === "book" ? pub : "",
      journal: cat === "article" ? pub : "",
      archive_ref: cat === "archive" ? pub : "",
    };
    try {
      const res = await apiReq("/api/citations/format-preview", {
        method: "POST",
        body: JSON.stringify({
          manual_bib: manualBib,
          page_number: pageStr,
          style: wState.currentMs?.citation_style || "auto",
        }),
      });
      wState.editingFnSources.push({
        kind: "manual",
        ...manualBib,
        doc_title: title,
        page_number: pageStr,
        include_in_bib: includeInBib,
        formatted_cite: res.formatted_cite || "",
        bib_entry: res.bib_entry || "",
      });
      appendTextToFnTextarea(res.formatted_cite || "");
      renderFnSourcesChips();
      ["writerFnManAuthor", "writerFnManTitle", "writerFnManPub", "writerFnManYear", "writerFnManPage"].forEach((id) => {
        if ($(id)) $(id).value = "";
      });
      $("writerFnManualPanel")?.classList.add("hidden");
    } catch (e) {
      notify("生成手工引文失败：" + e.message);
    }
  }

  function openFootnoteModal(fnId) {
    if (!wState.currentMs) return;
    if (!fnId) {
      if (wState.boardOpen) {
        wState.boardOpen = false;
        $("btnWriterBoardToggle")?.classList.remove("active");
        renderEditor();
      }
      const targetCvs = getTargetCanvasForInsert();
      if (!canvasHasRealContent(targetCvs)) {
        notify("当前章节暂无正文或标题，请先输入内容后再插入脚注");
        return;
      }
    }
    wState.editingFnId = fnId || null;
    wState.editingFnSources = [];
    const modal = $("writerFnModal");
    const ta = $("writerFnTextInput");
    const titleEl = $("writerFnModalTitle");
    const singlePgRow = $("writerFnSinglePageRow");
    const singlePgInput = $("writerFnSinglePage");
    $("writerFnLibPanel")?.classList.add("hidden");
    $("writerFnManualPanel")?.classList.add("hidden");
    populateFnLibDocSelect();

    if (fnId) {
      const meta = (wState.currentMs.footnotes || {})[fnId] || {};
      const rendered = (wState.currentMs.rendered_footnotes || []).find((f) => f.id === fnId);
      if (Array.isArray(meta.sources) && meta.sources.length) {
        wState.editingFnSources = meta.sources.map((x) => ({ ...x }));
      } else if (meta.doc_id) {
        wState.editingFnSources = [
          {
            kind: "library",
            doc_id: meta.doc_id,
            doc_title: meta.doc_title || (rendered ? rendered.doc_title : ""),
            page_number: meta.page_number || "",
            pdf_page: meta.pdf_page || "",
            segment_id: meta.segment_id || "",
          },
        ];
      }
      const isSingleLib = !!meta.doc_id && (!meta.sources || meta.sources.length <= 1);
      if (singlePgRow) singlePgRow.classList.toggle("hidden", !isSingleLib);
      if (singlePgInput) singlePgInput.value = meta.page_number || "";
      const styleOvRow = $("writerFnStyleOverrideRow");
      const styleOvSel = $("writerFnStyleOverride");
      if (styleOvRow) styleOvRow.classList.toggle("hidden", !isSingleLib);
      if (styleOvSel) styleOvSel.value = meta.style_override || "";
      if (titleEl) titleEl.textContent = "编辑脚注（支持自由论述 + 多条文献 / 库外档案）";
      if (ta) ta.value = meta.custom_text || (rendered ? rendered.formatted_text : "");
    } else {
      if (singlePgRow) singlePgRow.classList.add("hidden");
      if (singlePgInput) singlePgInput.value = "";
      if ($("writerFnStyleOverrideRow")) $("writerFnStyleOverrideRow").classList.add("hidden");
      if ($("writerFnStyleOverride")) $("writerFnStyleOverride").value = "";
      if (titleEl) titleEl.textContent = "插入自定义 / 复合脚注";
      if (ta) ta.value = "";
    }
    renderFnSourcesChips();
    modal.classList.remove("hidden");
    if (ta) ta.focus();
  }

  function confirmFootnoteModal() {
    if (!wState.currentMs) return;
    const val = ($("writerFnTextInput") ? $("writerFnTextInput").value : "").trim();
    const sources = (wState.editingFnSources || []).slice();
    const singlePgRow = $("writerFnSinglePageRow");
    const singlePgVal = singlePgRow && !singlePgRow.classList.contains("hidden")
      ? ($("writerFnSinglePage")?.value || "").trim()
      : null;
    $("writerFnModal").classList.add("hidden");

    if (wState.editingFnId) {
      const fid = wState.editingFnId;
      wState.currentMs.footnotes = wState.currentMs.footnotes || {};
      const prev = wState.currentMs.footnotes[fid] || { id: fid };
      const styleOvRow = $("writerFnStyleOverrideRow");
      const styleOvVal = styleOvRow && !styleOvRow.classList.contains("hidden")
        ? ($("writerFnStyleOverride")?.value || "").trim()
        : null;
      const prevRendered = (wState.currentMs.rendered_footnotes || []).find((f) => f.id === fid)?.formatted_text;
      const updated = { ...prev, custom_text: val };
      let autoMetaChanged = false;
      if (singlePgVal !== null && sources.length <= 1) {
        if (singlePgVal !== (prev.page_number || "")) {
          updated.page_number = singlePgVal;
          updated.pdf_page = "";
          autoMetaChanged = true;
        }
      }
      if (styleOvVal !== null && sources.length <= 1) {
        if (styleOvVal !== (prev.style_override || "")) {
          if (styleOvVal) updated.style_override = styleOvVal;
          else delete updated.style_override;
          autoMetaChanged = true;
        }
      }
      if (autoMetaChanged && !prev.custom_text && val === prevRendered) {
        updated.custom_text = "";
      }
      if (sources.length > 1 || (sources.length === 1 && sources[0].kind === "manual")) {
        updated.sources = sources;
      } else if (sources.length === 1 && sources[0].kind === "library") {
        updated.doc_id = sources[0].doc_id;
        updated.doc_title = sources[0].doc_title || updated.doc_title || "";
        updated.page_number = singlePgVal !== null ? singlePgVal : (sources[0].page_number || "");
        updated.pdf_page = sources[0].pdf_page || updated.pdf_page || "";
        delete updated.sources;
      } else {
        delete updated.sources;
      }
      wState.currentMs.footnotes[fid] = updated;
      wState.dirtySectionIds.add(wState.currentSectionId);
      flushSave(true);
    } else {
      if (!val && !sources.length) return;
      const targetCvs = getTargetCanvasForInsert();
      if (!canvasHasRealContent(targetCvs)) {
        notify("当前章节暂无正文或标题，请先输入内容后再插入脚注");
        return;
      }
      const fid = genFnId();
      wState.currentMs.footnotes = wState.currentMs.footnotes || {};
      const entry = { id: fid, custom_text: val };
      if (sources.length === 1 && sources[0].kind === "library" && !val) {
        entry.doc_id = sources[0].doc_id;
        entry.doc_title = sources[0].doc_title || "";
        entry.page_number = sources[0].page_number || "";
        entry.pdf_page = sources[0].pdf_page || "";
      } else if (sources.length) {
        entry.sources = sources;
      }
      pushHistorySnapshot();
      wState.currentMs.footnotes[fid] = entry;
      const range = restoreOrEndSelection();
      if (range) {
        const span = createFootnoteSpan(fid);
        range.collapse(false);
        range.insertNode(span);
        range.setStartAfter(span);
        range.collapse(true);
        wState.lastRange = range.cloneRange();
      }
      wState.dirtySectionIds.add(wState.currentSectionId);
      pushHistorySnapshot();
      flushSave(true);
    }
  }

  async function deleteCurrentManuscript() {
    if (!wState.currentMs) return;
    if (!(await window.DocuLabDialog.confirm(`确定删除论文「${wState.currentMs.title}」及其全部章节吗？`, { title: "删除论文" }))) return;
    try {
      await apiReq(`/api/manuscripts/${encodeURIComponent(wState.currentMs.id)}`, { method: "DELETE" });
      wState.currentMs = null;
      wState.currentSectionId = null;
      await loadProjectManuscripts(wState.projectId);
      notify("论文已删除");
    } catch (e) {
      notify("删除失败：" + e.message);
    }
  }

  async function exportDocx() {
    if (!wState.currentMs) {
      notify("请先创建或选择一篇论文");
      return;
    }
    await flushSave();
    const preset = $("writerDocxPreset") ? $("writerDocxPreset").value : (wState.currentMs.docx_preset || "lishi_journal");
    const url = `/api/manuscripts/${encodeURIComponent(wState.currentMs.id)}/export-docx?preset=${encodeURIComponent(preset)}`;
    const a = document.createElement("a");
    a.href = url;
    a.download = `${wState.currentMs.title || "DocuLab_Manuscript"}.docx`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    notify("正在生成并下载 Word (.docx) 文档…");
  }

  // ---------------- Event Binding ----------------
  // ---------------- Academic Three-Line Tables & Figures (Scheme A) ----------------
  let _acadEditTarget = null; // { blockEl, canvas, type }
  let _tblDraft = { headers: ["项目", "时间", "数值", "备注"], rows: [["", "", "", ""], ["", "", "", ""]] };
  let _figDraftSrc = "";

  function _encodeBlockJson(obj) {
    const jsonStr = JSON.stringify(obj);
    const bytes = new TextEncoder().encode(jsonStr);
    let bin = "";
    bytes.forEach((b) => { bin += String.fromCharCode(b); });
    return btoa(bin);
  }

  function _decodeBlockJson(b64) {
    try {
      const bin = atob(b64 || "");
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      return JSON.parse(new TextDecoder().decode(bytes));
    } catch (_) {
      return null;
    }
  }

  function _isChicagoWriterStyle() {
    const ms = wState.currentMs;
    const st = (ms && ms.citation_style) || ($("writerCiteStyle") && $("writerCiteStyle").value) || "auto";
    return String(st).toLowerCase() === "chicago";
  }

  function buildAcademicTableElement(data) {
    const isEn = _isChicagoWriterStyle();
    const wrap = document.createElement("div");
    wrap.className = "writer-acad-block writer-acad-table";
    wrap.setAttribute("contenteditable", "false");
    wrap.setAttribute("data-acad-type", "table");
    wrap.setAttribute("data-block-json", _encodeBlockJson(data));

    const headers = Array.isArray(data.headers) && data.headers.length ? data.headers : ["列1", "列2"];
    const rows = Array.isArray(data.rows) ? data.rows : [];
    const thHtml = headers.map((h) => `<th>${escapeHtml(String(h || ""))}</th>`).join("");
    const trHtml = rows.map((r) => {
      const cells = headers.map((_, ci) => `<td>${escapeHtml(String((r && r[ci]) || ""))}</td>`).join("");
      return `<tr>${cells}</tr>`;
    }).join("");

    const srcPrefix = isEn ? "Source: " : "资料来源：";
    const notePrefix = isEn ? "Note: " : "注：";
    wrap.innerHTML =
      `<div class="writer-acad-actions">` +
        `<button type="button" class="writer-acad-act" data-acad-act="edit">编辑</button>` +
        `<button type="button" class="writer-acad-act danger" data-acad-act="delete">删除</button>` +
      `</div>` +
      `<div class="writer-acad-caption-top"><span class="writer-acad-num">${isEn ? "Table 1." : "表1"}</span> <span class="writer-acad-title">${escapeHtml(data.title || "")}</span></div>` +
      `<table class="writer-three-line-table"><thead><tr>${thHtml}</tr></thead><tbody>${trHtml}</tbody></table>` +
      (data.source ? `<div class="writer-acad-source">${srcPrefix}${escapeHtml(data.source)}</div>` : "") +
      (data.note ? `<div class="writer-acad-note">${notePrefix}${escapeHtml(data.note)}</div>` : "");
    return wrap;
  }

  function buildAcademicFigureElement(data) {
    const isEn = _isChicagoWriterStyle();
    const wrap = document.createElement("div");
    wrap.className = "writer-acad-block writer-acad-figure";
    wrap.setAttribute("contenteditable", "false");
    wrap.setAttribute("data-acad-type", "figure");
    wrap.setAttribute("data-block-json", _encodeBlockJson(data));

    const wpct = Math.max(30, Math.min(100, Number(data.width_pct) || 75));
    const srcPrefix = isEn ? "Source: " : "资料来源：";
    const notePrefix = isEn ? "Note: " : "注：";
    wrap.innerHTML =
      `<div class="writer-acad-actions">` +
        `<button type="button" class="writer-acad-act" data-acad-act="edit">编辑</button>` +
        `<button type="button" class="writer-acad-act danger" data-acad-act="delete">删除</button>` +
      `</div>` +
      `<div class="writer-acad-img-wrap" style="width:${wpct}%;"><img src="${escapeHtml(data.src || "")}" alt="${escapeHtml(data.title || "插图")}" /></div>` +
      `<div class="writer-acad-caption-bottom"><span class="writer-acad-num">${isEn ? "Figure 1." : "图1"}</span> <span class="writer-acad-title">${escapeHtml(data.title || "")}</span></div>` +
      (data.source ? `<div class="writer-acad-source">${srcPrefix}${escapeHtml(data.source)}</div>` : "") +
      (data.note ? `<div class="writer-acad-note">${notePrefix}${escapeHtml(data.note)}</div>` : "");
    return wrap;
  }

  function renumberAcademicBlocks() {
    const container = $("writerSectionsContainer");
    if (!container) return;
    const isEn = _isChicagoWriterStyle();
    let tIdx = 0;
    let fIdx = 0;
    // In single-section view, count blocks in preceding sections so numbers stay accurate
    if (wState.viewMode === "single" && wState.currentMs && wState.currentSectionId) {
      const secs = wState.currentMs.sections || [];
      for (const s of secs) {
        if (s.id === wState.currentSectionId) break;
        const html = s.content_html || "";
        tIdx += (html.match(/data-acad-type="table"/g) || []).length;
        fIdx += (html.match(/data-acad-type="figure"/g) || []).length;
      }
    }
    container.querySelectorAll(".writer-acad-block").forEach((el) => {
      const tp = el.getAttribute("data-acad-type");
      const numEl = el.querySelector(".writer-acad-num");
      if (!numEl) return;
      if (tp === "table") {
        tIdx += 1;
        numEl.textContent = isEn ? `Table ${tIdx}.` : `表${tIdx}`;
      } else if (tp === "figure") {
        fIdx += 1;
        numEl.textContent = isEn ? `Figure ${fIdx}.` : `图${fIdx}`;
      }
    });
  }

  function insertAcademicElementIntoCanvas(blockEl, targetCanvas) {
    const cvs = targetCanvas || getTargetCanvasForInsert();
    if (!cvs) {
      toast("请先新建或打开一篇论文草稿", "error");
      return;
    }
    pushHistorySnapshot();
    const range = _resolveCanvasForRange(wState.lastRange, $("writerSectionsContainer")) === cvs ? wState.lastRange : null;
    const afterP = document.createElement("p");
    afterP.innerHTML = "<br>";
    if (range) {
      let anchor = range.endContainer.nodeType === 1 ? range.endContainer : range.endContainer.parentElement;
      while (anchor && anchor.parentElement !== cvs) anchor = anchor.parentElement;
      if (anchor && anchor.parentElement === cvs) {
        anchor.after(blockEl, afterP);
      } else {
        cvs.appendChild(blockEl);
        cvs.appendChild(afterP);
      }
    } else {
      cvs.appendChild(blockEl);
      cvs.appendChild(afterP);
    }
    renumberAcademicBlocks();
    scheduleAutosave(cvs.dataset.secId);
    pushHistorySnapshot();
  }

  function deleteAcademicBlock(blockEl, canvas) {
    if (!blockEl || !canvas) return;
    pushHistorySnapshot();
    blockEl.remove();
    renumberAcademicBlocks();
    scheduleAutosave(canvas.dataset.secId);
    pushHistorySnapshot();
    toast("已移除图表块并自动重排全文编号", "info");
  }

  function openEditAcademicBlock(blockEl, canvas) {
    const tp = blockEl.getAttribute("data-acad-type");
    const data = _decodeBlockJson(blockEl.getAttribute("data-block-json") || "");
    if (!data) return;
    _acadEditTarget = { blockEl, canvas, type: tp };
    if (tp === "table") openTableModal(data);
    else if (tp === "figure") openFigureModal(data);
  }

  function renderTblGridEditor() {
    const wrap = $("writerTblGridWrap");
    if (!wrap) return;
    const headers = _tblDraft.headers;
    const rows = _tblDraft.rows;
    let html = '<table class="writer-acad-edit-tbl"><thead><tr>';
    headers.forEach((h, ci) => {
      html += `<th><input type="text" data-tbl-h="${ci}" value="${escapeHtml(h)}" placeholder="表头${ci + 1}" /></th>`;
    });
    html += "</tr></thead><tbody>";
    rows.forEach((r, ri) => {
      html += "<tr>";
      headers.forEach((_, ci) => {
        html += `<td><input type="text" data-tbl-r="${ri}" data-tbl-c="${ci}" value="${escapeHtml((r && r[ci]) || "")}" /></td>`;
      });
      html += "</tr>";
    });
    html += "</tbody></table>";
    wrap.innerHTML = html;
    wrap.querySelectorAll("input[data-tbl-h]").forEach((inp) => {
      inp.addEventListener("input", () => {
        _tblDraft.headers[Number(inp.dataset.tblH)] = inp.value;
      });
    });
    wrap.querySelectorAll("input[data-tbl-r]").forEach((inp) => {
      inp.addEventListener("input", () => {
        const ri = Number(inp.dataset.tblR);
        const ci = Number(inp.dataset.tblC);
        if (!_tblDraft.rows[ri]) _tblDraft.rows[ri] = [];
        _tblDraft.rows[ri][ci] = inp.value;
      });
    });
  }

  function openTableModal(existingData) {
    if (!wState.currentMs) return toast("请先新建或打开一篇论文草稿", "error");
    if (existingData) {
      $("writerTableModalTitle").textContent = "编辑规范学术三线表";
      $("btnWriterTblSave").textContent = "保存修改";
      $("writerTblTitle").value = existingData.title || "";
      $("writerTblSource").value = existingData.source || "";
      $("writerTblNote").value = existingData.note || "";
      _tblDraft = {
        headers: (existingData.headers || ["列1", "列2"]).slice(),
        rows: (existingData.rows || [["", ""]]).map((r) => r.slice()),
      };
    } else {
      _acadEditTarget = null;
      $("writerTableModalTitle").textContent = "插入规范学术三线表";
      $("btnWriterTblSave").textContent = "插入三线表";
      $("writerTblTitle").value = "";
      $("writerTblSource").value = "";
      $("writerTblNote").value = "";
      _tblDraft = {
        headers: ["项目", "年份", "统计值", "备注"],
        rows: [["", "", "", ""], ["", "", "", ""]],
      };
    }
    if ($("writerTblPaste")) $("writerTblPaste").value = "";
    renderTblGridEditor();
    $("writerTableModal")?.classList.remove("hidden");
  }

  async function populateProjectImageSelect(currentSrc) {
    const sel = $("writerFigProjectImg");
    if (!sel) return;
    sel.innerHTML = '<option value="">— 选择本项目已导入的图像文献 —</option>';
    const pid = wState.projectId;
    if (!pid) return;
    try {
      const res = await api(`/api/projects/${encodeURIComponent(pid)}/documents?summary=1`);
      const docs = (res.documents || []).filter((d) => String(d.mime_type || "").toLowerCase().startsWith("image/") && d.has_file);
      sel._imgDocs = docs;
      docs.forEach((d) => {
        const opt = document.createElement("option");
        opt.value = `/api/documents/${d.id}/file`;
        opt.textContent = d.title || d.filename || d.id;
        if (currentSrc && opt.value === currentSrc) opt.selected = true;
        sel.appendChild(opt);
      });
    } catch (_) {}
  }

  function setFigurePreview(src) {
    _figDraftSrc = src || "";
    const wrap = $("writerFigPreviewWrap");
    const img = $("writerFigPreviewImg");
    if (!wrap || !img) return;
    if (_figDraftSrc) {
      img.src = _figDraftSrc;
      wrap.classList.remove("hidden");
    } else {
      img.removeAttribute("src");
      wrap.classList.add("hidden");
    }
  }

  async function openFigureModal(existingData) {
    if (!wState.currentMs) return toast("请先新建或打开一篇论文草稿", "error");
    if ($("writerFigFile")) $("writerFigFile").value = "";
    if (existingData) {
      $("writerFigureModalTitle").textContent = "编辑规范学术插图";
      $("btnWriterFigSave").textContent = "保存修改";
      $("writerFigTitle").value = existingData.title || "";
      $("writerFigSource").value = existingData.source || "";
      $("writerFigNote").value = existingData.note || "";
      $("writerFigWidth").value = String(existingData.width_pct || 75);
      setFigurePreview(existingData.src || "");
    } else {
      _acadEditTarget = null;
      $("writerFigureModalTitle").textContent = "插入规范学术插图";
      $("btnWriterFigSave").textContent = "插入插图";
      $("writerFigTitle").value = "";
      $("writerFigSource").value = "";
      $("writerFigNote").value = "";
      $("writerFigWidth").value = "75";
      setFigurePreview("");
    }
    $("writerFigureModal")?.classList.remove("hidden");
    await populateProjectImageSelect(existingData ? existingData.src : "");
  }


  function bindEvents() {
    if (wState.initialized) return;
    wState.initialized = true;

    $("writerMsSelect")?.addEventListener("change", (e) => openManuscript(e.target.value));
    $("btnWriterNewMs")?.addEventListener("click", openNewManuscriptModal);
    $("btnWriterNewMsEmpty")?.addEventListener("click", openNewManuscriptModal);
    $("btnWriterDelMs")?.addEventListener("click", deleteCurrentManuscript);
    $("btnWriterExportDocx")?.addEventListener("click", exportDocx);

    $("writerCiteStyle")?.addEventListener("change", async () => {
      await saveManuscriptMeta();
      await loadMaterials();
    });
    $("writerDocxPreset")?.addEventListener("change", () => saveManuscriptMeta());

    $("btnWriterToggleMeta")?.addEventListener("click", () => {
      wState.metaOpen = !wState.metaOpen;
      $("writerMetaCard")?.classList.toggle("hidden", !wState.metaOpen);
    });
    $("btnWriterSaveMeta")?.addEventListener("click", () => {
      saveManuscriptMeta();
      wState.metaOpen = false;
      $("writerMetaCard")?.classList.add("hidden");
    });

    $("btnWriterToggleTypo")?.addEventListener("click", () => {
      wState.typoOpen = !wState.typoOpen;
      $("writerTypoBar")?.classList.toggle("hidden", !wState.typoOpen);
      $("btnWriterToggleTypo")?.classList.toggle("active", wState.typoOpen);
    });
    $("writerFontCn")?.addEventListener("change", onTypographyChanged);
    $("writerFontEn")?.addEventListener("change", onTypographyChanged);
    $("writerFontSize")?.addEventListener("change", onTypographyChanged);
    $("writerLineHeight")?.addEventListener("change", onTypographyChanged);
    $("writerAutoIbid")?.addEventListener("change", onTypographyChanged);
    $("writerFirstIndent")?.addEventListener("change", onTypographyChanged);

    $("btnWriterUndo")?.addEventListener("click", performUndo);
    $("btnWriterRedo")?.addEventListener("click", performRedo);

    $("writerBlockStyle")?.addEventListener("change", (e) => {
      const tag = e.target.value;
      if (["P", "H2", "H3", "BLOCKQUOTE"].includes(tag)) {
        applyFormatCmd("formatBlock", tag);
      }
    });

    $("btnWriterViewMode")?.addEventListener("click", async () => {
      await flushSave();
      wState.viewMode = wState.viewMode === "continuous" ? "single" : "continuous";
      const btn = $("btnWriterViewMode");
      if (btn) {
        const isCont = wState.viewMode === "continuous";
        btn.textContent = isCont ? "连贯视图" : "单章视图";
        btn.classList.toggle("active", isCont);
        btn.title = isCont ? "当前为全篇章节连贯显示，点击可切换为单章视图" : "当前为单章独立显示，点击可切换为连贯视图";
      }
      renderEditor();
    });

    $("btnWriterBoardToggle")?.addEventListener("click", async () => {
      await flushSave();
      wState.boardOpen = !wState.boardOpen;
      $("btnWriterBoardToggle")?.classList.toggle("active", wState.boardOpen);
      renderEditor();
    });

    $("btnWriterVerifyQuotes")?.addEventListener("click", openQuoteVerifyModal);
    $("btnWriterAiAssist")?.addEventListener("click", openAiAssistModal);

    function syncWriterLayoutUI() {
      const bodyEl = $("writerBody");
      if (bodyEl) {
        bodyEl.classList.toggle("outline-collapsed", !!wState.outlineCollapsed);
        bodyEl.classList.toggle("repo-collapsed", !!wState.repoCollapsed);
        bodyEl.classList.toggle("focus-mode", !!wState.focusMode);
      }
      $("btnWriterToggleOutline")?.classList.toggle("active", !wState.focusMode && !wState.outlineCollapsed);
      $("btnWriterToggleRepo")?.classList.toggle("active", !wState.focusMode && !wState.repoCollapsed);
      $("btnWriterFocus")?.classList.toggle("active", !!wState.focusMode);
    }

    function applyWriterZoom(pct, persist) {
      const clamped = Math.max(85, Math.min(300, Math.round((Number(pct) || 100) / 5) * 5));
      const scale = clamped / 100;
      wState.zoomPct = clamped;
      const paper = $("writerPaper");
      if (paper) {
        paper.removeAttribute("data-page-size");
        paper.style.setProperty("--writer-page-scale", String(scale));
        const widthPx = Math.round(800 * Math.min(scale, 1.55));
        paper.style.maxWidth = `${widthPx}px`;
        const padV = Math.round(36 * Math.min(scale, 1.35));
        const padH = Math.round(46 * Math.min(scale, 1.35));
        paper.style.padding = `${padV}px ${padH}px ${padV}px`;
      }
      const slider = $("writerZoomSlider");
      if (slider && Number(slider.value) !== clamped) slider.value = String(clamped);
      const valEl = $("writerZoomVal");
      if (valEl) valEl.textContent = `${clamped}%`;
      applyTypographyToAllCanvases();
      if (persist) {
        try { localStorage.setItem("doculab_writer_zoom_pct", String(clamped)); } catch (_) {}
      }
    }

    function applyWriterRepoWidth(px, persist) {
      const bodyEl = $("writerBody");
      const maxW = Math.max(300, Math.min(680, Math.floor(window.innerWidth * 0.55)));
      const clamped = Math.max(240, Math.min(maxW, Math.round(Number(px) || 342)));
      if (bodyEl) bodyEl.style.setProperty("--writer-repo-width", `${clamped}px`);
      if (persist) {
        try { localStorage.setItem("doculab_writer_repo_width", String(clamped)); } catch (_) {}
      }
    }

    try {
      wState.outlineCollapsed = localStorage.getItem("doculab_writer_outline_collapsed") === "1";
      wState.repoCollapsed = localStorage.getItem("doculab_writer_repo_collapsed") === "1";
      const savedZoom = localStorage.getItem("doculab_writer_zoom_pct");
      applyWriterZoom(savedZoom ? Number(savedZoom) : 100, false);
      const savedRepoW = localStorage.getItem("doculab_writer_repo_width");
      if (savedRepoW) applyWriterRepoWidth(Number(savedRepoW), false);
    } catch (_) {
      applyWriterZoom(100, false);
    }
    syncWriterLayoutUI();

    $("btnWriterToggleOutline")?.addEventListener("click", () => {
      if (wState.focusMode) {
        wState.focusMode = false;
        wState.outlineCollapsed = false;
      } else {
        wState.outlineCollapsed = !wState.outlineCollapsed;
      }
      try { localStorage.setItem("doculab_writer_outline_collapsed", wState.outlineCollapsed ? "1" : "0"); } catch (_) {}
      syncWriterLayoutUI();
    });

    $("btnWriterToggleRepo")?.addEventListener("click", () => {
      if (wState.focusMode) {
        wState.focusMode = false;
        wState.repoCollapsed = false;
      } else {
        wState.repoCollapsed = !wState.repoCollapsed;
      }
      try { localStorage.setItem("doculab_writer_repo_collapsed", wState.repoCollapsed ? "1" : "0"); } catch (_) {}
      syncWriterLayoutUI();
    });

    $("btnWriterFocus")?.addEventListener("click", () => {
      wState.focusMode = !wState.focusMode;
      syncWriterLayoutUI();
    });

    $("writerZoomSlider")?.addEventListener("input", (e) => {
      applyWriterZoom(Number(e.target.value), true);
    });
    $("btnWriterZoomOut")?.addEventListener("click", () => {
      applyWriterZoom((wState.zoomPct || 100) - 10, true);
    });
    $("btnWriterZoomIn")?.addEventListener("click", () => {
      applyWriterZoom((wState.zoomPct || 100) + 10, true);
    });
    $("writerZoomVal")?.addEventListener("dblclick", () => {
      applyWriterZoom(100, true);
    });

    $("btnWriterInsertTable")?.addEventListener("click", () => openTableModal(null));
    $("btnWriterInsertFigure")?.addEventListener("click", () => openFigureModal(null));
    $("btnWriterTblCancel")?.addEventListener("click", () => $("writerTableModal")?.classList.add("hidden"));
    $("btnWriterFigCancel")?.addEventListener("click", () => $("writerFigureModal")?.classList.add("hidden"));

    $("btnWriterTblAddRow")?.addEventListener("click", () => {
      _tblDraft.rows.push(new Array(_tblDraft.headers.length).fill(""));
      renderTblGridEditor();
    });
    $("btnWriterTblDelRow")?.addEventListener("click", () => {
      if (_tblDraft.rows.length > 1) { _tblDraft.rows.pop(); renderTblGridEditor(); }
    });
    $("btnWriterTblAddCol")?.addEventListener("click", () => {
      if (_tblDraft.headers.length >= 10) return toast("三线表建议不超过 10 列", "info");
      _tblDraft.headers.push(`列${_tblDraft.headers.length + 1}`);
      _tblDraft.rows.forEach((r) => r.push(""));
      renderTblGridEditor();
    });
    $("btnWriterTblDelCol")?.addEventListener("click", () => {
      if (_tblDraft.headers.length > 2) {
        _tblDraft.headers.pop();
        _tblDraft.rows.forEach((r) => r.pop());
        renderTblGridEditor();
      }
    });
    $("btnWriterTblParsePaste")?.addEventListener("click", () => {
      const raw = ($("writerTblPaste")?.value || "").trim();
      if (!raw) return toast("请先在上方粘贴从 Excel 或表格软件复制的内容", "info");
      const lines = raw.split(/\r?\n/).filter((l) => l.trim().length > 0);
      if (!lines.length) return;
      const sep = lines[0].includes("\t") ? "\t" : ",";
      const parsed = lines.map((l) => l.split(sep).map((c) => c.trim()));
      const maxCols = Math.min(10, Math.max(2, ...parsed.map((r) => r.length)));
      _tblDraft.headers = parsed[0].slice(0, maxCols);
      while (_tblDraft.headers.length < maxCols) _tblDraft.headers.push(`列${_tblDraft.headers.length + 1}`);
      _tblDraft.rows = parsed.slice(1).map((r) => {
        const row = r.slice(0, maxCols);
        while (row.length < maxCols) row.push("");
        return row;
      });
      if (!_tblDraft.rows.length) _tblDraft.rows = [new Array(maxCols).fill("")];
      renderTblGridEditor();
      toast(`已解析 ${_tblDraft.rows.length} 行 × ${maxCols} 列数据`, "success");
    });

    $("btnWriterTblSave")?.addEventListener("click", () => {
      const data = {
        title: ($("writerTblTitle")?.value || "").trim(),
        headers: _tblDraft.headers.slice(),
        rows: _tblDraft.rows.map((r) => r.slice()),
        source: ($("writerTblSource")?.value || "").trim(),
        note: ($("writerTblNote")?.value || "").trim(),
      };
      const newEl = buildAcademicTableElement(data);
      if (_acadEditTarget && _acadEditTarget.blockEl && _acadEditTarget.canvas) {
        pushHistorySnapshot();
        _acadEditTarget.blockEl.replaceWith(newEl);
        renumberAcademicBlocks();
        scheduleAutosave(_acadEditTarget.canvas.dataset.secId);
        pushHistorySnapshot();
        _acadEditTarget = null;
        toast("三线表已更新", "success");
      } else {
        insertAcademicElementIntoCanvas(newEl, null);
        toast("已插入规范三线表", "success");
      }
      $("writerTableModal")?.classList.add("hidden");
    });

    $("writerFigFile")?.addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      if (file.size > 12 * 1024 * 1024) return toast("单张图片不能超过 12MB", "error");
      const reader = new FileReader();
      reader.onload = async () => {
        try {
          const res = await api("/api/writer/media", {
            method: "POST",
            body: JSON.stringify({ filename: file.name, mime_type: file.type || "image/png", data_b64: String(reader.result || "") }),
          });
          setFigurePreview(res.url);
          if ($("writerFigProjectImg")) $("writerFigProjectImg").value = "";
          if (!$("writerFigTitle").value.trim()) {
            $("writerFigTitle").value = file.name.replace(/\.[^.]+$/, "");
          }
          toast("图片已上传并保存到本地工作区", "success");
        } catch (err) {
          toast(`图片上传失败：${err.message}`, "error");
        }
      };
      reader.readAsDataURL(file);
    });

    $("writerFigProjectImg")?.addEventListener("change", (e) => {
      const url = e.target.value;
      if (!url) return;
      setFigurePreview(url);
      const docs = e.target._imgDocs || [];
      const docObj = docs.find((d) => `/api/documents/${d.id}/file` === url);
      if (docObj) {
        if (!$("writerFigTitle").value.trim()) $("writerFigTitle").value = docObj.title || "";
        const bibs = (wState.materials && wState.materials.bibliography) || [];
        const matchedBib = bibs.find((b) => b.doc_id === docObj.id);
        if (matchedBib && matchedBib.formatted_text && !$("writerFigSource").value.trim()) {
          $("writerFigSource").value = matchedBib.formatted_text;
        }
      }
    });

    $("btnWriterFigSave")?.addEventListener("click", () => {
      if (!_figDraftSrc) return toast("请先上传本地图片或选择本项目史料图片", "error");
      const data = {
        src: _figDraftSrc,
        title: ($("writerFigTitle")?.value || "").trim(),
        width_pct: Number($("writerFigWidth")?.value || 75),
        source: ($("writerFigSource")?.value || "").trim(),
        note: ($("writerFigNote")?.value || "").trim(),
      };
      const newEl = buildAcademicFigureElement(data);
      if (_acadEditTarget && _acadEditTarget.blockEl && _acadEditTarget.canvas) {
        pushHistorySnapshot();
        _acadEditTarget.blockEl.replaceWith(newEl);
        renumberAcademicBlocks();
        scheduleAutosave(_acadEditTarget.canvas.dataset.secId);
        pushHistorySnapshot();
        _acadEditTarget = null;
        toast("插图已更新", "success");
      } else {
        insertAcademicElementIntoCanvas(newEl, null);
        toast("已插入规范学术插图", "success");
      }
      $("writerFigureModal")?.classList.add("hidden");
    });

    const repoResizer = $("writerRepoResizer");
    if (repoResizer) {
      let dragging = false;
      let startX = 0;
      let startWidth = 342;
      repoResizer.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        const pane = $("writerRepoPane");
        if (!pane || wState.repoCollapsed || wState.focusMode) return;
        dragging = true;
        startX = e.clientX;
        startWidth = pane.getBoundingClientRect().width || 342;
        repoResizer.classList.add("dragging");
        document.body.classList.add("writer-resizing");
        e.preventDefault();
      });
      window.addEventListener("mousemove", (e) => {
        if (!dragging) return;
        applyWriterRepoWidth(startWidth + (startX - e.clientX), false);
      });
      window.addEventListener("mouseup", () => {
        if (!dragging) return;
        dragging = false;
        repoResizer.classList.remove("dragging");
        document.body.classList.remove("writer-resizing");
        const pane = $("writerRepoPane");
        if (pane) applyWriterRepoWidth(pane.getBoundingClientRect().width, true);
      });
      repoResizer.addEventListener("dblclick", () => {
        applyWriterRepoWidth(342, false);
        try { localStorage.removeItem("doculab_writer_repo_width"); } catch (_) {}
      });
    }

    $("btnWriterAddSec")?.addEventListener("click", addNewSection);

    document.querySelectorAll("[data-wfmt]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const action = btn.dataset.wfmt;
        if (action === "p") applyFormatCmd("formatBlock", "P");
        else if (action === "h2") applyFormatCmd("formatBlock", "H2");
        else if (action === "h3") applyFormatCmd("formatBlock", "H3");
        else if (action === "quote") applyFormatCmd("formatBlock", "BLOCKQUOTE");
        else if (action === "bold") applyFormatCmd("bold");
        else if (action === "italic") applyFormatCmd("italic");
        else if (action === "underline") applyFormatCmd("underline");
        else if (action === "fn") openFootnoteModal(null);
      });
    });

    document.querySelectorAll(".writer-repo-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        wState.activeRepoTab = btn.dataset.rtab;
        document.querySelectorAll(".writer-repo-tab").forEach((b) =>
          b.classList.toggle("active", b.dataset.rtab === wState.activeRepoTab)
        );
        if (wState.activeRepoTab === "phrases") loadPhrases();
        else renderMaterials();
      });
    });

    document.querySelectorAll(".writer-subfilter-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        wState.repoKindFilter = btn.dataset.kind || "all";
        document.querySelectorAll(".writer-subfilter-pill").forEach((b) =>
          b.classList.toggle("active", (b.dataset.kind || "all") === wState.repoKindFilter)
        );
        renderMaterials();
      });
    });

    $("writerRepoProjectScope")?.addEventListener("change", (e) => {
      wState.repoProjectScope = e.target.value || "__CURRENT__";
      wState.expandedRepoGroups.clear();
      wState.repoGroupsInitialized = false;
      loadMaterials();
      loadPhrases();
    });

    let repoSearchTimer = null;
    $("writerRepoSearchInput")?.addEventListener("input", (e) => {
      wState.repoQuery = e.target.value.trim();
      if (repoSearchTimer) clearTimeout(repoSearchTimer);
      repoSearchTimer = setTimeout(() => {
        if (wState.activeRepoTab === "phrases") loadPhrases();
        else loadMaterials();
      }, 260);
    });

    $("writerRepoUncitedOnly")?.addEventListener("change", (e) => {
      wState.uncitedOnly = !!e.target.checked;
      renderMaterials();
    });

    $("writerPhraseCatFilter")?.addEventListener("change", (e) => {
      wState.phraseCategory = e.target.value;
      loadPhrases();
    });
    $("btnWriterAddPhrase")?.addEventListener("click", () => openNewPhraseModal(""));

    // Modals
    $("btnWriterNewMsCancel")?.addEventListener("click", () => $("writerNewMsModal")?.classList.add("hidden"));
    $("btnWriterNewMsOk")?.addEventListener("click", confirmCreateManuscript);
    $("btnWriterFnCancel")?.addEventListener("click", () => $("writerFnModal")?.classList.add("hidden"));
    $("btnWriterFnOk")?.addEventListener("click", confirmFootnoteModal);
    $("btnFnShowLibPick")?.addEventListener("click", () => {
      $("writerFnManualPanel")?.classList.add("hidden");
      $("writerFnLibPanel")?.classList.toggle("hidden");
      populateFnLibDocSelect();
    });
    $("btnFnShowManual")?.addEventListener("click", () => {
      $("writerFnLibPanel")?.classList.add("hidden");
      $("writerFnManualPanel")?.classList.toggle("hidden");
    });
    $("btnWriterFnInsertLib")?.addEventListener("click", insertLibSourceIntoFn);
    $("btnWriterFnInsertManual")?.addEventListener("click", insertManualSourceIntoFn);
    $("btnTracePrevPage")?.addEventListener("click", () => stepTracePdfPage(-1));
    $("btnTraceNextPage")?.addEventListener("click", () => stepTracePdfPage(1));
    $("btnWriterNewPhraseCancel")?.addEventListener("click", () => $("writerNewPhraseModal")?.classList.add("hidden"));
    $("btnWriterNewPhraseOk")?.addEventListener("click", confirmCreatePhrase);

    $("btnWriterTraceClose")?.addEventListener("click", () => $("writerTraceModal")?.classList.add("hidden"));
    $("btnWriterTraceEditFn")?.addEventListener("click", () => {
      $("writerTraceModal")?.classList.add("hidden");
      if (wState.traceFnId) openFootnoteModal(wState.traceFnId);
    });

    $("btnWriterVerifyClose")?.addEventListener("click", () => $("writerVerifyModal")?.classList.add("hidden"));

    $("btnWriterAiClose")?.addEventListener("click", () => $("writerAiModal")?.classList.add("hidden"));
    $("btnWriterAiRun")?.addEventListener("click", runAiAssist);
    $("btnWriterAiApply")?.addEventListener("click", applyAiResultToEditor);
    $("btnWriterAiCopy")?.addEventListener("click", () => {
      if (!wState.aiLastResult) return;
      navigator.clipboard?.writeText(wState.aiLastResult).then(() => notify("已复制到剪贴板"));
    });

    document.addEventListener("keydown", (e) => {
      const view = $("view-writer");
      if (!view || !view.classList.contains("active")) return;
      const mod = e.metaKey || e.ctrlKey;
      if (!mod) return;
      const k = e.key.toLowerCase();
      if (k === "s") {
        e.preventDefault();
        flushSave();
        return;
      }
      // Only intercept Undo/Redo when focus is inside the editor (not in modal inputs/textareas)
      const ae = document.activeElement;
      const inPlainField = ae && (ae.tagName === "INPUT" || ae.tagName === "TEXTAREA");
      if (inPlainField) return;
      if (k === "z" && !e.shiftKey) {
        e.preventDefault();
        performUndo();
      } else if ((k === "z" && e.shiftKey) || k === "y") {
        e.preventDefault();
        performRedo();
      }
    });
  }

  const btnExpandAll = document.getElementById("btnWriterRepoExpandAll");
  if (btnExpandAll) {
    btnExpandAll.addEventListener("click", () => {
      const allGroups = document.querySelectorAll("#writerRepoList .writer-mat-group");
      const anyClosed = Array.from(allGroups).some((g) => !g.classList.contains("expanded"));
      allGroups.forEach((g) => {
        const body = g.querySelector(".writer-mat-group-body");
        const head = g.querySelector(".writer-mat-group-head");
        const chev = g.querySelector(".writer-mat-group-chev");
        if (!body || !head) return;
        g.classList.toggle("expanded", anyClosed);
        body.classList.toggle("hidden", !anyClosed);
        if (chev) chev.textContent = anyClosed ? "▾" : "▸";
        head.setAttribute("aria-expanded", anyClosed ? "true" : "false");
      });
      btnExpandAll.textContent = anyClosed ? "全部收起" : "全部展开";
    });
  }

  window.DocuLabWriterBridge = {
    getContext() {
      const ms = wState.currentMs;
      const secs = (ms && ms.sections) || [];
      const activeSec = secs.find((s) => s.id === wState.currentSectionId) || secs[0] || null;
      return {
        manuscriptId: ms ? ms.id : "",
        sectionId: activeSec ? activeSec.id : "",
        sectionTitle: activeSec ? activeSec.title : "",
      };
    },
    flushSave,
    async reloadManuscript() {
      if (wState.currentMs && wState.currentMs.id) {
        await openManuscript(wState.currentMs.id);
      }
    },
  };

  window.DocuLabWriter = {
    onViewActivated(projectId) {
      bindEvents();
      loadProjectManuscripts(projectId || "");
    },
    flushSave,
    saveQuickPhrase(text, projectId, sourceDocId) {
      return apiReq("/api/phrases", {
        method: "POST",
        body: JSON.stringify({
          text,
          project_id: "",
          category: "analysis",
          source_doc_id: sourceDocId || "",
          is_global: true,
        }),
      });
    },
  };
})();
