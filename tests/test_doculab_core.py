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
            "Böhme, Gernot, and Nico Stehr. *The Knowledge Society: The Growing Impact of Scientific Knowledge on Social Relations*. Boston: D. Reidel Publishing Company, 1986.",
        )
        self.assertEqual(
            self.citation.format_auto_footnote(b_en, "42"),
            "Gernot Böhme and Nico Stehr, *The Knowledge Society: The Growing Impact of Scientific Knowledge on Social Relations* (Boston: D. Reidel Publishing Company, 1986), 42.",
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

if __name__ == "__main__":
    unittest.main()
