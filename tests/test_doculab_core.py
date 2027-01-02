"""
DocuLab Core Automated Regression Suite (Python stdlib unittest — zero third-party deps).
Covers:
  1. Local HTTP security (Host DNS-rebinding block, cross-origin write block, CSP/security headers,
     API key masking & runtime hydration, path traversal blocking, JSON body size limit).
  2. SQLite stability & persistence (WAL mode, busy_timeout, quick_check integrity,
     persistent empty custom folders, rename/dissolve without touching filename/file_relpath,
     text annotations CRUD).
  3. Academic citations & Obsidian export (strict Chicago 17th italics/authors/editors/DOI,
     《历史研究》 Chinese rules, auto-language detection, Markdown bold/highlight/comment export).
"""

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path


class DocuLabCoreTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        os.environ["DOCULAB_DATA_DIR"] = cls._tmpdir.name

        from core import citation_formatter, obsidian_exporter, server, storage

        cls.storage = storage
        cls.citation = citation_formatter
        cls.obsidian = obsidian_exporter
        cls.server_mod = server

        # Point storage module paths cleanly at isolated temp dir
        td = Path(cls._tmpdir.name)
        storage.DATA_DIR = td
        storage.UPLOADS_DIR = td / "uploads"
        storage.DB_PATH = td / "doculab.db"
        storage._DB_WAL_INITIALIZED.clear()
        storage.init_db()

        cls.httpd = server.create_server("127.0.0.1", 0)
        cls.port = cls.httpd.server_address[1]
        cls._thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls._thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls._tmpdir.cleanup()

    def _request(self, method: str, path: str, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = {"Host": f"127.0.0.1:{self.port}"}
        if headers:
            hdrs.update(headers)
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json; charset=utf-8")
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            data = raw
        return resp.status, resp_headers, data

    # ---------------- 1. Security Tests ----------------

    def test_01_security_headers_and_health(self) -> None:
        status, hdrs, data = self._request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(data.get("ok"))
        self.assertTrue(data.get("db_integrity_ok"))
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertEqual(hdrs.get("x-frame-options"), "DENY")
        csp = hdrs.get("content-security-policy", "")
        self.assertIn("script-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)

    def test_02_dns_rebinding_host_blocked(self) -> None:
        status, _hdrs, _data = self._request(
            "GET", "/api/health", headers={"Host": "evil.attacker.com:8765"}
        )
        self.assertEqual(status, 403)

    def test_03_cross_origin_write_blocked_and_local_allowed(self) -> None:
        status, _hdrs, _data = self._request(
            "POST",
            "/api/projects",
            body={"name": "Malicious"},
            headers={"Origin": "https://evil.example.com"},
        )
        self.assertEqual(status, 403)

        status_null, _, _ = self._request(
            "POST",
            "/api/projects",
            body={"name": "NullOrigin"},
            headers={"Origin": "null"},
        )
        self.assertEqual(status_null, 403)

        status_ok, _, data_ok = self._request(
            "POST",
            "/api/projects",
            body={"name": "LocalOriginProject"},
            headers={"Origin": f"http://127.0.0.1:{self.port}"},
        )
        self.assertEqual(status_ok, 200)
        self.assertEqual(data_ok["project"]["name"], "LocalOriginProject")

    def test_04_api_key_masking_and_preservation(self) -> None:
        secret = "sk-live-secret-998877665544"
        status, _, saved = self._request(
            "POST",
            "/api/providers",
            body={
                "id": "openai",
                "name": "OpenAI",
                "api_type": "openai",
                "base_url": "https://api.openai.com/v1",
                "api_key": secret,
                "enabled": True,
                "models": [{"id": "gpt-4o", "name": "GPT-4o", "vision": True}],
            },
        )
        self.assertEqual(status, 200)
        prov = saved["provider"]
        self.assertTrue(prov["has_api_key"])
        self.assertNotIn(secret, prov["api_key"])
        self.assertIn("••••", prov["api_key"])

        # GET /api/providers must never leak plaintext api_key
        st_list, _, list_data = self._request("GET", "/api/providers")
        self.assertEqual(st_list, 200)
        oa = next(p for p in list_data["providers"] if p["id"] == "openai")
        self.assertTrue(oa["has_api_key"])
        self.assertNotIn(secret, oa["api_key"])

        # Re-saving with the masked key must preserve the real key in SQLite
        st_resave, _, _ = self._request(
            "POST",
            "/api/providers",
            body={**oa, "name": "OpenAI Renamed"},
        )
        self.assertEqual(st_resave, 200)
        real_row = self.storage.get_provider("openai")
        self.assertEqual(real_row["api_key"], secret)

        # Runtime hydration restores real key when masked payload is passed
        hydrated = self.storage.resolve_provider_for_runtime(oa)
        self.assertEqual(hydrated["api_key"], secret)

        # Explicitly clearing api_key to "" removes it
        st_clear, _, cleared = self._request(
            "POST",
            "/api/providers",
            body={**oa, "api_key": ""},
        )
        self.assertEqual(st_clear, 200)
        self.assertFalse(cleared["provider"]["has_api_key"])
        self.assertEqual(self.storage.get_provider("openai")["api_key"], "")

    def test_05_upload_path_traversal_blocked(self) -> None:
        self.assertIsNone(self.storage.resolve_upload_path("/etc/passwd"))
        self.assertIsNone(self.storage.resolve_upload_path("../../etc/passwd"))
        # Valid file inside UPLOADS_DIR still resolves cleanly
        self.storage.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        sample = self.storage.UPLOADS_DIR / "safe_test.txt"
        sample.write_text("hello", encoding="utf-8")
        resolved = self.storage.resolve_upload_path("safe_test.txt")
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.resolve(), sample.resolve())

    def test_06_json_body_limit_rejected(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/api/projects")
        conn.putheader("Host", f"127.0.0.1:{self.port}")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(self.server_mod.MAX_JSON_BODY_BYTES + 1024))
        conn.endheaders()
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 413)

    # ---------------- 2. SQLite Stability & Custom Folders ----------------

    def test_07_sqlite_wal_and_integrity(self) -> None:
        conn = self.storage.get_conn()
        try:
            jm = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            bt = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
            fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(str(jm).lower(), "wal")
        self.assertGreaterEqual(int(bt), 15000)
        self.assertEqual(int(fk), 1)
        ok, msg = self.storage.check_db_integrity()
        self.assertTrue(ok, msg)

    def test_08_persistent_empty_folders_rename_and_dissolve(self) -> None:
        st, _, created = self._request("POST", "/api/projects", body={"name": "分类测试项目"})
        self.assertEqual(st, 200)
        pid = created["project"]["id"]

        # Create empty custom folder -> persists across reload
        st, _, f_res = self._request("POST", f"/api/projects/{pid}/folders", body={"name": "技术治理"})
        self.assertEqual(st, 200)
        self.assertIn("技术治理", f_res["project"]["custom_folders"])

        # Add standalone doc & imported-folder doc
        d1 = self.storage.create_document({
            "project_id": pid,
            "title": "Book A",
            "filename": "book_a.pdf",
            "file_relpath": "book_a.pdf",
        })
        d2 = self.storage.create_document({
            "project_id": pid,
            "title": "Book B",
            "filename": "研究现状/Book B.pdf",
            "file_relpath": "book_b.pdf",
        })

        # Drag d1 into custom folder
        st, _, upd = self._request("PUT", f"/api/documents/{d1['id']}", body={"custom_folder": "技术治理"})
        self.assertEqual(st, 200)
        self.assertEqual(upd["document"]["custom_folder"], "技术治理")
        self.assertEqual(upd["document"]["filename"], "book_a.pdf")

        # Rename custom folder -> d1 follows, filename untouched
        st, _, ren = self._request(
            "PUT",
            f"/api/projects/{pid}/folders",
            body={"old_name": "技术治理", "new_name": "知识社会"},
        )
        self.assertEqual(st, 200)
        self.assertIn("知识社会", ren["project"]["custom_folders"])
        self.assertNotIn("技术治理", ren["project"]["custom_folders"])
        self.assertEqual(self.storage.get_document(d1["id"])["custom_folder"], "知识社会")

        # Dissolve imported folder -> d2 preserved with __ROOT__, filename intact
        st, _, _ = self._request("POST", f"/api/projects/{pid}/folders/dissolve", body={"name": "研究现状"})
        self.assertEqual(st, 200)
        d2_after = self.storage.get_document(d2["id"])
        self.assertIsNotNone(d2_after)
        self.assertEqual(d2_after["custom_folder"], "__ROOT__")
        self.assertEqual(d2_after["filename"], "研究现状/Book B.pdf")

    # ---------------- 3. Strict Chicago 17th / 《历史研究》 & Annotations Export ----------------

    def test_09_chicago_17th_and_lishi_auto_language(self) -> None:
        # Foreign 2-author book
        b_en = self.citation.normalize_bib({
            "category": "book",
            "authors": "Gernot Böhme, Nico Stehr",
            "title": "The Knowledge Society: The Growing Impact of Scientific Knowledge on Social Relations",
            "place": "Boston",
            "publisher": "D. Reidel Publishing Company",
            "year": "1986",
        })
        self.assertFalse(self.citation.is_chinese_bib(b_en))
        self.assertEqual(
            self.citation.format_auto_bibliography(b_en),
            "Böhme, Gernot, and Nico Stehr. *The Knowledge Society: The Growing Impact of Scientific Knowledge on Social Relations*. D. Reidel Publishing Company, 1986.",
        )
        self.assertEqual(
            self.citation.format_auto_footnote(b_en, "42"),
            "Gernot Böhme and Nico Stehr, *The Knowledge Society: The Growing Impact of Scientific Knowledge on Social Relations* (D. Reidel Publishing Company, 1986), 42.",
        )

        # Foreign journal article with DOI
        b_art = self.citation.normalize_bib({
            "category": "article",
            "authors": "Allan Dafoe",
            "title": "On Technological Determinism",
            "journal": "Science, Technology, & Human Values",
            "volume": "40",
            "issue": "6",
            "year": "2015",
            "pages": "1047–1076",
            "doi": "10.1177/0162243915579283",
        })
        self.assertEqual(
            self.citation.format_auto_bibliography(b_art),
            'Dafoe, Allan. "On Technological Determinism." *Science, Technology, & Human Values* 40, no. 6 (2015): 1047–1076. https://doi.org/10.1177/0162243915579283.',
        )

        # Chinese book -> auto 《历史研究》
        b_zh = self.citation.normalize_bib({
            "category": "book",
            "authors": "陈寅恪",
            "title": "唐代政治史述论稿",
            "place": "北京",
            "publisher": "生活·读书·新知三联书店",
            "year": "2001",
        })
        self.assertTrue(self.citation.is_chinese_bib(b_zh))
        self.assertEqual(
            self.citation.format_auto_footnote(b_zh, "35"),
            "陈寅恪：《唐代政治史述论稿》，北京：生活·读书·新知三联书店，2001年，第35页。",
        )

    def test_10_text_annotations_and_obsidian_markdown_export(self) -> None:
        proj = self.storage.create_project({"name": "批注导出测试"})
        doc = self.storage.create_document({
            "project_id": proj["id"],
            "title": "测试史料",
            "segments": [
                {
                    "id": "page_1",
                    "original": "Frankfurt am Main 1812 Handelsverzeichnis.",
                    "translation": "1812年美因河畔法兰克福商业名录。",
                    "note": "",
                    "user_note": "",
                }
            ],
        })
        self.storage.upsert_text_annotation(
            doc["id"],
            {
                "segment_id": "page_1",
                "field": "original",
                "start_offset": 0,
                "end_offset": 9,
                "anchor_text": "Frankfurt",
                "is_bold": True,
                "highlight_color": "yellow",
                "comment": "重要商业城市",
            },
        )
        full_doc = self.storage.get_document(doc["id"])
        md = self.obsidian.generate_obsidian_markdown(full_doc, proj, template="reading", notes_only=True)
        self.assertIn("**Frankfurt**", md)
        self.assertIn("==", md)
        self.assertIn("%%重要商业城市%%", md)


    # ---------------- 4. Phase 2 Performance: Indexes, FTS5, Summary API & Gzip ----------------

    def test_11_sqlite_indexes_fts5_and_lightweight_entities(self) -> None:
        conn = self.storage.get_conn()
        try:
            idxs = {r["name"] for r in conn.execute("PRAGMA index_list(documents)").fetchall()}
        finally:
            conn.close()
        self.assertIn("idx_documents_project_created", idxs)

        proj = self.storage.create_project({"name": "千篇检索性能测试"})
        d_en = self.storage.create_document({
            "project_id": proj["id"],
            "title": "Cold War Technocracy",
            "segments": [
                {"id": "p1", "original": "Cybernetics and global technocracy in 1968.", "translation": "1968年的控制论与全球技术官僚。", "note": "", "user_note": "核心段落"}
            ],
            "entities": {"people": ["Norbert Wiener"], "places": ["Cambridge"]},
        })
        d_other = self.storage.create_document({
            "project_id": proj["id"],
            "title": "Unrelated Empty Doc",
            "segments": [],
            "entities": {},
        })

        # English FTS5 search
        res_en = self.storage.search_local_knowledge("technocracy", proj["id"])
        self.assertTrue(any(r["doc_id"] == d_en["id"] for r in res_en))
        self.assertFalse(any(r["doc_id"] == d_other["id"] for r in res_en))

        # Chinese substring search
        res_zh = self.storage.search_local_knowledge("技术官僚", proj["id"])
        self.assertTrue(any(r["doc_id"] == d_en["id"] for r in res_zh))

        # Lightweight entity aggregation skips empty-entity docs cleanly
        ent_res = self.storage.get_project_entities(proj["id"])
        names = [e["name"] for e in ent_res.get("entities", [])]
        self.assertIn("Norbert Wiener", names)

        # Delete document removes it from FTS5 index cleanly
        self.storage.delete_document(d_en["id"])
        res_after = self.storage.search_local_knowledge("technocracy", proj["id"])
        self.assertFalse(any(r["doc_id"] == d_en["id"] for r in res_after))

    def test_12_lightweight_summary_listing_and_gzip_static(self) -> None:
        proj = self.storage.create_project({"name": "轻量列表测试"})
        doc = self.storage.create_document({
            "project_id": proj["id"],
            "title": "Long Monograph",
            "segments": [
                {"id": "p1", "original": "Page 1 text", "translation": "第一页", "user_note": "重要笔记"},
                {"id": "p2", "original": "Page 2 text", "translation": "第二页", "user_note": ""},
            ],
        })
        st, _, data = self._request("GET", f"/api/documents?project_id={proj['id']}&summary=1")
        self.assertEqual(st, 200)
        item = next(d for d in data["documents"] if d["id"] == doc["id"])
        self.assertEqual(item["segment_count"], 2)
        self.assertEqual(item["noted_count"], 1)
        self.assertTrue(item["is_processed"])
        self.assertNotIn("segments", item)
        self.assertNotIn("chat_history", item)
        self.assertNotIn("annotations", item)

        # Verify gzip pre-compression on /app.js
        import gzip as _gzip
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/app.js", headers={"Host": f"127.0.0.1:{self.port}", "Accept-Encoding": "gzip"})
        resp = conn.getresponse()
        raw_gz = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertEqual(hdrs.get("content-encoding"), "gzip")
        decompressed = _gzip.decompress(raw_gz)
        self.assertLess(len(raw_gz), len(decompressed) // 2)


    def test_13_layer4_manuscripts_materials_and_docx_export(self) -> None:
        import io as _io
        import xml.etree.ElementTree as _ET
        import zipfile as _zipfile

        proj = self.storage.create_project({"name": "论文写作测试项目"})
        doc = self.storage.create_document({
            "project_id": proj["id"],
            "title": "Trade and Empire",
            "bib": {
                "category": "book",
                "authors": "Kenneth Pomeranz",
                "title": "The Great Divergence",
                "place": "Princeton",
                "publisher": "Princeton University Press",
                "year": "2000",
            },
            "segments": [
                {
                    "id": "seg_1",
                    "page_number": "42",
                    "original": "Coal and colonies mattered decisively.",
                    "translation": "煤炭与殖民地起到了决定性作用。",
                    "user_note": "可用于第一章关于生态制约的论证",
                }
            ],
        })
        self.storage.upsert_text_annotation(doc["id"], {
            "segment_id": "seg_1",
            "field": "translation",
            "start_offset": 0,
            "end_offset": 8,
            "anchor_text": "煤炭与殖民地",
            "highlight_color": "yellow",
            "comment": "核心论点摘录",
        })

        # 1. Verify 史料仓库 materials aggregation
        st, _, mats = self._request("GET", f"/api/projects/{proj['id']}/materials?style=chicago")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(mats["annotations"]), 1)
        self.assertGreaterEqual(len(mats["notes"]), 1)
        self.assertGreaterEqual(len(mats["excerpts"]), 1)
        self.assertGreaterEqual(len(mats["bibliography"]), 1)
        self.assertIn("*The Great Divergence*", mats["annotations"][0]["footnote_preview"])

        # 2. Create manuscript & verify starter sections
        st, _, created = self._request("POST", "/api/manuscripts", {
            "project_id": proj["id"],
            "title": "生态约束与近代早期分流",
            "author": "测试作者",
            "citation_style": "chicago",
            "docx_preset": "chicago_en",
        })
        self.assertEqual(st, 200)
        ms = created["manuscript"]
        self.assertEqual(len(ms["sections"]), 3)
        sec_id = ms["sections"][0]["id"]

        # 3. Save WYSIWYG content with live footnote & verify dynamic citation resolution
        html = (
            '<p>正如彭慕兰所指出的，“煤炭与殖民地起到了决定性作用。”'
            '<span class="fn-ref" data-fn-id="fn_a">[1]</span></p>'
            '<blockquote>Coal and colonies mattered decisively.'
            '<span class="fn-ref" data-fn-id="fn_b">[2]</span></blockquote>'
        )
        footnotes = {
            "fn_a": {"id": "fn_a", "doc_id": doc["id"], "page_number": "42", "segment_id": "seg_1", "custom_text": ""},
            "fn_b": {"id": "fn_b", "custom_text": "参见 *The Great Divergence*, 42."},
        }
        st, _, updated = self._request("PUT", f"/api/sections/{sec_id}", {
            "title": "引言：问题提出",
            "status": "draft",
            "content_html": html,
            "footnotes": footnotes,
        })
        self.assertEqual(st, 200)
        ms_u = updated["manuscript"]
        self.assertEqual(len(ms_u["rendered_footnotes"]), 2)
        self.assertEqual(ms_u["rendered_footnotes"][0]["number"], 1)
        self.assertIn("*The Great Divergence*", ms_u["rendered_footnotes"][0]["formatted_text"])
        self.assertEqual(len(ms_u["bibliography"]), 1)

        # 4. Export native .docx and validate OOXML structure, footnotes.xml, and italics
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(
            "GET",
            f"/api/manuscripts/{ms['id']}/export-docx?preset=chicago_en",
            headers={"Host": f"127.0.0.1:{self.port}"},
        )
        resp = conn.getresponse()
        docx_bytes = resp.read()
        ctype = resp.getheader("Content-Type") or ""
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertIn("wordprocessingml.document", ctype)
        self.assertGreater(len(docx_bytes), 1500)

        with _zipfile.ZipFile(_io.BytesIO(docx_bytes), "r") as zf:
            names = set(zf.namelist())
            for req_part in (
                "[Content_Types].xml",
                "_rels/.rels",
                "word/document.xml",
                "word/_rels/document.xml.rels",
                "word/styles.xml",
                "word/footnotes.xml",
                "word/footer1.xml",
                "word/settings.xml",
            ):
                self.assertIn(req_part, names)
                _ET.fromstring(zf.read(req_part))  # Must parse as valid XML
            doc_xml = zf.read("word/document.xml").decode("utf-8")
            fn_xml = zf.read("word/footnotes.xml").decode("utf-8")
            self.assertIn('w:footnoteReference w:id="1"', doc_xml)
            self.assertIn('w:footnoteReference w:id="2"', doc_xml)
            self.assertIn('w:footnote w:id="1"', fn_xml)
            self.assertIn("The Great Divergence", fn_xml)
            self.assertIn("<w:i/>", fn_xml)


    def test_14_v41_fonts_ibid_cross_paper_trace_and_verify(self) -> None:
        import io as _io
        import zipfile as _zipfile

        # 1. System fonts endpoint
        st, _, fonts = self._request("GET", "/api/system/fonts")
        self.assertEqual(st, 200)
        self.assertGreater(len(fonts.get("cjk_fonts", [])), 5)
        self.assertGreater(len(fonts.get("latin_fonts", [])), 3)

        proj = self.storage.create_project({"name": "v4.1深度写作测试"})
        doc1 = self.storage.create_document({
            "project_id": proj["id"],
            "title": "The Great Divergence",
            "bib": {
                "category": "book",
                "authors": "Kenneth Pomeranz",
                "title": "The Great Divergence: China, Europe, and the Making of the Modern World Economy",
                "place": "Princeton",
                "publisher": "Princeton University Press",
                "year": "2000",
            },
            "segments": [
                {
                    "id": "s1",
                    "page_number": "42",
                    "original": "Coal and colonies mattered decisively in the nineteenth century.",
                    "translation": "煤炭与殖民地在十九世纪起到了决定性作用。",
                    "user_note": "生态约束的核心论断",
                }
            ],
        })
        doc2 = self.storage.create_document({
            "project_id": proj["id"],
            "title": "明清江南市镇研究",
            "bib": {
                "category": "book",
                "authors": "樊树志",
                "title": "明清江南市镇探微",
                "place": "上海",
                "publisher": "复旦大学出版社",
                "year": "1990",
            },
            "segments": [
                {
                    "id": "s2",
                    "page_number": "18",
                    "original": "江南市镇在明代中叶以后迅速兴起。",
                    "translation": "",
                    "user_note": "市镇兴起节点",
                }
            ],
        })

        # Create Paper A and Paper B in same project
        _, _, ms_a_res = self._request("POST", "/api/manuscripts", {
            "project_id": proj["id"],
            "title": "论文A：生态分流",
            "citation_style": "chicago",
            "docx_preset": "chicago_en",
        })
        _, _, ms_b_res = self._request("POST", "/api/manuscripts", {
            "project_id": proj["id"],
            "title": "论文B：江南市镇",
            "citation_style": "lishi",
            "docx_preset": "lishi_journal",
        })
        ms_a = ms_a_res["manuscript"]
        ms_b = ms_b_res["manuscript"]

        # 2. Custom local typography & verify .docx styles.xml carries exact font & size
        st, _, ms_a_typo = self._request("PUT", f"/api/manuscripts/{ms_a['id']}", {
            "typography": {
                "font_cn": "华文中宋",
                "font_en": "Georgia",
                "font_size_pt": 14,
                "line_height": 1.75,
                "auto_ibid": True,
            }
        })
        self.assertEqual(st, 200)
        self.assertEqual(ms_a_typo["manuscript"]["typography"]["font_cn"], "华文中宋")

        # 3. Consecutive Ibid. + non-consecutive Short Note + Verbatim Quote Verification
        sec_a = ms_a["sections"][0]["id"]
        html_a = (
            '<p>正如学者所言，“煤炭与殖民地在十九世纪起到了决定性作用。”'
            '<span class="fn-ref" data-fn-id="f1">[1]</span>'
            '进一步看，“煤炭与殖民地在十九世纪起到了决定性作用。”'
            '<span class="fn-ref" data-fn-id="f2">[2]</span>'
            '换言之，“江南市镇在明代中叶以后迅速兴起。”'
            '<span class="fn-ref" data-fn-id="f3">[3]</span>'
            '再次回看，“完全不相关的错误引文内容示例。”'
            '<span class="fn-ref" data-fn-id="f4">[4]</span></p>'
        )
        fns_a = {
            "f1": {"id": "f1", "doc_id": doc1["id"], "page_number": "42", "segment_id": "s1", "custom_text": ""},
            "f2": {"id": "f2", "doc_id": doc1["id"], "page_number": "55", "segment_id": "s1", "custom_text": ""},
            "f3": {"id": "f3", "doc_id": doc2["id"], "page_number": "18", "segment_id": "s2", "custom_text": ""},
            "f4": {"id": "f4", "doc_id": doc1["id"], "page_number": "99", "segment_id": "s1", "custom_text": ""},
        }
        st, _, upd_a = self._request("PUT", f"/api/sections/{sec_a}", {
            "content_html": html_a,
            "footnotes": fns_a,
        })
        self.assertEqual(st, 200)
        r_fns = upd_a["manuscript"]["rendered_footnotes"]
        self.assertEqual(r_fns[0]["cite_form"], "full")
        self.assertEqual(r_fns[1]["cite_form"], "short")
        self.assertEqual(r_fns[1]["formatted_text"], "Pomeranz, *The Great Divergence*, 55.")
        self.assertEqual(r_fns[3]["cite_form"], "short")
        self.assertIn("Pomeranz", r_fns[3]["formatted_text"])
        self.assertIn("*The Great Divergence*", r_fns[3]["formatted_text"])

        # Switch Paper A to lishi and confirm Chinese 同前引 auto-reflow
        st, _, upd_zh = self._request("PUT", f"/api/manuscripts/{ms_a['id']}", {"citation_style": "lishi"})
        self.assertEqual(st, 200)
        self.assertEqual(upd_zh["manuscript"]["rendered_footnotes"][1]["formatted_text"], "同前引，第55页。")

        # Export .docx and check custom local font & 14pt (28 half-pt) in styles.xml
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", f"/api/manuscripts/{ms_a['id']}/export-docx", headers={"Host": f"127.0.0.1:{self.port}"})
        resp = conn.getresponse()
        docx_bytes = resp.read()
        conn.close()
        self.assertEqual(resp.status, 200)
        with _zipfile.ZipFile(_io.BytesIO(docx_bytes), "r") as zf:
            styles_xml = zf.read("word/styles.xml").decode("utf-8")
            self.assertIn('w:eastAsia="华文中宋"', styles_xml)
            self.assertIn('w:ascii="Georgia"', styles_xml)
            self.assertIn('w:sz w:val="28"', styles_xml)

        # 4. Cross-manuscript citation tracking in 史料仓库
        st, _, mats_b = self._request(
            "GET", f"/api/projects/{proj['id']}/materials?manuscript_id={ms_b['id']}"
        )
        self.assertEqual(st, 200)
        exc_doc1 = next(e for e in mats_b["excerpts"] if e["doc_id"] == doc1["id"])
        self.assertFalse(exc_doc1["cited_in_current"])
        self.assertTrue(any(u["manuscript_id"] == ms_a["id"] for u in exc_doc1["cited_in"]))

        # 5. 1-Second Source Trace endpoint
        st, _, trace = self._request("GET", f"/api/manuscripts/{ms_a['id']}/footnotes/f1/source")
        self.assertEqual(st, 200)
        self.assertTrue(trace["source"]["has_source"])
        self.assertIn("Coal and colonies", trace["source"]["original"])
        self.assertIn("煤炭与殖民地", trace["source"]["translation"])

        # 6. Verbatim Quote Verification endpoint
        st, _, ver = self._request("POST", f"/api/manuscripts/{ms_a['id']}/verify-quotes", {})
        self.assertEqual(st, 200)
        self.assertEqual(ver["summary"]["total"], 4)
        self.assertGreaterEqual(ver["summary"]["exact"], 2)
        self.assertGreaterEqual(ver["summary"]["mismatch"], 1)

    def test_15_v41_phrases_and_first_line_indent(self):
        """v4.1.0-beta.3: Academic Phrasebank CRUD and first_line_indent toggle in .docx."""
        import io as _io
        import zipfile as _zipfile

        # 1. Create global phrase & list/filter
        st, _, created = self._request("POST", "/api/phrases", {
            "category": "analysis",
            "text": "综合前述档案记载可见，地方财政在战时呈现出显著的弹性特征。",
            "note": "用于史料分析段尾总结",
            "is_global": True,
        })
        self.assertEqual(st, 200)
        phrase = created["phrase"]
        self.assertEqual(phrase["category"], "analysis")
        self.assertEqual(phrase["project_id"], "")

        import urllib.parse as _up
        st, _, listed = self._request("GET", "/api/phrases?category=analysis&q=" + _up.quote("弹性特征"))
        self.assertEqual(st, 200)
        self.assertTrue(any(p["id"] == phrase["id"] for p in listed["phrases"]))

        # Delete phrase
        st, _, deleted = self._request("DELETE", f"/api/phrases/{phrase['id']}")
        self.assertEqual(st, 200)
        self.assertTrue(deleted.get("ok"))

        # 2. Create manuscript with first_line_indent=False and verify .docx styles.xml
        st, _, p_res = self._request("POST", "/api/projects", {"name": "Beta3 Test Proj"})
        self.assertEqual(st, 200)
        proj_id = p_res["project"]["id"]

        st, _, m_res = self._request("POST", "/api/manuscripts", {
            "project_id": proj_id,
            "title": "首行缩进开关测试",
            "citation_style": "lishi",
            "docx_preset": "lishi_journal",
        })
        self.assertEqual(st, 200)
        ms = m_res["manuscript"]
        self.assertTrue(ms["typography"]["first_line_indent"])

        st, _, upd = self._request("PUT", f"/api/manuscripts/{ms['id']}", {
            "typography": {"first_line_indent": False}
        })
        self.assertEqual(st, 200)
        self.assertFalse(upd["manuscript"]["typography"]["first_line_indent"])

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", f"/api/manuscripts/{ms['id']}/export-docx", headers={"Host": f"127.0.0.1:{self.port}"})
        resp = conn.getresponse()
        docx_bytes = resp.read()
        conn.close()
        self.assertEqual(resp.status, 200)
        with _zipfile.ZipFile(_io.BytesIO(docx_bytes), "r") as zf:
            styles_xml = zf.read("word/styles.xml").decode("utf-8")
            self.assertIn('w:firstLine="0"', styles_xml)

    def test_16_v41_note_page_trace_clean_quote_and_bilingual_bib(self):
        """v4.1.0-beta.4: Clean note quote (no attribution in body), exact PDF page trace, strict bilingual bibliography."""
        proj = self.storage.create_project({"name": "Beta4 Citation & Trace Proj"})

        # 1. English PDF doc with pdf_page=33 segment and Layer-1 formatted doc note
        doc_en = self.storage.create_document({
            "project_id": proj["id"],
            "title": "FRUS-1964-68-Vol-XII",
            "filename": "FRUS-1964-68-Vol-XII.pdf",
            "mime_type": "application/pdf",
            "notes": "> 「起初，它可以直接与国务院和军方接触。」\n> ——*FRUS-1964-68-Vol-XII*, 33",
            "bib": {"category": "book", "title": "FRUS-1964-68-Vol-XII"},
            "segments": [
                {
                    "id": "seg_p33",
                    "pdf_page": 33,
                    "original": "XXXII Note on U.S. Covert Action Programs",
                    "translation": "起初，它可以直接与国务院和军方接触。",
                    "user_note": "> 「另一条第33页笔记」\n> ——*FRUS-1964-68-Vol-XII*, 33",
                }
            ],
        })

        # 2. English archive with redundant .pdf archive_ref
        doc_arch = self.storage.create_document({
            "project_id": proj["id"],
            "title": "FCO+82_55_2",
            "filename": "FCO+82_55_2.pdf",
            "source_citation": "FCO+82_55_2.pdf",
            "doc_type": "handwritten",
            "bib": {"category": "archive", "title": "FCO+82_55_2", "archive_ref": "FCO+82_55_2.pdf"},
            "segments": [{"id": "seg_a1", "pdf_page": 2, "original": "Confidential dispatch", "translation": "机密电报"}],
        })

        # 3. Chinese journal article WITH pages field (must NOT show pages in 《历史研究》 bibliography)
        doc_zh = self.storage.create_document({
            "project_id": proj["id"],
            "title": "明清之际江南市镇研究",
            "bib": {
                "category": "article",
                "authors": "王家范",
                "title": "明清之际江南市镇研究",
                "journal": "历史研究",
                "year": "1989",
                "issue": "5",
                "pages": "12-28",
            },
            "segments": [{"id": "seg_z1", "pdf_page": 15, "original": "江南市镇", "translation": "江南市镇"}],
        })

        # Verify 史料仓库 notes strip blockquote/attribution and extract exact pdf_page=33
        st, _, mats = self._request("GET", f"/api/projects/{proj['id']}/materials?style=lishi")
        self.assertEqual(st, 200)
        en_notes = [n for n in mats["notes"] if n["doc_id"] == doc_en["id"]]
        self.assertGreaterEqual(len(en_notes), 2)
        for n in en_notes:
            self.assertNotIn("——", n["note"])
            self.assertNotIn("FRUS-1964-68-Vol-XII", n["note"])
            self.assertFalse(n["note"].startswith(">"))
            self.assertEqual(n["page_number"], "33")
            self.assertEqual(n["pdf_page"], 33)

        # Create lishi-style manuscript citing all 3 docs
        st, _, m_res = self._request("POST", "/api/manuscripts", {
            "project_id": proj["id"],
            "title": "双语参考文献与精准溯源测试",
            "citation_style": "lishi",
        })
        self.assertEqual(st, 200)
        ms = m_res["manuscript"]
        sec_id = ms["sections"][0]["id"]

        st, _, upd = self._request("PUT", f"/api/sections/{sec_id}", {
            "content_html": (
                '<p>“起初，它可以直接与国务院和军方接触。”<span class="fn-ref" data-fn-id="fn33">[1]</span>'
                '另见档案<span class="fn-ref" data-fn-id="fna">[2]</span>'
                '及中文研究<span class="fn-ref" data-fn-id="fnz">[3]</span>。</p>'
            ),
            "footnotes": {
                "fn33": {"id": "fn33", "doc_id": doc_en["id"], "page_number": "33", "pdf_page": 33, "segment_id": "seg_p33"},
                "fna": {"id": "fna", "doc_id": doc_arch["id"], "page_number": "2", "pdf_page": 2, "segment_id": "seg_a1"},
                "fnz": {"id": "fnz", "doc_id": doc_zh["id"], "page_number": "15", "pdf_page": 15, "segment_id": "seg_z1"},
            },
        })
        self.assertEqual(st, 200)

        # 1. Verify 1-second source trace returns exact pdf_page=33 (not 1!)
        st, _, tr = self._request("GET", f"/api/manuscripts/{ms['id']}/footnotes/fn33/source")
        self.assertEqual(st, 200)
        self.assertEqual(tr["source"]["page_number"], "33")
        self.assertEqual(tr["source"]["pdf_page"], 33)

        # 2. Verify bilingual bibliography rules:
        #    - Chinese -> 《历史研究》 without page numbers
        #    - Foreign -> Chicago 17th (no 《》, no 。, no .pdf)
        bibs = {b["doc_id"]: b["formatted_text"] for b in upd["manuscript"]["bibliography"]}
        self.assertEqual(bibs[doc_zh["id"]], "王家范：《明清之际江南市镇研究》，《历史研究》1989年第5期。")
        self.assertNotIn("12-28", bibs[doc_zh["id"]])
        self.assertEqual(bibs[doc_en["id"]], "*FRUS-1964-68-Vol-XII*.")
        self.assertEqual(bibs[doc_arch["id"]], '"FCO+82_55_2."')
        self.assertNotIn(".pdf", bibs[doc_arch["id"]])

    def test_17_v41_roman_pages_composite_and_manual_footnotes(self):
        """v4.1.0-beta.5: Dual-anchor Roman/Body pages, composite multi-source footnotes, manual external archives, and PDF stepper."""
        # 1. Dual-anchor Roman front-matter (PDF 3 = i) + Arabic body (PDF 37 = 1)
        bib_roman = self.citation.normalize_bib({
            "category": "book",
            "title": "FRUS-1964-68-Vol-XII",
            "roman_start_pdf": 3,
            "body_start_pdf": 37,
            "roman_uppercase": True,
        })
        self.assertEqual(self.citation.pdf_page_to_citation_page(1, bib_roman), "")
        self.assertEqual(self.citation.pdf_page_to_citation_page(3, bib_roman), "I")
        self.assertEqual(self.citation.pdf_page_to_citation_page(34, bib_roman), "XXXII")
        self.assertEqual(self.citation.pdf_page_to_citation_page(37, bib_roman), "1")
        self.assertEqual(self.citation.pdf_page_to_citation_page(48, bib_roman), "12")
        self.assertEqual(self.citation.citation_page_to_pdf_page("XXXII", bib_roman), 34)
        self.assertEqual(self.citation.citation_page_to_pdf_page("12-15", bib_roman), 48)

        # 2. Create project & library doc with dual-anchor bib
        proj = self.storage.create_project({"name": "Beta5 Composite Proj"})
        doc_lib = self.storage.create_document({
            "project_id": proj["id"],
            "title": "FRUS-1964-68-Vol-XII",
            "filename": "FRUS-1964-68-Vol-XII.pdf",
            "mime_type": "application/pdf",
            "bib": {
                "category": "book",
                "title": "FRUS-1964-68-Vol-XII",
                "roman_start_pdf": 3,
                "body_start_pdf": 37,
                "roman_uppercase": True,
            },
            "segments": [
                {"id": "s_r32", "pdf_page": 34, "original": "Note on Covert Action", "translation": "秘密行动说明"},
                {"id": "s_b12", "pdf_page": 48, "original": "Document 12 body text", "translation": "正文第12页内容"},
            ],
        })

        # 3. Preview endpoint for library range (12-15) and manual external archive
        st, _, lib_prev = self._request("POST", "/api/citations/format-preview", {
            "doc_id": doc_lib["id"],
            "page_number": "12-15",
            "style": "chicago",
        })
        self.assertEqual(st, 200)
        self.assertEqual(lib_prev["pdf_page"], 48)
        self.assertIn("12–15", lib_prev["formatted_cite"])

        st, _, man_prev = self._request("POST", "/api/citations/format-preview", {
            "manual_bib": {
                "category": "archive",
                "title": "FO 371/180200",
                "archive_ref": "The National Archives (UK)",
                "year": "1965",
            },
            "page_number": "22-24",
            "style": "auto",
        })
        self.assertEqual(st, 200)
        self.assertIn("FO 371/180200", man_prev["formatted_cite"])

        # 4. Save composite footnote mixing discursive prose + library source + manual external archive
        st, _, m_res = self._request("POST", "/api/manuscripts", {
            "project_id": proj["id"],
            "title": "复合脚注与库外档案测试",
            "citation_style": "lishi",
        })
        self.assertEqual(st, 200)
        ms = m_res["manuscript"]
        sec_id = ms["sections"][0]["id"]

        st, _, upd = self._request("PUT", f"/api/sections/{sec_id}", {
            "content_html": '<p>关于这一决策过程，学界已有讨论。<span class="fn-ref" data-fn-id="fn_comp">[1]</span></p>',
            "footnotes": {
                "fn_comp": {
                    "id": "fn_comp",
                    "custom_text": f"参见{lib_prev['formatted_cite']} 亦见{man_prev['formatted_cite']}",
                    "sources": [
                        {
                            "kind": "library",
                            "doc_id": doc_lib["id"],
                            "doc_title": doc_lib["title"],
                            "page_number": "12-15",
                            "pdf_page": 48,
                            "formatted_cite": lib_prev["formatted_cite"],
                        },
                        {
                            "kind": "manual",
                            "category": "archive",
                            "title": "FO 371/180200",
                            "archive_ref": "The National Archives (UK)",
                            "year": "1965",
                            "page_number": "22-24",
                            "include_in_bib": True,
                            "formatted_cite": man_prev["formatted_cite"],
                            "bib_entry": man_prev["bib_entry"],
                        },
                    ],
                }
            },
        })
        self.assertEqual(st, 200)

        # Both library doc and manual external archive appear in manuscript bibliography
        bib_texts = [b["formatted_text"] for b in upd["manuscript"]["bibliography"]]
        self.assertTrue(any("FRUS-1964-68-Vol-XII" in x for x in bib_texts))
        self.assertTrue(any("FO 371/180200" in x for x in bib_texts))

        # 5. Trace endpoint returns both sources with exact pdf_page=48 on library source
        st, _, tr = self._request("GET", f"/api/manuscripts/{ms['id']}/footnotes/fn_comp/source")
        self.assertEqual(st, 200)
        self.assertEqual(len(tr["source"]["sources"]), 2)
        self.assertEqual(tr["source"]["sources"][0]["pdf_page"], 48)
        self.assertEqual(tr["source"]["sources"][1]["kind"], "manual")

        # 6. PDF page-context stepper endpoint returns exact bilingual text for PDF P.48
        st, _, ctx = self._request("GET", f"/api/documents/{doc_lib['id']}/page-context?pdf_page=48")
        self.assertEqual(st, 200)
        self.assertTrue(ctx["found"])
        self.assertEqual(ctx["page_number"], "12")
        self.assertIn("正文第12页内容", ctx["translation"])

    def test_18_v41_per_item_tracking_and_deletion_refresh(self):
        """v4.1.0-beta.6: Per-item material_id citation badges (no whole-book bleed) and immediate badge clear on deletion."""
        proj = self.storage.create_project({"name": "Beta6 Per-Item Tracking"})
        doc = self.storage.create_document({
            "project_id": proj["id"],
            "title": "FRUS-1964-68-Vol-XII",
            "filename": "FRUS-1964-68-Vol-XII.pdf",
            "mime_type": "application/pdf",
            "notes": (
                "> 「第一条独立笔记引文。」\n> ——*FRUS-1964-68-Vol-XII*, 33\n\n"
                "> 「第二条同书另一页笔记引文。」\n> ——*FRUS-1964-68-Vol-XII*, 120"
            ),
            "bib": {"category": "book", "title": "FRUS-1964-68-Vol-XII"},
            "segments": [
                {"id": "s33", "pdf_page": 33, "original": "Page 33 text", "translation": "第33页译文"},
                {"id": "s120", "pdf_page": 120, "original": "Page 120 text", "translation": "第120页译文"},
            ],
        })

        st, _, m_res = self._request("POST", "/api/manuscripts", {
            "project_id": proj["id"],
            "title": "按条目精准追踪测试",
            "citation_style": "lishi",
        })
        self.assertEqual(st, 200)
        ms = m_res["manuscript"]
        sec_id = ms["sections"][0]["id"]

        st, _, mats0 = self._request("GET", f"/api/projects/{proj['id']}/materials?manuscript_id={ms['id']}")
        self.assertEqual(st, 200)
        note0 = next(n for n in mats0["notes"] if "第一条" in n["note"])
        note1 = next(n for n in mats0["notes"] if "第二条" in n["note"])

        st, _, _ = self._request("PUT", f"/api/sections/{sec_id}", {
            "content_html": '<p>“第一条独立笔记引文。”<span class="fn-ref" data-fn-id="fn_n0">[1]</span></p>',
            "footnotes": {
                "fn_n0": {
                    "id": "fn_n0",
                    "material_id": note0["id"],
                    "doc_id": doc["id"],
                    "page_number": "33",
                    "pdf_page": 33,
                    "segment_id": "s33",
                }
            },
        })
        self.assertEqual(st, 200)

        st, _, mats1 = self._request("GET", f"/api/projects/{proj['id']}/materials?manuscript_id={ms['id']}")
        self.assertEqual(st, 200)
        n0_after = next(n for n in mats1["notes"] if n["id"] == note0["id"])
        n1_after = next(n for n in mats1["notes"] if n["id"] == note1["id"])
        bib_after = next(b for b in mats1["bibliography"] if b["doc_id"] == doc["id"])
        self.assertTrue(n0_after["cited_in_current"])
        self.assertFalse(n1_after["cited_in_current"])
        self.assertTrue(all(not e["cited_in_current"] for e in mats1["excerpts"]))
        self.assertTrue(bib_after["cited_in_current"])

        st, _, _ = self._request("PUT", f"/api/sections/{sec_id}", {
            "content_html": "<p>正文已删除该处引文与脚注。</p>",
            "footnotes": {},
        })
        self.assertEqual(st, 200)

        st, _, mats2 = self._request("GET", f"/api/projects/{proj['id']}/materials?manuscript_id={ms['id']}")
        self.assertEqual(st, 200)
        n0_cleared = next(n for n in mats2["notes"] if n["id"] == note0["id"])
        bib_cleared = next(b for b in mats2["bibliography"] if b["doc_id"] == doc["id"])
        self.assertFalse(n0_cleared["cited_in_current"])
        self.assertEqual(n0_cleared["cited_in"], [])
        self.assertFalse(bib_cleared["cited_in_current"])


    def test_19_v41_mineru_strict_paging_and_offset_trace_sync(self):
        """v4.1.0-beta.12: MinerU strict physical-page extraction (preproc_blocks/middle.json) + calibrated offset OCR trace sync."""
        import io
        import zipfile
        from core import llm_client

        # 1. Build a mock MinerU Cloud ZIP containing BOTH middle.json (strict physical pages) and content_list.json (cross-page merged)
        middle_obj = {
            "pdf_info": [
                {
                    "page_idx": 0,
                    "page_size": [1000, 1400],
                    "preproc_blocks": [
                        {"type": "text", "bbox": [100, 100, 900, 300], "lines": [{"spans": [{"content": "Page 1 exact text only."}]}]}
                    ],
                    "para_blocks": [
                        {"type": "text", "bbox": [100, 100, 900, 300], "lines": [{"spans": [{"content": "Page 1 merged with Page 2!"}]}]}
                    ],
                },
                {
                    "page_idx": 1,
                    "page_size": [1000, 1400],
                    "preproc_blocks": [
                        {"type": "text", "bbox": [100, 100, 900, 300], "lines": [{"spans": [{"content": "Page 2 exact text only."}]}]}
                    ],
                },
            ]
        }
        content_list_obj = [
            {"type": "text", "page_idx": 0, "text": "Page 1 merged with Page 2!"},
            {"type": "text", "page_idx": 1, "text": "Remainder of Page 2"},
        ]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("doc_content_list.json", json.dumps(content_list_obj))
            zf.writestr("middle.json", json.dumps(middle_obj))
        pages = llm_client._extract_pages_from_mineru_zip(buf.getvalue(), start_page=1)
        self.assertEqual(len(pages), 2)
        self.assertEqual(pages[0]["pdf_page"], 1)
        self.assertEqual(pages[0]["original"], "Page 1 exact text only.")
        self.assertEqual(pages[1]["pdf_page"], 2)
        self.assertEqual(pages[1]["original"], "Page 2 exact text only.")

        # 2. Offset-calibrated trace sync: book page 13 -> PDF P.34 must return PDF P.34 OCR (NOT PDF P.13 library stamp!)
        proj = self.storage.create_project({"name": "Beta12 Trace Sync"})
        doc = self.storage.create_document({
            "project_id": proj["id"],
            "title": "China's First Hundred",
            "filename": "chinas_first_hundred.pdf",
            "mime_type": "application/pdf",
            "segments": [
                {"id": "seg_p13", "page_number": "13", "original": "HARTFORD PUBLIC LIBRARY STAMP", "translation": "哈特福德图书馆印章"},
                {"id": "seg_p34", "page_number": "34", "original": "The Mission was launched while China was smarting...", "translation": "留美幼童计划由此启动……"},
            ],
            "bib": {"title": "China's First Hundred", "author": "Thomas E. LaFargue", "body_start_pdf": 22},
        })
        st, _, ms_res = self._request("POST", "/api/manuscripts", {"project_id": proj["id"], "title": "Offset Trace Test"})
        self.assertEqual(st, 200)
        ms = ms_res["manuscript"]
        sec_id = ms["sections"][0]["id"]
        fn_map = {
            "fn_p13": {"id": "fn_p13", "doc_id": doc["id"], "doc_title": "China's First Hundred", "page_number": "13"},
        }
        st, _, _ = self._request(
            "PUT",
            f"/api/sections/{sec_id}",
            {"title": "引言", "content_html": '<p>引文<span class="fn-ref" data-fn-id="fn_p13">[1]</span></p>', "footnotes": fn_map},
        )
        self.assertEqual(st, 200)
        st, _, trace = self._request("GET", f"/api/manuscripts/{ms['id']}/footnotes/fn_p13/source")
        self.assertEqual(st, 200)
        src = trace.get("source") or trace
        self.assertEqual(src["pdf_page"], 34)
        self.assertIn("The Mission was launched", src["original"])
        self.assertNotIn("HARTFORD PUBLIC LIBRARY", src["original"])


    def test_20_v41_bib_lookup_harvard_loc_and_review_filter(self):
        from unittest.mock import patch
        from core import citation_formatter

        # 1. Harvard LibraryCloud MODS JSON parsing (English + Chinese, skipping placeTerm code & author date)
        harvard_payload = {
            "items": {
                "mods": [
                    {
                        "titleInfo": {"title": "China's First Hundred", "subTitle": "Educational Mission Students in the United States, 1872-1881"},
                        "name": {"namePart": [{"#text": "LaFargue, Thomas E."}, {"@type": "date", "#text": "1900-1988"}]},
                        "originInfo": {
                            "place": {"placeTerm": [{"@type": "code", "#text": "wau"}, {"@type": "text", "#text": "Pullman, WA :"}]},
                            "publisher": "Washington State University Press,",
                            "dateIssued": "1987.",
                        },
                        "identifier": {"@type": "isbn", "#text": "0874220270 (pbk.)"},
                    },
                    {
                        "titleInfo": {"title": "叫魂", "subTitle": "1768年中国妖术大恐慌"},
                        "name": {"namePart": "孔飞力"},
                        "originInfo": {
                            "place": {"placeTerm": {"@type": "text", "#text": "上海 :"}},
                            "publisher": "生活·读书·新知三联书店,",
                            "dateIssued": "1999",
                        },
                    },
                ]
            }
        }
        h_cands = citation_formatter._parse_harvard_mods_json(harvard_payload)
        self.assertEqual(len(h_cands), 2)
        self.assertEqual(h_cands[0]["source"], "Harvard Library")
        self.assertEqual(h_cands[0]["place"], "Pullman, WA")
        self.assertEqual(h_cands[0]["publisher"], "Washington State University Press")
        self.assertEqual(h_cands[0]["year"], "1987")
        self.assertEqual(h_cands[0]["isbn"], "0874220270")
        self.assertNotIn("1900", h_cands[0]["authors"])
        self.assertEqual(h_cands[1]["title"], "叫魂：1768年中国妖术大恐慌")
        self.assertEqual(h_cands[1]["place"], "上海")

        # 2. Library of Congress SRU MODS XML parsing + HTML rate-limit guard
        loc_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <zs:searchRetrieveResponse xmlns:zs="http://www.loc.gov/zing/srw/" xmlns:mods="http://www.loc.gov/mods/v3">
          <zs:records><zs:record><zs:recordData>
            <mods:mods>
              <mods:titleInfo><mods:title>Soulstealers</mods:title><mods:subTitle>the Chinese sorcery scare of 1768</mods:subTitle></mods:titleInfo>
              <mods:name type="personal"><mods:namePart>Kuhn, Philip A.</mods:namePart><mods:namePart type="date">1933-2016</mods:namePart></mods:name>
              <mods:originInfo>
                <mods:place><mods:placeTerm type="code">mau</mods:placeTerm><mods:placeTerm type="text">Cambridge, Mass. :</mods:placeTerm></mods:place>
                <mods:publisher>Harvard University Press,</mods:publisher>
                <mods:dateIssued>1990.</mods:dateIssued>
              </mods:originInfo>
              <mods:identifier type="isbn">9780674821514</mods:identifier>
            </mods:mods>
          </zs:recordData></zs:record></zs:records>
        </zs:searchRetrieveResponse>"""
        loc_cands = citation_formatter._parse_loc_mods_xml(loc_xml)
        self.assertEqual(len(loc_cands), 1)
        self.assertEqual(loc_cands[0]["source"], "Library of Congress")
        self.assertEqual(loc_cands[0]["place"], "Cambridge, Mass.")
        self.assertEqual(loc_cands[0]["publisher"], "Harvard University Press")
        self.assertEqual(loc_cands[0]["year"], "1990")
        self.assertEqual(loc_cands[0]["isbn"], "9780674821514")
        # HTML rate-limit page must gracefully return []
        self.assertEqual(citation_formatter._parse_loc_mods_xml("<!DOCTYPE html><html><body>Rate limit exceeded</body></html>"), [])

        # 3. Crossref book mode filters to book/monograph & article/general mode demotes book reviews
        seen_urls = []
        def fake_http_json(url, **kwargs):
            seen_urls.append(url)
            if "api.lib.harvard.edu" in url:
                return {"items": {"mods": harvard_payload["items"]["mods"][0]}}
            if "api.crossref.org" in url:
                return {
                    "message": {
                        "items": [
                            {
                                "type": "journal-article",
                                "title": ["China's First Hundred: Educational Mission Students in the United States, 1872-1881. By Thomas E. LaFargue."],
                                "container-title": ["Pacific Affairs"],
                                "page": "123-124",
                                "issued": {"date-parts": [[1943]]},
                                "DOI": "10.2307/fake-review",
                            },
                            {
                                "type": "journal-article",
                                "title": ["The Chinese Educational Mission and Late Qing Reform"],
                                "container-title": ["Journal of Asian Studies"],
                                "author": [{"given": "Wei", "family": "Zhang"}],
                                "page": "45-72",
                                "issued": {"date-parts": [[2019]]},
                                "DOI": "10.1017/fake-article",
                            },
                        ]
                    }
                }
            if "openlibrary.org" in url:
                return {
                    "docs": [
                        {
                            "title": "China's First Hundred: Educational Mission Students in the United States, 1872-1881",
                            "author_name": ["Thomas E. LaFargue"],
                            "publisher": ["WSU Press"],
                            "publish_place": ["Pullman"],
                            "first_publish_year": 1987,
                        }
                    ]
                }
            return {}

        def fake_http_raw(url, **kwargs):
            seen_urls.append(url)
            return loc_xml

        with patch("core.llm_client._http_json", side_effect=fake_http_json),              patch("core.llm_client._http_raw", side_effect=fake_http_raw):
            # Book mode: Crossref URL must enforce book/monograph filter; Harvard comes first; OpenLibrary duplicate deduped; review excluded
            book_res = citation_formatter.lookup_web_bibliography("China's First Hundred", category="book")
            self.assertTrue(any("filter=type:book,type:monograph,type:edited-book,type:reference-book" in u for u in seen_urls))
            self.assertEqual(book_res[0]["source"], "Harvard Library")
            self.assertTrue(any(c["source"] == "Library of Congress" for c in book_res))
            self.assertFalse(any("疑似书评" in c["source"] for c in book_res))

            # Article mode: genuine research article ranks above suspected book review
            art_res = citation_formatter.lookup_web_bibliography("China's First Hundred", category="article")
            self.assertEqual(len(art_res), 2)
            self.assertEqual(art_res[0]["source"], "Crossref")
            self.assertIn("Late Qing Reform", art_res[0]["title"])
            self.assertEqual(art_res[1]["source"], "Crossref (疑似书评)")

    def test_21_v41_writer_media_and_docx_tables_figures(self):
        import base64
        import json
        import zipfile
        import io
        import urllib.request
        from core import docx_exporter

        # Minimal valid 1x1 red PNG
        png_b64 = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        # 1. Upload via POST /api/writer/media
        st, _, up = self._request("POST", "/api/writer/media", {
            "filename": "test_fig.png",
            "mime_type": "image/png",
            "data_b64": f"data:image/png;base64,{png_b64}",
        })
        self.assertEqual(st, 200)
        self.assertTrue(up["url"].startswith("/api/writer/media/wfig_"))
        self.assertTrue(up["url"].endswith(".png"))

        # 2. Download via GET /api/writer/media/<filename>
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{up['url']}", headers={"Host": f"127.0.0.1:{self.port}"})
        with urllib.request.urlopen(req) as resp:
            st_get, ct, raw_img = resp.status, resp.headers.get("Content-Type", ""), resp.read()
        self.assertEqual(st_get, 200)
        self.assertIn("image/png", ct)
        self.assertEqual(raw_img[:8], b"\x89PNG\r\n\x1a\n")

        # 3. Path traversal must be rejected
        st_bad, _, _ = self._request("GET", "/api/writer/media/..%2Fdoculab.db")
        self.assertEqual(st_bad, 400)

        # 4. Export manuscript with structured academic three-line table + figure to native Word (.docx)
        tbl_payload = {
            "title": "1872—1875年留美幼童各批人数统计",
            "headers": ["批次", "年份", "人数"],
            "rows": [["第一批", "1872", "30"], ["第二批", "1873", "30"]],
            "source": "据高宗鲁《中国幼童留美史》第42页整理。",
            "note": "单位：人。",
        }
        fig_payload = {
            "src": up["url"],
            "title": "1872年留美幼童合影",
            "width_pct": 75,
            "source": "LaFargue, *China's First Hundred*, p. 28.",
            "note": "原件藏于哈特福德公共图书馆。",
        }
        tbl_b64 = base64.b64encode(json.dumps(tbl_payload, ensure_ascii=False).encode("utf-8")).decode("ascii")
        fig_b64 = base64.b64encode(json.dumps(fig_payload, ensure_ascii=False).encode("utf-8")).decode("ascii")
        sec_html = (
            f'<p>正文引述见表1与图1。</p>'
            f'<div class="writer-acad-block writer-acad-table" contenteditable="false" data-acad-type="table" data-block-json="{tbl_b64}">'
            f'<div>preview</div></div>'
            f'<div class="writer-acad-block writer-acad-figure" contenteditable="false" data-acad-type="figure" data-block-json="{fig_b64}">'
            f'<div>preview</div></div>'
        )
        ms = {
            "title": "近代留美幼童史料考",
            "author": "测试作者",
            "citation_style": "lishi",
            "docx_preset": "lishi_journal",
            "sections": [{"id": "s1", "title": "一、统计与图像", "content_html": sec_html}],
            "rendered_footnotes": [],
            "bibliography": [],
        }
        docx_bytes = docx_exporter.export_manuscript_to_docx_bytes(ms)
        with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
            self.assertIsNone(zf.testzip())
            names = zf.namelist()
            self.assertIn("word/media/image1.png", names)
            doc_xml = zf.read("word/document.xml").decode("utf-8")
            rels_xml = zf.read("word/_rels/document.xml.rels").decode("utf-8")
            ct_xml = zf.read("[Content_Types].xml").decode("utf-8")
            self.assertIn("<w:tbl>", doc_xml)
            self.assertIn('w:sz="12"', doc_xml)
            self.assertIn('w:sz="6"', doc_xml)
            self.assertIn("<w:tblHeader/>", doc_xml)
            self.assertIn("表1 1872—1875年留美幼童各批人数统计", doc_xml)
            self.assertIn("资料来源：据高宗鲁《中国幼童留美史》第42页整理。", doc_xml)
            self.assertIn("<w:drawing>", doc_xml)
            self.assertIn("图1 1872年留美幼童合影", doc_xml)
            self.assertIn('Target="media/image1.png"', rels_xml)
            self.assertIn('Extension="png"', ct_xml)

    def test_22_v41_chicago17_multiauthor_and_punctuation(self):
        from core import citation_formatter, manuscripts

        # 1. Two inverted authors joined by commas (legacy) or semicolons (new Harvard/LoC)
        bib2 = {
            "category": "book",
            "authors": "Kuhn, Philip A., Fairbank, John K.",
            "title": "Modern China Studies",
            "place": "Cambridge, MA",
            "publisher": "Harvard University Press",
            "year": "1990",
            "translators": "John Smith, Jane Doe",
        }
        fn2 = citation_formatter.format_chicago_footnote(bib2, "42-45")
        b2 = citation_formatter.format_chicago_bibliography(bib2)
        # CMOS 18th 14.30: Modern book (1990) omits place of publication
        self.assertEqual(
            fn2,
            "Philip A. Kuhn and John K. Fairbank, *Modern China Studies*, trans. John Smith and Jane Doe (Harvard University Press, 1990), 42–45.",
        )
        self.assertEqual(
            b2,
            "Kuhn, Philip A., and John K. Fairbank. *Modern China Studies*. Translated by John Smith and Jane Doe. Harvard University Press, 1990.",
        )

        # Pre-1900 historical book retains place of publication (CMOS 18th 14.30 historical exception)
        bib_old = {
            "category": "book",
            "authors": "Hosea Ballou Morse",
            "title": "The Trade and Administration of China",
            "place": "London",
            "publisher": "Longmans, Green",
            "year": "1898",
        }
        self.assertIn("(London: Longmans, Green, 1898)", citation_formatter.format_chicago_footnote(bib_old, "15"))
        self.assertIn("London: Longmans, Green, 1898.", citation_formatter.format_chicago_bibliography(bib_old))

        # 2. Three authors (CMOS 18th 13.23: notes & short notes use First et al., bib lists all 3)
        bib3 = {
            "category": "article",
            "authors": "Alice Wang; Bob Chen; Carol Lin",
            "title": "Maritime Networks in Ming Fujian",
            "container_title": "Journal of Asian Studies",
            "volume": "78",
            "issue": "2",
            "year": "2019",
            "pages": "301-328",
        }
        fn3 = citation_formatter.format_chicago_footnote(bib3, "310")
        b3 = citation_formatter.format_chicago_bibliography(bib3)
        self.assertEqual(
            fn3,
            'Alice Wang et al., "Maritime Networks in Ming Fujian," *Journal of Asian Studies* 78, no. 2 (2019): 310.',
        )
        self.assertEqual(
            b3,
            'Wang, Alice, Bob Chen, and Carol Lin. "Maritime Networks in Ming Fujian." *Journal of Asian Studies* 78, no. 2 (2019): 301–328.',
        )
        # Short note for 3-author article: Last et al. + American comma inside quotes
        short3, form3 = manuscripts._format_repeat_footnote(bib3, "315", "chicago", is_consecutive=False, same_page=False)
        self.assertEqual(form3, "short")
        self.assertEqual(short3, 'Wang et al., "Maritime Networks in Ming," 315.')

        # 3. Seven authors (CMOS 18th 13.23 / 13.107: bib lists first 3 + et al.; 6 authors listed in full)
        bib6 = {
            "category": "book",
            "authors": "A One; B Two; C Three; D Four; E Five; F Six",
            "title": "Six Authors Book",
            "publisher": "Academic Press",
            "year": "2023",
        }
        self.assertTrue(citation_formatter.format_chicago_bibliography(bib6).startswith("One, A, B Two, C Three, D Four, E Five, and F Six."))

        bib7 = {
            "category": "book",
            "authors": "A One; B Two; C Three; D Four; E Five; F Six; G Seven",
            "title": "Seven Authors Book",
            "publisher": "Academic Press",
            "year": "2024",
        }
        self.assertTrue(citation_formatter.format_chicago_bibliography(bib7).startswith("One, A, B Two, C Three, et al."))

        # 4. Corporate author must NOT be inverted in bibliography
        bib_corp = {
            "category": "book",
            "authors": "World Bank",
            "title": "World Development Report",
            "place": "Washington, DC",
            "publisher": "World Bank",
            "year": "2024",
        }
        self.assertTrue(citation_formatter.format_chicago_bibliography(bib_corp).startswith("World Bank. *World Development Report*. World Bank, 2024."))

        # 5. CMOS 18th 13.34 / 13.37: Consecutive foreign citation uses shortened note instead of Ibid.
        rep_txt, rep_form = manuscripts._format_repeat_footnote(bib7, "20", "chicago", is_consecutive=True, same_page=False)
        self.assertEqual(rep_form, "short")
        self.assertEqual(rep_txt, "One et al., *Seven Authors Book*, 20.")

    def test_23_warehouse_grouping_and_dedup(self):
        """v4.1.0-beta.22: Image-archive folder grouping vs PDF doc grouping + note/annotation dedup."""
        import re
        from core import storage, manuscripts
        proj = storage.create_project({"name": "Warehouse Grouping Test", "description": "Test folder vs PDF grouping"})
        pid = proj["id"]

        # 1. Two image archives inside Box/Folder "FCO 82 Box 14"
        img1 = storage.create_document({
            "project_id": pid,
            "title": "IMG_001",
            "filename": "IMG_001.jpg",
            "file_relpath": "uploads/IMG_001.jpg",
            "mime_type": "image/jpeg",
            "custom_folder": "FCO 82 Box 14",
            "segments": [{"id": "s1", "page_number": "1", "original": "Cabinet telegram", "user_note": "英国内阁电报要点"}],
        })
        img2 = storage.create_document({
            "project_id": pid,
            "title": "IMG_002",
            "filename": "IMG_002.png",
            "file_relpath": "uploads/IMG_002.png",
            "mime_type": "image/png",
            "custom_folder": "FCO 82 Box 14",
            "segments": [{"id": "s1", "page_number": "1", "original": "FO minute", "user_note": ""}],
        })
        # 2. Single-page PDF placed in the SAME custom_folder — MUST NOT be grouped as image archive
        pdf1 = storage.create_document({
            "project_id": pid,
            "title": "FCO+82_55_2",
            "filename": "FCO+82_55_2.pdf",
            "file_relpath": "uploads/FCO+82_55_2.pdf",
            "mime_type": "application/pdf",
            "custom_folder": "FCO 82 Box 14",
            "segments": [{"id": "s1", "page_number": "1", "original": "Single page PDF text", "user_note": "单页PDF笔记内容"}],
            "notes": "单页PDF笔记内容",
        })
        # 3. Unfiled image archive (no custom_folder) — falls back to document group
        img3 = storage.create_document({
            "project_id": pid,
            "title": "Loose_Photo",
            "filename": "Loose_Photo.jpg",
            "file_relpath": "uploads/Loose_Photo.jpg",
            "mime_type": "image/jpeg",
            "custom_folder": "",
            "segments": [{"id": "s1", "page_number": "1", "original": "Loose img", "user_note": "未归档照片笔记"}],
        })

        storage.update_document(img1["id"], {"custom_folder": "FCO 82 Box 14"})
        storage.update_document(img2["id"], {"custom_folder": "FCO 82 Box 14"})
        storage.update_document(pdf1["id"], {"custom_folder": "FCO 82 Box 14"})

        storage.upsert_text_annotation(img2["id"], {
            "segment_id": "s1",
            "field": "original",
            "start_offset": 0,
            "end_offset": 9,
            "anchor_text": "FO minute",
            "comment": "重要手批",
            "highlight_color": "yellow",
        })
        # Two annotations with identical text/comment on PDF (different offsets) to verify dedup
        storage.upsert_text_annotation(pdf1["id"], {
            "segment_id": "s1",
            "field": "original",
            "start_offset": 0,
            "end_offset": 20,
            "anchor_text": "Single page PDF text",
            "comment": "批注A",
            "highlight_color": "yellow",
        })
        storage.upsert_text_annotation(pdf1["id"], {
            "segment_id": "s1",
            "field": "original",
            "start_offset": 25,
            "end_offset": 45,
            "anchor_text": "Single page PDF text",
            "comment": "批注A",
            "highlight_color": "yellow",
        })

        mats = manuscripts.get_project_materials(pid)
        notes = mats["notes"]
        anns = mats["annotations"]

        # Verify image archives in folder -> group_type == "folder", group_title == "FCO 82 Box 14"
        img1_notes = [n for n in notes if n["doc_id"] == img1["id"]]
        self.assertEqual(len(img1_notes), 1)
        self.assertEqual(img1_notes[0]["is_image"], True)
        self.assertEqual(img1_notes[0]["group_type"], "folder")
        self.assertEqual(img1_notes[0]["group_title"], "FCO 82 Box 14")
        self.assertEqual(img1_notes[0]["item_type"], "note")

        img2_anns = [a for a in anns if a["doc_id"] == img2["id"]]
        self.assertEqual(len(img2_anns), 1)
        self.assertEqual(img2_anns[0]["is_image"], True)
        self.assertEqual(img2_anns[0]["group_type"], "folder")
        self.assertEqual(img2_anns[0]["group_key"], img1_notes[0]["group_key"])
        self.assertEqual(img2_anns[0]["item_type"], "annotation")

        # Verify single-page PDF in same folder stays document-grouped (NOT image archive) + deduplicated
        pdf_notes = [n for n in notes if n["doc_id"] == pdf1["id"]]
        self.assertEqual(len(pdf_notes), 1, "Duplicate segment/doc notes on PDF must be deduplicated")
        self.assertEqual(pdf_notes[0]["is_image"], False)
        self.assertEqual(pdf_notes[0]["group_type"], "document")
        self.assertEqual(pdf_notes[0]["group_key"], f"doc::{pdf1['id']}")

        pdf_anns = [a for a in anns if a["doc_id"] == pdf1["id"]]
        self.assertEqual(len(pdf_anns), 1, "Duplicate annotations on PDF must be deduplicated")
        self.assertEqual(pdf_anns[0]["group_type"], "document")

        # Verify unfiled image falls back to document group
        img3_notes = [n for n in notes if n["doc_id"] == img3["id"]]
        self.assertEqual(len(img3_notes), 1)
        self.assertEqual(img3_notes[0]["is_image"], True)
        self.assertEqual(img3_notes[0]["group_type"], "document")

    def test_24_v394_to_v400_upgrade_migration_and_updater(self):
        """v4.0.0: Lossless upgrade from v3.9.4 DB schema, version sync, and zero-JSON1 check."""
        import os, re, sqlite3
        from core import storage, manuscripts, server

        self.assertTrue(server.APP_VERSION.startswith("4."))
        self.assertRegex(server.RELEASE_DATE, r"^\d{4}-\d{2}-\d{2}$")

        # Simulate a v3.9.4 DB state by dropping v4.0 tables, creating a pre-existing project+doc, then re-initializing
        proj = storage.create_project({"name": "Legacy 3.9.4 Project", "description": "Must survive upgrade"})
        doc = storage.create_document({
            "project_id": proj["id"],
            "title": "Ming Veritable Records",
            "filename": "ming_shilu.pdf",
            "file_relpath": "uploads/ming_shilu.pdf",
            "mime_type": "application/pdf",
            "segments": [{"id": "p1", "page_number": "12", "original": "太祖实录卷十二", "user_note": "旧版保留笔记"}],
        })
        conn = storage.get_conn()
        try:
            for tbl in ("manuscript_sections", "manuscripts", "academic_phrases", "writer_media"):
                conn.execute(f"DROP TABLE IF EXISTS {tbl}")
            conn.commit()
        finally:
            conn.close()

        # Re-run v4.0.0 initialization (mirrors startup after upgrading from 3.9.4 -> 4.0.0)
        storage.init_db()
        manuscripts.init_manuscript_tables()

        # Verify legacy project & document survived 100% intact
        got_doc = storage.get_document(doc["id"])
        self.assertIsNotNone(got_doc)
        self.assertEqual(got_doc["title"], "Ming Veritable Records")
        self.assertEqual(got_doc["segments"][0]["user_note"], "旧版保留笔记")

        # Verify v4.0 manuscript & warehouse tables work seamlessly on the upgraded DB
        ms = manuscripts.create_manuscript(proj["id"], "v4.0 升级后新论文")
        self.assertTrue(ms["id"].startswith("ms_"))
        mats = manuscripts.get_project_materials(proj["id"], current_manuscript_id=ms["id"])
        self.assertEqual(len(mats["notes"]), 1)
        self.assertEqual(mats["notes"][0]["group_type"], "document")

        # Verify zero SQLite JSON1 functions across core/*.py
        core_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "core")
        for fn in os.listdir(core_dir):
            if fn.endswith(".py"):
                with open(os.path.join(core_dir, fn), "r", encoding="utf-8") as cf:
                    content = cf.read()
                self.assertIsNone(
                    re.search(r"\bjson_(?:extract|each|tree|array|object|set|insert|replace|remove|valid)\s*\(", content),
                    f"Forbidden SQLite JSON1 function found in core/{fn}",
                )


    def test_25_folder_import_path_grouping_cross_project_and_css_flex(self):
        """v4.0.1: Filename-derived image folder grouping, cross-project warehouse & phrases, and CSS flex-shrink guard."""
        from core import storage, manuscripts
        p1 = storage.create_project({"name": "UNESCO 档案项目"})
        p2 = storage.create_project({"name": "冷战科技外交项目"})

        # 1. Image imported via "导入文件夹" -> custom_folder="" but filename carries directory path
        img1 = storage.create_document({
            "project_id": p1["id"],
            "title": "IMG_20261127_151504",
            "filename": "UNESCO档案馆拍摄/551.46/IMG_20261127_151504.jpg",
            "mime_type": "image/jpeg",
            "segments": [{"id": "seg_1", "page_number": "1", "original": "UNESCO doc 1", "translation": "联教组织文件1", "user_note": "第一张档案笔记"}],
            "custom_folder": "",
        })
        img2 = storage.create_document({
            "project_id": p1["id"],
            "title": "IMG_20261127_150553",
            "filename": "UNESCO档案馆拍摄/551.46/IMG_20261127_150553.jpg",
            "mime_type": "image/jpeg",
            "segments": [{"id": "seg_1", "page_number": "1", "original": "UNESCO doc 2", "translation": "联教组织文件2", "user_note": "第二张档案笔记"}],
            "custom_folder": "",
        })
        # 2. Image explicitly dissolved back to root (__ROOT__) should NOT group by folder
        img_root = storage.create_document({
            "project_id": p1["id"],
            "title": "IMG_ROOT_001",
            "filename": "UNESCO档案馆拍摄/551.46/IMG_ROOT_001.jpg",
            "mime_type": "image/jpeg",
            "segments": [{"id": "seg_1", "page_number": "1", "original": "Root img", "translation": "散图", "user_note": "移回根目录笔记"}],
            "custom_folder": "",
        })
        storage.update_document(img_root["id"], {"custom_folder": "__ROOT__"})
        # 3. Single-page PDF with folder path in filename must STILL group as individual document
        pdf_in_dir = storage.create_document({
            "project_id": p1["id"],
            "title": "FCO_82_55_2",
            "filename": "UNESCO档案馆拍摄/551.46/FCO_82_55_2.pdf",
            "mime_type": "application/pdf",
            "segments": [{"id": "seg_1", "page_number": "1", "original": "FCO PDF", "translation": "单页PDF", "user_note": "单页PDF笔记"}],
            "custom_folder": "",
        })
        # 4. Second project with same folder name (must NOT collide with P1's folder group) + phrase
        p2_img = storage.create_document({
            "project_id": p2["id"],
            "title": "IMG_P2_001",
            "filename": "UNESCO档案馆拍摄/551.46/IMG_P2_001.jpg",
            "mime_type": "image/jpeg",
            "segments": [{"id": "seg_1", "page_number": "1", "original": "P2 doc", "translation": "项目二档案", "user_note": "项目二跨项目笔记"}],
            "custom_folder": "",
        })
        phr1 = manuscripts.create_phrase("项目一专属表达句式", project_id=p1["id"], category="analysis")
        phr2 = manuscripts.create_phrase("项目二专属表达句式", project_id=p2["id"], category="analysis")

        # Verify P1 grouping
        mats_p1 = manuscripts.get_project_materials(p1["id"])
        by_doc_p1 = {n["doc_id"]: n for n in mats_p1["notes"]}
        self.assertEqual(by_doc_p1[img1["id"]]["group_type"], "folder")
        self.assertEqual(by_doc_p1[img2["id"]]["group_type"], "folder")
        self.assertEqual(by_doc_p1[img1["id"]]["group_title"], "UNESCO档案馆拍摄/551.46")
        self.assertEqual(by_doc_p1[img1["id"]]["group_key"], by_doc_p1[img2["id"]]["group_key"])
        self.assertEqual(by_doc_p1[img_root["id"]]["group_type"], "document")
        self.assertEqual(by_doc_p1[pdf_in_dir["id"]]["group_type"], "document")
        # Verify '规范书目' excludes image-format archive files while keeping PDFs/books
        bib_doc_ids = {b["doc_id"] for b in mats_p1["bibliography"]}
        self.assertIn(pdf_in_dir["id"], bib_doc_ids)
        self.assertNotIn(img1["id"], bib_doc_ids)
        self.assertNotIn(img2["id"], bib_doc_ids)
        self.assertNotIn(img_root["id"], bib_doc_ids)

        # Verify cross-project __ALL__ aggregation & HTTP endpoint
        ms_p1 = manuscripts.create_manuscript(p1["id"], "跨项目论文测试")
        sec_id = ms_p1["sections"][0]["id"]
        # Cite P2's note inside P1's manuscript
        p2_note_id = f"segnote_{p2_img['id']}_seg_1"
        manuscripts.update_manuscript(
            ms_p1["id"],
            {"footnotes": {"fn_cross": {"doc_id": p2_img["id"], "segment_id": "seg_1", "material_id": p2_note_id, "text": "P2 cite"}}},
        )
        manuscripts.update_section(sec_id, {"content_html": '<p>跨项目引用<span class="fn-ref" data-fn-id="fn_cross">1</span>。</p>'})

        status, _, body = self._request(
            "GET",
            f"/api/projects/__ALL__/materials?manuscript_id={ms_p1['id']}",
        )
        self.assertEqual(status, 200)
        all_notes = {n["doc_id"]: n for n in body["notes"]}
        self.assertIn(img1["id"], all_notes)
        self.assertIn(p2_img["id"], all_notes)
        self.assertEqual(all_notes[p2_img["id"]]["project_name"], "冷战科技外交项目")
        self.assertNotEqual(all_notes[img1["id"]]["group_key"], all_notes[p2_img["id"]]["group_key"])
        self.assertTrue(all_notes[p2_img["id"]]["cited_in_current"])

        # Verify cross-project phrases endpoint
        p_status, _, p_body = self._request("GET", "/api/phrases?project_id=__ALL__")
        self.assertEqual(p_status, 200)
        pids = {x["id"] for x in p_body["phrases"]}
        self.assertIn(phr1["id"], pids)
        self.assertIn(phr2["id"], pids)

        # Static CSS regression guard: .writer-mat-group MUST have flex-shrink: 0
        css_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "web", "writer.css")
        with open(css_path, "r", encoding="utf-8") as cf:
            css_text = cf.read()
        import re
        m_grp = re.search(r"\.writer-mat-group\s*\{([^}]*)\}", css_text)
        self.assertIsNotNone(m_grp)
        self.assertIn("flex-shrink: 0", m_grp.group(1))

    def test_26_v41_foundation_offline_logging_backups_sha256_and_rollback(self) -> None:
        """v4.1-alpha.1: Modular routes, strict offline guard, rotating redacted logs, cold backups, SHA256 & ES module."""
        from core import llm_client, logging_utils, storage, updater

        # 1. Static serving of new v4.1 foundation assets (tokens.css + ES module)
        st_css, hdr_css, body_css = self._request("GET", "/tokens.css")
        self.assertEqual(st_css, 200)
        self.assertIn("text/css", (hdr_css.get("Content-Type") or hdr_css.get("content-type") or ""))
        self.assertIn("--dl-status-safe", body_css.decode("utf-8"))

        st_js, hdr_js, body_js = self._request("GET", "/modules/v41_foundation.js")
        self.assertEqual(st_js, 200)
        self.assertIn("javascript", (hdr_js.get("Content-Type") or hdr_js.get("content-type") or ""))
        self.assertIn("toggleOfflineMode", body_js.decode("utf-8"))

        # 2. Strict offline mode toggle + hard network block on external URLs (loopback allowed)
        st_on, _, raw_on = self._request(
            "POST",
            "/api/system/offline-mode",
            body={"enabled": True},
            headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"},
        )
        self.assertEqual(st_on, 200)
        self.assertTrue(raw_on["strict_offline_mode"])

        # External commercial endpoint must be blocked
        with self.assertRaises(RuntimeError) as ctx:
            llm_client._enforce_offline_policy("https://api.openai.com/v1/chat/completions")
        self.assertIn("严格本地离线模式", str(ctx.exception))

        # Localhost Ollama/LM Studio must remain allowed
        llm_client._enforce_offline_policy("http://127.0.0.1:11434/api/chat")
        llm_client._enforce_offline_policy("http://localhost:1234/v1/chat/completions")

        # Turn offline mode back off cleanly
        st_off, _, raw_off = self._request(
            "POST",
            "/api/system/offline-mode",
            body={"enabled": False},
            headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"},
        )
        self.assertEqual(st_off, 200)
        self.assertFalse(raw_off["strict_offline_mode"])

        # 3. Rotating logger + sensitive redaction + diagnostic download endpoint
        log_path = logging_utils.setup_rotating_logging(storage.DATA_DIR, redirect_stdio=False)
        logging_utils.get_logger("test").info("Testing redaction sk-1234567890abcdef123456 and Bearer secret_token_xyz999")
        self.assertTrue(log_path.exists())
        st_diag, _, raw_diag = self._request("GET", "/api/system/diagnostic-log")
        self.assertEqual(st_diag, 200)
        diag_text = raw_diag.decode("utf-8") if isinstance(raw_diag, (bytes, bytearray)) else str(raw_diag)
        self.assertIn("DocuLab", diag_text)
        self.assertNotIn("sk-1234567890abcdef123456", diag_text)
        self.assertNotIn("secret_token_xyz999", diag_text)
        self.assertIn("***REDACTED***", diag_text)

        # 4. Daily & manual SQLite cold backups
        daily = storage.ensure_daily_cold_backup(keep_days=7)
        self.assertIsNotNone(daily)
        st_bk, _, raw_bk = self._request(
            "POST",
            "/api/system/backups",
            body={"label": "test_snap"},
            headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"},
        )
        self.assertEqual(st_bk, 200)
        bk_data = raw_bk
        self.assertTrue(bk_data["ok"])
        self.assertGreaterEqual(len(bk_data["db_snapshots"]), 1)

        # 5. Hot-update SHA256 mismatch rejection & code backup creation
        with self.assertRaises(ValueError) as sha_ctx:
            updater.prepare_and_launch_zip_update(b"x" * 2048, "4.1.0-alpha.1", self.port, expected_sha256="0" * 64)
        self.assertIn("SHA256", str(sha_ctx.exception))

        code_bk = updater.backup_current_code("4.1.0-alpha.1")
        self.assertIsNotNone(code_bk)
        self.assertTrue(code_bk.exists())


    def test_27_v41_alpha2_revisions_diff_restore_and_clean_repo_ui(self) -> None:
        """v4.1-alpha.2: Draft version snapshots, red/green Diff, safe restore, image tools & airy repo UI."""
        import os as _os
        import re as _re

        # 1. Static serving of new ES modules (image_tools.js & version_diff.js)
        for mod_path, needle in [
            ("/modules/image_tools.js", "btnInvertImage"),
            ("/modules/version_diff.js", "v41VersionModal"),
        ]:
            st_m, hdr_m, body_m = self._request("GET", mod_path)
            self.assertEqual(st_m, 200, f"{mod_path} should serve 200")
            self.assertIn("javascript", (hdr_m.get("Content-Type") or hdr_m.get("content-type") or ""))
            self.assertIn(needle, body_m.decode("utf-8"))

        # 2. Create project & manuscript, edit section -> auto snapshot
        proj = self.storage.create_project({"name": "Alpha2 Revisions Proj"})
        st_m, _, m_res = self._request("POST", "/api/manuscripts", {
            "project_id": proj["id"],
            "title": "近代史料版本追踪测试",
            "citation_style": "lishi",
        })
        self.assertEqual(st_m, 200)
        ms = m_res["manuscript"]
        sec_id = ms["sections"][0]["id"]

        st_u1, _, _ = self._request("PUT", f"/api/sections/{sec_id}", {
            "content_html": "<p>第一版正文：明清江南市镇在十六世纪以后迅速发展。</p>",
            "footnotes": {},
        })
        self.assertEqual(st_u1, 200)

        # Create manual milestone snapshot
        st_ms, _, rev_ms = self._request("POST", f"/api/manuscripts/{ms['id']}/revisions", {
            "section_id": sec_id,
            "label": "初稿定稿",
            "is_milestone": True,
        })
        self.assertEqual(st_ms, 200)
        self.assertTrue(rev_ms.get("ok"))
        milestone_rev = rev_ms["revision"]
        self.assertEqual(milestone_rev["label"], "初稿定稿")
        self.assertTrue(milestone_rev["is_milestone"])

        # Edit section again so current differs from milestone
        st_u2, _, _ = self._request("PUT", f"/api/sections/{sec_id}", {
            "content_html": "<p>第二版正文：明清江南市镇在十六世纪以后迅速发展，并形成了跨区域丝绸贸易网络。</p>",
            "footnotes": {},
        })
        self.assertEqual(st_u2, 200)

        # List revisions for this section
        st_list, _, list_res = self._request(
            "GET", f"/api/manuscripts/{ms['id']}/revisions?section_id={sec_id}"
        )
        self.assertEqual(st_list, 200)
        revs = list_res["revisions"]
        self.assertGreaterEqual(len(revs), 1)
        self.assertTrue(any(r["id"] == milestone_rev["id"] for r in revs))

        # Red/Green diff against current
        st_diff, _, diff_res = self._request("GET", f"/api/revisions/{milestone_rev['id']}/diff")
        self.assertEqual(st_diff, 200)
        self.assertTrue(diff_res.get("ok"))
        blocks = diff_res.get("blocks") or []
        self.assertTrue(any(b.get("type") == "insert" for b in blocks))
        self.assertTrue(any(b.get("type") == "delete" for b in blocks))
        self.assertGreater(diff_res["summary"]["added_paragraphs"], 0)
        self.assertGreater(diff_res["summary"]["word_delta"], 0)

        # Restore milestone -> restores old HTML and saves a pre-rollback safety snapshot
        st_rst, _, rst_res = self._request("POST", f"/api/revisions/{milestone_rev['id']}/restore", {})
        self.assertEqual(st_rst, 200)
        self.assertTrue(rst_res.get("ok"))
        self.assertIn("第一版正文", rst_res["section"]["content_html"])
        self.assertNotIn("丝绸贸易网络", rst_res["section"]["content_html"])

        # Confirm pre-rollback safety backup exists in revision list
        st_list2, _, list_res2 = self._request(
            "GET", f"/api/manuscripts/{ms['id']}/revisions?section_id={sec_id}"
        )
        self.assertEqual(st_list2, 200)
        self.assertTrue(
            any("回滚前" in (r.get("label") or "") for r in list_res2["revisions"]),
            "Restore must auto-create a pre-rollback safety backup snapshot",
        )

        # 3. Airy 史料仓库 CSS & HTML regression guards (including flex-shrink: 0 intact)
        css_path = _os.path.join(_os.path.dirname(_os.path.dirname(__file__)), "web", "writer.css")
        with open(css_path, "r", encoding="utf-8") as cf:
            css_text = cf.read()
        self.assertIn("-webkit-line-clamp: 3", css_text)
        self.assertIn(".writer-mat-item.is-annotation", css_text)
        self.assertIn(".writer-mat-item.is-note", css_text)
        self.assertIn(".writer-mat-item.is-expanded .writer-mat-quote", css_text)
        for cls in (".writer-mat-group", ".writer-mat-item", ".writer-mat-card"):
            m_cls = _re.search(rf"{_re.escape(cls)}\s*\{{([^}}]*)\}}", css_text)
            self.assertIsNotNone(m_cls, f"Missing CSS block for {cls}")
            self.assertIn("flex-shrink: 0", m_cls.group(1), f"{cls} must preserve flex-shrink: 0")


    def test_28_v41_alpha3_checklist_offline_ocr_crypto_json_tasks_and_validators(self) -> None:
        """v4.1-alpha.3: Citation checklist with author notes, encrypted backup, JSON export, cold restore, offline OCR probe, cancellable tasks & validators."""
        import base64 as _b64
        import io as _io
        import time as _time
        import zipfile as _zf
        from core import backup_crypto, task_queue

        # 1. Static serving of new ES modules
        for mod_path, needle in [
            ("/modules/citation_checklist.js", "v41ChecklistModal"),
            ("/modules/task_and_focus.js", "v41TaskDock"),
        ]:
            st_m, hdr_m, body_m = self._request("GET", mod_path)
            self.assertEqual(st_m, 200)
            self.assertIn("javascript", (hdr_m.get("Content-Type") or hdr_m.get("content-type") or ""))
            self.assertIn(needle, body_m.decode("utf-8"))

        # 2. Pure Citation Checklist (library + author custom footnote + editable author check note + MD/HTML export)
        proj = self.storage.create_project({"name": "Alpha3 Audit Proj"})
        doc = self.storage.create_document({
            "project_id": proj["id"],
            "title": "近代海关贸易报告",
            "bib": {"category": "book", "title": "近代海关贸易报告", "authors": "陈诗启"},
            "segments": [{"id": "s1", "pdf_page": 12, "original": "1875年上海港丝绸出口显著增长。", "translation": "1875年上海港丝绸出口显著增长。"}],
        })
        st_m, _, m_res = self._request("POST", "/api/manuscripts", {
            "project_id": proj["id"],
            "title": "引文核对表实测论文",
            "citation_style": "lishi",
        })
        self.assertEqual(st_m, 200)
        ms = m_res["manuscript"]
        sec_id = ms["sections"][0]["id"]
        st_u, _, _ = self._request("PUT", f"/api/sections/{sec_id}", {
            "content_html": (
                '<p>“1875年上海港丝绸出口显著增长。”<span class="fn-ref" data-fn-id="fn_lib">[1]</span>'
                '另据地方口述材料记载。<span class="fn-ref" data-fn-id="fn_custom">[2]</span></p>'
            ),
            "footnotes": {
                "fn_lib": {"id": "fn_lib", "doc_id": doc["id"], "page_number": "12", "segment_id": "s1"},
                "fn_custom": {"id": "fn_custom", "custom_text": "作者自填注释：2025年8月访谈苏州丝绸厂退休工人记录。"},
            },
        })
        self.assertEqual(st_u, 200)

        st_ck, _, ck_data = self._request("GET", f"/api/manuscripts/{ms['id']}/citation-checklist")
        self.assertEqual(st_ck, 200)
        self.assertEqual(ck_data["summary"]["total"], 2)
        self.assertEqual(ck_data["summary"]["custom_notes"], 1)
        by_id = {it["fn_id"]: it for it in ck_data["items"]}
        self.assertEqual(by_id["fn_lib"]["source_kind"], "library")
        self.assertEqual(by_id["fn_custom"]["source_kind"], "author_custom")
        self.assertIn("作者自填注释", by_id["fn_custom"]["formatted_footnote"])

        # Save author verification check + custom verification note
        st_sv, _, sv_res = self._request("POST", f"/api/manuscripts/{ms['id']}/citation-checklist", {
            "fn_id": "fn_custom",
            "checked": True,
            "author_note": "已复核原始录音稿，时间无误",
        })
        self.assertEqual(st_sv, 200)
        self.assertTrue(sv_res["ok"])

        # Export Markdown & HTML checklists
        st_md, _, raw_md = self._request("GET", f"/api/manuscripts/{ms['id']}/citation-checklist/export?format=md")
        self.assertEqual(st_md, 200)
        md_txt = raw_md.decode("utf-8") if isinstance(raw_md, (bytes, bytearray)) else str(raw_md)
        self.assertIn("作者自填注释", md_txt)
        self.assertIn("已复核原始录音稿，时间无误", md_txt)
        self.assertIn("[x]", md_txt)

        st_ht, _, raw_ht = self._request("GET", f"/api/manuscripts/{ms['id']}/citation-checklist/export?format=html")
        self.assertEqual(st_ht, 200)
        ht_txt = raw_ht.decode("utf-8") if isinstance(raw_ht, (bytes, bytearray)) else str(raw_ht)
        self.assertIn("<table>", ht_txt)
        self.assertIn("已复核原始录音稿，时间无误", ht_txt)

        # 3. Encrypted backup (.dlbak) roundtrip + wrong-password rejection
        st_enc, _, enc_bytes = self._request("POST", "/api/system/backup-encrypted", {
            "password": "MySecret2026!",
            "include_uploads": False,
        })
        self.assertEqual(st_enc, 200)
        self.assertTrue(enc_bytes.startswith(b"DLBK1"))
        with self.assertRaises(ValueError):
            backup_crypto.decrypt_backup_bytes(enc_bytes, "WrongPass")
        plain_zip = backup_crypto.decrypt_backup_bytes(enc_bytes, "MySecret2026!")
        with _zf.ZipFile(_io.BytesIO(plain_zip), "r") as zf:
            self.assertIsNone(zf.testzip())

        # 4. Structured JSON export (no API keys)
        st_js, _, json_exp = self._request("GET", "/api/system/export-json")
        self.assertEqual(st_js, 200)
        self.assertEqual(json_exp["schema"], "doculab.export.v1")
        self.assertGreaterEqual(len(json_exp["projects"]), 1)

        # 5. Cold backup one-click restore + traversal block
        st_bk, _, bk_res = self._request("POST", "/api/system/backups", {"label": "alpha3_restore_test"})
        self.assertEqual(st_bk, 200)
        snap_name = bk_res["snapshot"]
        st_bad_r, _, _ = self._request("POST", "/api/system/backups/restore", {"snapshot": "../doculab.db"})
        self.assertEqual(st_bad_r, 400)
        st_ok_r, _, ok_r = self._request("POST", "/api/system/backups/restore", {"snapshot": snap_name})
        self.assertEqual(st_ok_r, 200)
        self.assertTrue(ok_r["ok"])
        self.assertEqual(ok_r["restored"], snap_name)

        # 6. Offline status includes offline_ocr engine probe
        st_off, _, off_res = self._request("GET", "/api/system/offline-status?probe=0")
        self.assertEqual(st_off, 200)
        self.assertIn("offline_ocr", off_res["local_runtimes"])
        self.assertIn("engines", off_res["local_runtimes"]["offline_ocr"])

        # 7. Cancellable background task queue
        def _slow_worker(tid, report, is_cancelled):
            for i in range(20):
                if is_cancelled():
                    return {"stopped_at": i}
                report(i, 20, f"step {i}")
                _time.sleep(0.03)
            return {"done": True}

        t_obj = task_queue.submit_task("测试可取消任务", "test", _slow_worker, total=20)
        st_tl, _, tl_res = self._request("GET", "/api/tasks")
        self.assertEqual(st_tl, 200)
        self.assertTrue(any(t["id"] == t_obj["id"] for t in tl_res["tasks"]))
        st_tc, _, tc_res = self._request("POST", f"/api/tasks/{t_obj['id']}/cancel", {})
        self.assertEqual(st_tc, 200)
        self.assertTrue(tc_res["ok"])

        # 8. Input boundary validation guard on document update
        st_val, _, val_res = self._request("PUT", f"/api/documents/{doc['id']}", {"title": "A" * 600})
        self.assertEqual(st_val, 400)
        self.assertIn("上限", val_res.get("error", ""))


    def test_29_v41_alpha31_decouple_manuscripts_from_projects(self) -> None:
        """v4.1-alpha.3.1: Manuscripts are global/decoupled from projects; deleting a project preserves manuscripts."""
        p1 = self.storage.create_project({"name": "书库A：海洋史"})
        p2 = self.storage.create_project({"name": "书库B：外交档案"})

        # 1. Create a manuscript in p1 and a standalone manuscript with no project_id
        st1, _, m1_res = self._request("POST", "/api/manuscripts", {"project_id": p1["id"], "title": "论文一：跨洋合作"})
        self.assertEqual(st1, 200)
        m1 = m1_res["manuscript"]

        st2, _, m2_res = self._request("POST", "/api/manuscripts", {"title": "论文二：无绑定跨库写作"})
        self.assertEqual(st2, 200)
        m2 = m2_res["manuscript"]
        self.assertEqual(m2["project_id"], "")

        # 2. Global list (no project_id or __ALL__) returns both regardless of active project p2
        st_all, _, all_res = self._request("GET", "/api/manuscripts")
        self.assertEqual(st_all, 200)
        ids = {m["id"] for m in all_res["manuscripts"]}
        self.assertIn(m1["id"], ids)
        self.assertIn(m2["id"], ids)

        # 3. Deleting project p1 MUST NOT delete or strand m1; its project_id is cleared cleanly
        st_del, _, del_res = self._request("DELETE", f"/api/projects/{p1['id']}")
        self.assertEqual(st_del, 200)
        self.assertTrue(del_res.get("ok"))

        st_get, _, m1_after = self._request("GET", f"/api/manuscripts/{m1['id']}")
        self.assertEqual(st_get, 200)
        self.assertEqual(m1_after["manuscript"]["id"], m1["id"])
        self.assertEqual(m1_after["manuscript"]["project_id"], "")
        void_p2 = p2["id"]
        self.assertTrue(bool(void_p2))


    def test_30_v41_beta3_external_bib_importers(self) -> None:
        """v4.1-beta.3: External bibliography importers (Zotero RO/EndNote/RIS/BibTeX + XXE guard & dedup)."""
        import os
        import sqlite3
        import tempfile
        import urllib.parse

        # 1. Static JS module served cleanly
        st_m, _, raw_m = self._request("GET", "/modules/bib_import.js")
        self.assertEqual(st_m, 200)
        self.assertGreater(len(raw_m), 100)

        proj = self.storage.create_project({"name": "Phase2 外部书目导入测试库"})
        pid = proj["id"]

        # 2. XXE security rejection on EndNote XML
        xxe_xml = '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><xml><records><record><titles><title>&xxe;</title></titles></record></records></xml>'
        st_xxe, _, res_xxe = self._request("POST", "/api/import/bib/preview", {"text": xxe_xml, "filename": "evil.xml"})
        self.assertEqual(st_xxe, 400)
        self.assertIn("ENTITY", res_xxe.get("error", ""))

        # 3. Valid EndNote XML, RIS, .enw, BibTeX preview & deduplicated import
        en_xml = """<?xml version="1.0" encoding="UTF-8"?>
