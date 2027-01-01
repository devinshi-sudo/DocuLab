"""Run as python3 -B -m unittest discover -s tests. Uses a disposable user profile."""
from contextlib import closing
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

tmp = tempfile.TemporaryDirectory()
os.environ.update(HOME=tmp.name, USERPROFILE=tmp.name, DOCULAB_XMU_DATA_DIR=tmp.name + "/data",
                  LOCALAPPDATA=tmp.name, XDG_CONFIG_HOME=tmp.name)
from core import storage, server, llm_client, xmu, minicpm


def post(path, **data):
    # Exercise the real HTTP handler with a memory stream and no listening port.
    handler = server.DocuLabHandler.__new__(server.DocuLabHandler)
    body = json.dumps(data).encode()
    handler.path = "/api/" + path
    handler.rfile = io.BytesIO(body)
    handler.headers = {"Content-Length": str(len(body))}
    responses = []
    handler._send_json = lambda data, status=200: responses.append(data)
    handler.do_POST()
    return responses[0]


class Integration(unittest.TestCase):
    def setUp(self):
        storage.init_db()
        storage.update_settings(dict(ocr_provider_id="minicpm", ocr_model_id=minicpm.MODEL,
                                    translate_provider_id="xmu", translate_model_id="glm-5.3-flash-local"))
        self.campus = post("providers", id="xmu", enabled=True, api_key="fake-unit-test-token",
                           base_url="https://example.invalid", api_type="gemini")["provider"]
        post("providers", id="minicpm", enabled=True)

    def test_separate(self):
        self.assertEqual(storage.CONFIG_DIR.name, "DocuLab-XMU")
        self.assertEqual(storage.get_default_data_dir().name, "DocuLab_XMU_Data")
        self.assertEqual(server.create_server.__defaults__[1], 18765)
        self.assertEqual(storage.DATA_DIR, Path(tmp.name) / "data")

    @patch("core.xmu.request")
    def test_welcome(self, send):
        post("providers", id="xmu", api_key="", enabled=False)
        storage.update_settings(dict(translate_provider_id="openai", translate_model_id="gpt-4o"))
        args = dict(model_id="glm-5.3-flash-local", use_for_translation=False)
        for key in ["", "   ", "bad key", xmu.MASK]:
            self.assertIn("error", post("xmu/bind", api_key=key, **args))
        self.assertFalse(xmu.saved_key())
        r = post("xmu/bind", api_key="new-test-key", **args)
        self.assertEqual(r, dict(ok=True, tested=False))
        send.assert_not_called()
        self.assertEqual(storage.get_settings()["translate_provider_id"], "openai")
        self.assertEqual(storage.get_provider("xmu")["api_key"], xmu.MASK)
        args.update(test=True, use_for_translation=True)
        send.side_effect = RuntimeError("offline")
        self.assertIn("error", post("xmu/bind", api_key="retry-test-key", **args))
        self.assertEqual(xmu.saved_key(), "new-test-key")
        send.side_effect = None
        send.return_value = {"choices": [{"message": {"content": "OK"}}]}
        r = post("xmu/bind", api_key="retry-test-key", **args)
        self.assertEqual(r, dict(ok=True, tested=True))
        self.assertEqual(storage.get_settings()["translate_provider_id"], "xmu")
        self.assertEqual(storage.get_settings()["ocr_provider_id"], "minicpm")
        self.assertEqual(xmu.saved_key(), "retry-test-key")
        self.assertTrue(storage.get_provider("xmu")["enabled"])

    def new_profile(self):
        with closing(storage.get_conn()) as conn, conn:
            conn.execute("DELETE FROM app_settings")
            conn.execute("UPDATE providers SET api_key='' WHERE id='openai'")
        xmu.save_key("")
        storage.init_db()

    def test_model_setup(self):
        self.assertFalse(storage.needs_model_setup())  # bound key alone is sufficient
        self.new_profile()
        self.assertTrue(storage.needs_model_setup())
        args = dict(ocr_provider_id="minicpm", ocr_model_id=minicpm.MODEL,
                    translate_provider_id="xmu", translate_model_id="glm-5.3-flash-local")
        with patch("core.xmu.request") as send:
            for bad in [dict(ocr_provider_id="xmu", ocr_model_id=args["translate_model_id"]),
                        dict(translate_provider_id="minicpm", translate_model_id=minicpm.MODEL),
                        dict(translate_model_id="not-a-model")]:
                self.assertIn("error", post("xmu/setup", **dict(args, **bad)))
                self.assertTrue(storage.needs_model_setup())
            self.assertTrue(post("xmu/setup", **args, bind_key=False)["ok"])
            send.assert_not_called()
        self.assertFalse(xmu.saved_key())
        storage.init_db()
        self.assertFalse(storage.needs_model_setup())
        self.assertEqual({k:storage.get_settings()[k] for k in args}, args)
        self.assertEqual(server._resolve_provider_model("ocr", {})[1], minicpm.MODEL)

    @patch("core.xmu.request")
    def test_setup_binding(self, send):
        self.new_profile()
        args = dict(ocr_provider_id="minicpm", ocr_model_id=minicpm.MODEL,
                    translate_provider_id="xmu", translate_model_id="deepseek-v4.1-flash",
                    bind_key=True, api_key="test-only", test=True)
        send.side_effect = RuntimeError("offline")
        self.assertIn("error", post("xmu/setup", **args))
        self.assertTrue(storage.needs_model_setup())
        self.assertFalse(xmu.saved_key())
        send.side_effect = None
        send.return_value = {"choices":[{"message":{"content":"OK"}}]}
        self.assertTrue(post("xmu/setup", **args)["tested"])
        self.assertEqual(send.call_args.args[1]["model"], args["translate_model_id"])
        self.assertTrue(storage.get_provider("xmu")["enabled"])
        self.assertEqual(storage.get_settings()["translate_model_id"], args["translate_model_id"])
        self.assertFalse(storage.needs_model_setup())
        self.assertNotIn("test-only", str(storage.get_settings()))

    def test_separate_settings_and_upgrade(self):
        self.new_profile()
        post("settings", ocr_provider_id="minicpm", ocr_model_id=minicpm.MODEL)
        self.assertTrue(storage.needs_model_setup())
        post("settings", translate_provider_id="openai", translate_model_id="gpt-4o")
        storage.init_db()
        self.assertFalse(storage.needs_model_setup())
        self.new_profile()
        storage.update_settings({"translate_provider_id":"deepseek","translate_model_id":"deepseek-chat"})
        with closing(storage.get_conn()) as conn, conn:
            conn.execute("DELETE FROM app_settings WHERE key='xmu_choices_version'")
        storage.init_db()
        self.assertFalse(storage.needs_model_setup())
        self.assertEqual(storage.get_settings()["translate_model_id"], "deepseek-chat")

    def test_key(self):
        self.assertEqual(self.campus["api_key"], xmu.MASK)
        self.assertEqual(self.campus["base_url"], xmu.BASE)
        post("providers", **self.campus)
        self.assertEqual(xmu.saved_key(), "fake-unit-test-token")
        with zipfile.ZipFile(io.BytesIO(storage.create_backup_zip_bytes())) as z:
            self.assertNotIn(b"fake-unit-test-token", z.read("data/doculab.db"))
        post("providers", id="xmu", api_key="")
        self.assertFalse(xmu.saved_key())

    @patch("core.xmu.http.client.HTTPSConnection")
    def test_campus(self, conn):
        c = conn.return_value
        resp = c.getresponse.return_value
        resp.status = 200
        resp.read.return_value = b'{"data":[{"id":"deepseek-v4.1-flash"}]}'
        models = post("providers/fetch-models", provider_id="xmu")["models"]
        self.assertFalse(models[0]["vision"])
        self.assertEqual(conn.call_args.args[0], "token.xmu.edu.cn")
        self.assertEqual(c.request.call_args.args[:2], ("GET", "/v1/models"))
        self.assertEqual(c.request.call_args.kwargs["headers"]["Authorization"], "Bearer fake-unit-test-token")
        resp.read.return_value = b'{"choices":[{"message":{"content":"OK"}}]}'
        self.assertTrue(post("providers/test", provider_id="xmu")["ok"])
        self.assertEqual(c.request.call_args.args[:2], ("POST", "/v1/chat/completions"))
        self.assertEqual(json.loads(c.request.call_args.args[2])["model"], "glm-5.3-flash-local")
        self.assertEqual(c.request.call_args.args[3]["Authorization"], "Bearer fake-unit-test-token")
        for status in (302, 401, 403, 429, 500):
            resp.status = status
            self.assertFalse(post("providers/test", provider_id="xmu")["ok"])
        c.request.side_effect = OSError("offline")
        self.assertIn("校园网", post("providers/test",provider_id="xmu")["message"])

    @patch("core.minicpm.request", return_value=dict(text="Archive 1962", device="GPU (CUDA)", reason=""))
    @patch("core.xmu.request")
    def test_pipeline(self, send, local):
        arg = dict(document_id="doc_demo", image_b64="local-image", pdf_page=3,
                   append=True, source_ref="sample - 3")
        r = post("ai/ocr", **arg, include_translation=False)
        self.assertIn("CUDA", r["used_model"])
        self.assertEqual(r["document"]["segments"][-1]["pdf_page"], 3)
        self.assertEqual(post("ai/crop-ocr", **arg)["original"], "Archive 1962")
        send.assert_not_called()
        send.return_value = {"choices":[{"message":{"content":json.dumps({
            "segments":[{"id":"page_1","translation":"档案 1962"}]})}}]}
        r = post("ai/ocr", **arg, include_translation=True)
        self.assertEqual(r["document"]["segments"][-1]["translation"], "档案 1962")
        self.assertNotIn("local-image", str(send.call_args))
        send.side_effect = RuntimeError("offline")
        r = post("ai/ocr", **arg, include_translation=True)
        self.assertIn("已保存", r["warning"])
        self.assertEqual(r["document"]["segments"][-1]["original"], "Archive 1962")

    @patch("core.xmu.request")
    def test_writer_uses_campus_model(self, send):
        self.assertTrue(self.campus["has_api_key"])
        post("providers", **self.campus)
        self.assertEqual(xmu.saved_key(), "fake-unit-test-token")
        ms = post("manuscripts", project_id="proj_default", title="厦大写作测试")["manuscript"]
        path = f"manuscripts/{ms['id']}/ai-assist"
        send.return_value = {"choices": [{"message": {"content": "校订稿[1]"}}]}
        with patch.object(server, "_SERVICE_ACTIVE", False):
            self.assertIn("停止", post(path, text="测试段落")["error"])
            send.assert_not_called()
        result = post(path, text="测试段落[1]", mode="polish")
        self.assertEqual(result["result"], "校订稿[1]")
        self.assertEqual(send.call_args.args[1]["model"], "glm-5.3-flash-local")
        self.assertNotIn("fake-unit-test-token", str(result))
        post("providers", id="xmu", api_key="")
        self.assertIn("南强智枢", post(path, text="测试段落")["error"])
        send.assert_called_once()

    @patch("core.xmu.request")
    def test_strict_offline(self, send):
        storage.update_settings({"strict_offline_mode": "1"})
        self.addCleanup(storage.update_settings, {"strict_offline_mode": "0"})
        self.assertIn("离线", post("providers/fetch-models", provider_id="xmu")["error"])
        self.assertIn("离线", post("providers/test", provider_id="xmu")["message"])
        with patch("core.minicpm.request", return_value=dict(text="Archive 1962", device="CPU", reason="")):
            res = post("ai/ocr", document_id="doc_demo", image_b64="test",
                       append=True, include_translation=True)
        self.assertIn("已保存", res["warning"])
        self.assertEqual(res["document"]["segments"][-1]["original"], "Archive 1962")
        send.assert_not_called()

    def test_no_fallback(self):
        post("providers", id="minicpm", enabled=False)
        with self.assertRaisesRegex(RuntimeError, "MiniCPM"):
            server._resolve_provider_model("ocr", {})
        post("providers", id="xmu", enabled=False)
        with self.assertRaisesRegex(RuntimeError, "南强智枢"):
            server._resolve_provider_model("translate", {})
        storage.init_db()
        self.assertEqual(storage.get_settings()["ocr_provider_id"], "minicpm")
        self.assertFalse(storage.get_provider("minicpm")["enabled"])

    @unittest.skipUnless(os.getenv("REAL_OCR"), "enable with REAL_OCR=1")
    def test_real(self):
        r = post("providers/test", provider_id="minicpm")
        print(r)
        self.assertTrue(r["ok"])


if __name__ == "__main__":
    unittest.main()