<xml><records><record>
  <ref-type name="Book">6</ref-type>
  <contributors><authors><author>蒋廷黻</author></authors></contributors>
  <titles><title>中国近代史</title></titles>
  <dates><year>1938</year></dates>
  <publisher>商务印书馆</publisher>
  <pub-location>长沙</pub-location>
</record></records></xml>"""
        st_xp, _, xp = self._request("POST", "/api/import/bib/preview", {"text": en_xml, "filename": "test.xml"})
        self.assertEqual(st_xp, 200)
        self.assertEqual(xp["format"], "endnote_xml")
        self.assertEqual(xp["count"], 1)

        st_xi, _, xi = self._request("POST", "/api/import/bib/import", {"project_id": pid, "text": en_xml, "filename": "test.xml", "folder_name": "近代通史"})
        self.assertEqual(st_xi, 200)
        self.assertEqual(xi["imported"], 1)
        self.assertEqual(xi["skipped_duplicates"], 0)

        # Re-importing same record must deduplicate
        st_xi2, _, xi2 = self._request("POST", "/api/import/bib/import", {"project_id": pid, "text": en_xml, "filename": "test.xml"})
        self.assertEqual(st_xi2, 200)
        self.assertEqual(xi2["imported"], 0)
        self.assertEqual(xi2["skipped_duplicates"], 1)

        ris_txt = "TY  - JOUR\nTI  - Maritime Customs and Late Qing Finance\nAU  - Chen, Li\nJO  - Modern Asian Studies\nPY  - 2021\nDO  - 10.1017/S0026749X2100001\nER  - \n"
        st_ri, _, ri = self._request("POST", "/api/import/bib/import", {"project_id": pid, "text": ris_txt, "filename": "cnki.ris"})
        self.assertEqual(st_ri, 200)
        self.assertEqual(ri["format"], "ris")
        self.assertEqual(ri["imported"], 1)

        enw_txt = "%0 Book\n%T 甲午战争史\n%A 戚其章\n%D 1990\n%I 人民出版社\n%C 北京\n"
        st_ei, _, ei = self._request("POST", "/api/import/bib/import", {"project_id": pid, "text": enw_txt, "filename": "jiawu.enw"})
        self.assertEqual(st_ei, 200)
        self.assertEqual(ei["format"], "enw")
        self.assertEqual(ei["imported"], 1)

        bib_txt = "@article{wang2020,\n  author = {Wang, Wei},\n  title = {Qing Treaty Ports},\n  journal = {Journal of Economic History},\n  year = {2020},\n  pages = {101-130}\n}"
        st_bi, _, bi = self._request("POST", "/api/import/bib/import", {"project_id": pid, "text": bib_txt, "filename": "refs.bib"})
        self.assertEqual(st_bi, 200)
        self.assertEqual(bi["format"], "bibtex")
        self.assertEqual(bi["imported"], 1)

        # 4. Zotero local SQLite read-only reader (verify source DB bytes untouched!)
        with tempfile.TemporaryDirectory() as zdir:
            zdb = os.path.join(zdir, "zotero.sqlite")
            pdf_dir = os.path.join(zdir, "storage", "ABCD1234")
            os.makedirs(pdf_dir, exist_ok=True)
            pdf_file = os.path.join(pdf_dir, "treaty_1895.pdf")
            with open(pdf_file, "wb") as pf:
                pf.write(b"%PDF-1.4\n%mock")

            conn = sqlite3.connect(zdb)
            conn.executescript("""
                CREATE TABLE itemTypes (itemTypeID INTEGER PRIMARY KEY, typeName TEXT);
                CREATE TABLE items (itemID INTEGER PRIMARY KEY, itemTypeID INTEGER, key TEXT, dateModified TEXT);
                CREATE TABLE deletedItems (itemID INTEGER PRIMARY KEY);
                CREATE TABLE fields (fieldID INTEGER PRIMARY KEY, fieldName TEXT);
                CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value TEXT);
                CREATE TABLE itemData (itemID INTEGER, fieldID INTEGER, valueID INTEGER);
                CREATE TABLE creators (creatorID INTEGER PRIMARY KEY, firstName TEXT, lastName TEXT);
                CREATE TABLE itemCreators (itemID INTEGER, creatorID INTEGER, orderIndex INTEGER);
                CREATE TABLE collections (collectionID INTEGER PRIMARY KEY, collectionName TEXT, parentCollectionID INTEGER);
                CREATE TABLE collectionItems (collectionID INTEGER, itemID INTEGER);
                CREATE TABLE itemAttachments (itemID INTEGER PRIMARY KEY, parentItemID INTEGER, path TEXT, contentType TEXT);
                CREATE TABLE tags (tagID INTEGER PRIMARY KEY, name TEXT);
                CREATE TABLE itemTags (itemID INTEGER, tagID INTEGER);

                INSERT INTO itemTypes VALUES (1, 'book'), (14, 'attachment');
                INSERT INTO items VALUES (10, 1, 'ITEMKEY1', '2026-01-01 00:00:00'), (11, 14, 'ABCD1234', '2026-01-01 00:00:00');
                INSERT INTO fields VALUES (1, 'title'), (2, 'date'), (3, 'publisher');
                INSERT INTO itemDataValues VALUES (1, '马关条约档案汇编'), (2, '1895'), (3, '中华书局');
                INSERT INTO itemData VALUES (10, 1, 1), (10, 2, 2), (10, 3, 3);
                INSERT INTO creators VALUES (1, '', '故宫博物院');
                INSERT INTO itemCreators VALUES (10, 1, 0);
                INSERT INTO collections VALUES (5, '甲午外交档案', NULL);
                INSERT INTO collectionItems VALUES (5, 10);
                INSERT INTO itemAttachments VALUES (11, 10, 'storage:treaty_1895.pdf', 'application/pdf');
                INSERT INTO tags VALUES (1, '外交史');
                INSERT INTO itemTags VALUES (10, 1);
            """)
            conn.commit()
            conn.close()
            from pathlib import Path as _P
            from core import storage as _st
            before_bytes = _P(zdb).read_bytes()

            st_zp, _, zp = self._request("GET", f"/api/import/zotero/probe?db_path={urllib.parse.quote(zdb)}")
            self.assertEqual(st_zp, 200)
            self.assertTrue(zp["found"])
            self.assertEqual(zp["total_items"], 1)
            self.assertEqual(zp["collections"][0]["name"], "甲午外交档案")

            st_zbad, _, _ = self._request("POST", "/api/import/zotero/preview", {"db_path": zdb, "collection_id": "not_an_int"})
            self.assertEqual(st_zbad, 400)

            st_zprev, _, zprev = self._request("POST", "/api/import/zotero/preview", {"db_path": zdb, "collection_id": 5})
            self.assertEqual(st_zprev, 200)
            self.assertEqual(zprev["count"], 1)
            self.assertEqual(zprev["items"][0]["title"], "马关条约档案汇编")
            self.assertTrue(zprev["items"][0]["pdf_path"].endswith("treaty_1895.pdf"))

            before_pdf = _P(pdf_file).read_bytes()
            st_zimp, _, zimp = self._request(
                "POST",
                "/api/import/zotero/import",
                {"project_id": pid, "db_path": zdb, "collection_id": 5, "folder_name": "Zotero导入", "import_pdfs": True},
            )
            self.assertEqual(st_zimp, 200)
            self.assertEqual(zimp["imported"], 1)
            self.assertEqual(zimp["pdfs_imported"], 1)
            self.assertEqual(before_bytes, _P(zdb).read_bytes())
            self.assertEqual(before_pdf, _P(pdf_file).read_bytes())
            imported_doc = _st.get_document(zimp["created_ids"][0])
            self.assertEqual(imported_doc["mime_type"], "application/pdf")
            self.assertEqual(imported_doc["doc_type"], "pdf")
            self.assertEqual(imported_doc["custom_folder"], "Zotero导入")
            self.assertTrue((_st.UPLOADS_DIR / imported_doc["file_relpath"]).is_file())
            # 5. Create a brand-new research project while importing from Zotero & BibTeX
            st_znew, _, znew = self._request(
                "POST",
                "/api/import/zotero/import",
                {"project_id": "__NEW__", "create_project_name": "甲午外交专库", "db_path": zdb, "collection_id": 5, "import_pdfs": True},
            )
            self.assertEqual(st_znew, 200)
            self.assertEqual(znew["imported"], 1)
            self.assertEqual(znew["pdfs_imported"], 1)
            self.assertEqual(znew["created_project"]["name"], "甲午外交专库")
            self.assertIsNotNone(_st.get_project(znew["created_project"]["id"]))

            st_bnew, _, bnew = self._request(
                "POST",
                "/api/import/bib/import",
                {"project_id": "__NEW__", "create_project_name": "", "text": bib_txt, "filename": "TreatyPorts.bib"},
            )
            self.assertEqual(st_bnew, 200)
            self.assertEqual(bnew["imported"], 1)
            self.assertEqual(bnew["created_project"]["name"], "TreatyPorts")


    def test_31_v41_bib_language_routing_and_per_footnote_override(self):
        """v4.1.0: Smart bib language auto-routing (default), explicit bib language, and per-footnote style override."""
        from core import citation_formatter

        # 1. Smart auto-detection: English book with parenthetical Chinese term stays Foreign (Chicago 18th)
        en_with_cjk = {
            "category": "book",
            "author": "John King Fairbank",
            "title": "Trade and Diplomacy on the China Coast (近代中国通商)",
            "publisher": "Harvard University Press",
            "year": "1953",
        }
        self.assertFalse(citation_formatter.is_chinese_bib(en_with_cjk))

        # Chinese article with English acronym stays Chinese (《历史研究》)
        zh_with_en = {
            "category": "article",
            "author": "张三",
            "title": "近代中国的 YMCA 社会调查",
            "journal": "历史研究",
            "year": "2024",
            "issue": "2",
        }
        self.assertTrue(citation_formatter.is_chinese_bib(zh_with_en))

        # Japanese kana title defaults to Foreign (Chicago 18th) unless overridden
        ja_book = {
            "category": "book",
            "author": "宮崎市定",
            "title": "アジア史研究の課題",
            "publisher": "岩波書店",
            "year": "1975",
        }
        self.assertFalse(citation_formatter.is_chinese_bib(ja_book))

        # Explicit bib language override wins over auto-detection
        en_forced_zh = dict(en_with_cjk, language="zh")
        self.assertTrue(citation_formatter.is_chinese_bib(en_forced_zh))
        zh_forced_en = dict(zh_with_en, language="en")
        self.assertFalse(citation_formatter.is_chinese_bib(zh_forced_en))

        # 2. New manuscript defaults to 'auto' and routes Chinese -> 《历史研究》, Foreign -> Chicago 18th
        proj = self.storage.create_project({"name": "Bib Language Routing Test"})
        doc_zh = self.storage.create_document({
            "project_id": proj["id"],
            "title": "中国近代史论",
            "bib": {
                "category": "book",
                "author": "陈寅恪",
                "title": "唐代政治史述论稿",
                "place": "北京",
                "publisher": "生活·读书·新知三联书店",
                "year": "2001",
            },
        })
        doc_en = self.storage.create_document({
            "project_id": proj["id"],
            "title": "Modern China Study",
            "bib": en_with_cjk,
        })

        st, _, m_res = self._request("POST", "/api/manuscripts", {
            "project_id": proj["id"],
            "title": "中英混引默认自动分流测试",
        })
        self.assertEqual(st, 200)
        ms = m_res["manuscript"]
        self.assertEqual(ms["citation_style"], "auto")
        sec_id = ms["sections"][0]["id"]

        # Insert 3 footnotes:
        # fn1 -> Chinese doc (auto -> 《历史研究》)
        # fn2 -> English doc with parenthetical CJK (auto -> Chicago 18th, no publication place for 1953)
        # fn3 -> English doc with explicit per-footnote style_override="lishi"
        st, _, upd = self._request("PUT", f"/api/sections/{sec_id}", {
            "content_html": (
                '<p>中文引文<span class="fn-ref" data-fn-id="fn1">[1]</span>，'
                '英文引文<span class="fn-ref" data-fn-id="fn2">[2]</span>，'
                '破例覆写<span class="fn-ref" data-fn-id="fn3">[3]</span>。</p>'
            ),
            "footnotes": {
                "fn1": {"id": "fn1", "doc_id": doc_zh["id"], "page_number": "18"},
                "fn2": {"id": "fn2", "doc_id": doc_en["id"], "page_number": "45"},
                "fn3": {"id": "fn3", "doc_id": doc_en["id"], "page_number": "50", "style_override": "lishi"},
            },
        })
        self.assertEqual(st, 200)
        rfs = {r["id"]: r for r in upd["manuscript"]["rendered_footnotes"]}
        self.assertIn("《唐代政治史述论稿》", rfs["fn1"]["formatted_text"])
        self.assertIn("第18页", rfs["fn1"]["formatted_text"])
        self.assertIn("*Trade and Diplomacy on the China Coast (近代中国通商)*", rfs["fn2"]["formatted_text"])
        self.assertIn("(Harvard University Press, 1953), 45.", rfs["fn2"]["formatted_text"])
        # fn3 overrides to lishi (consecutive repeat of doc_en -> 同前引，第50页。)
        self.assertEqual(rfs["fn3"]["formatted_text"], "同前引，第50页。")
        self.assertEqual(rfs["fn3"]["style_override"], "lishi")

        # 3. /api/health exposes deterministic 16-char build_fingerprint for same-version restart detection
        st_h, _, health = self._request("GET", "/api/health")
        self.assertEqual(st_h, 200)
        fp = health.get("build_fingerprint") or ""
        self.assertEqual(len(fp), 16)
        self.assertTrue(all(c in "0123456789abcdef" for c in fp))

    def test_32_v41_kimi_k3_and_universal_400_retry(self):
        """v4.1.0: Kimi K3 omits fixed temperature, sets reasoning_effort=low, and vision calls auto-heal HTTP 400."""
        import json as _json
        from unittest import mock as _mock
        from core import llm_client

        # 1. Presets include Moonshot Kimi with K3 models
        presets = _json.loads((self.storage.RESOURCE_DIR / "core/presets.json").read_text(encoding="utf-8"))
        ms_prov = next((p for p in presets["providers"] if p.get("id") == "moonshot"), None)
        self.assertIsNotNone(ms_prov)
        self.assertEqual(ms_prov["base_url"], "https://api.moonshot.cn/v1")
        mids = {m["id"] for m in ms_prov["models"]}
        self.assertTrue({"kimi-k3", "kimi-k3.1-pro", "kimi-k3.2-flash"}.issubset(mids))

        # 2. Kimi K3 vision call omits temperature and sets reasoning_effort="low"
        captured = []
        def _fake_http_ok(url, method="POST", headers=None, payload=None, timeout=180, net_opts=None):
            captured.append(dict(payload or {}))
            return {"choices": [{"message": {"content": "OCR OK"}}]}

        with _mock.patch.object(llm_client, "_http_json", side_effect=_fake_http_ok):
            out = llm_client.call_llm(
                provider={"api_type": "openai", "base_url": "https://api.moonshot.cn/v1", "api_key": "sk-test"},
                model_id="kimi-k3.2-flash",
                system_prompt="You are an OCR engine.",
                user_text="Transcribe this page.",
                image_b64="ZmFrZQ==",
                image_mime="image/png",
                temperature=0.1,
            )
        self.assertEqual(out, "OCR OK")
        self.assertEqual(len(captured), 1)
        self.assertNotIn("temperature", captured[0])
        self.assertEqual(captured[0].get("reasoning_effort"), "low")

        # 3. Any unknown future vision model rejecting temperature with HTTP 400 auto-heals while preserving image
        attempts = []
        def _fake_http_400_then_ok(url, method="POST", headers=None, payload=None, timeout=180, net_opts=None):
            attempts.append(dict(payload or {}))
            if "temperature" in (payload or {}):
                raise RuntimeError("HTTP 400 | invalid temperature: only 1 is allowed")
            return {"choices": [{"message": {"content": "HEALED VISION OK"}}]}

        with _mock.patch.object(llm_client, "_http_json", side_effect=_fake_http_400_then_ok):
            out2 = llm_client.call_llm(
                provider={"api_type": "openai", "base_url": "https://api.future-llm.example/v1", "api_key": "sk-x"},
                model_id="future-vision-v9",
                system_prompt="OCR",
                user_text="Read image",
                image_b64="ZmFrZQ==",
                image_mime="image/jpeg",
                temperature=0.2,
            )
        self.assertEqual(out2, "HEALED VISION OK")
        self.assertEqual(len(attempts), 2)
        self.assertIn("temperature", attempts[0])
        self.assertNotIn("temperature", attempts[1])
        # Multimodal image_url content must be preserved intact on retry
        user_msg = attempts[1]["messages"][-1]["content"]
        self.assertIsInstance(user_msg, list)
        self.assertEqual(user_msg[0]["type"], "image_url")

        # 4. reasoning_tier='high' maps to reasoning_effort='high' on Kimi K3, but is omitted on GPT-4o / Qwen
        tier_caps = []
        def _fake_tier(url, method="POST", headers=None, payload=None, timeout=180, net_opts=None):
            tier_caps.append(dict(payload or {}))
            return {"choices": [{"message": {"content": "OK"}}]}

        with _mock.patch.object(llm_client, "_http_json", side_effect=_fake_tier):
            llm_client.call_llm(
                provider={"api_type": "openai", "base_url": "https://api.moonshot.cn/v1", "api_key": "sk-k"},
                model_id="kimi-k3.1-pro",
                system_prompt="Translate",
                user_text="Hello",
                temperature=0.25,
                reasoning_tier="high",
            )
            llm_client.call_llm(
                provider={"api_type": "openai", "base_url": "https://api.openai.com/v1", "api_key": "sk-o"},
                model_id="gpt-4o",
                system_prompt="Translate",
                user_text="Hello",
                temperature=0.25,
                reasoning_tier="high",
            )
        self.assertEqual(tier_caps[0].get("reasoning_effort"), "high")
        self.assertNotIn("temperature", tier_caps[0])
        self.assertNotIn("reasoning_effort", tier_caps[1])
        self.assertEqual(tier_caps[1].get("temperature"), 0.25)

if __name__ == "__main__":
    unittest.main()
