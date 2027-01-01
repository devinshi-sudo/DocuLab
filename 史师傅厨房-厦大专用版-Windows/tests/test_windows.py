import tempfile
from pathlib import Path
import struct
import unittest
from unittest.mock import patch
import zipfile
from core import minicpm
from core import windows_runtime as wr


class WindowsRuntime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.object(wr, "CACHE", root / "cache"))
        self.enterContext(patch.object(wr, "WHEELS", root / "wheels"))

    def test_interpreter(self):
        exe, model = minicpm.locate()
        self.assertEqual(exe, wr.PYTHON)
        self.assertTrue((model / "model.safetensors").stat().st_size > 2_000_000_000)
        for name in ("python.exe", "python314.dll", "_sqlite3.pyd", "_ssl.pyd", "_ctypes.pyd"):
            data = (exe.parent / name).read_bytes()
            offset, = struct.unpack_from("<I", data, 0x3C)
            self.assertEqual(data[offset:offset+6], b"PE\0\0\x64\x86")
        with zipfile.ZipFile(exe.parent / "python314.zip") as archive:
            self.assertIsNone(archive.testzip())
            self.assertIn("http/server.pyc", archive.namelist())
        paths = (exe.parent / "python314._pth").read_text().splitlines()
        self.assertIn("..", paths)
        self.assertIn("pip_lib", paths)
        self.assertTrue((exe.parent / "pip_lib/pip/__main__.py").exists())

    @staticmethod
    def fake_install(directory, target, flavor):
        for module in ("torch", "transformers", "PIL"):
            folder = target / module
            folder.mkdir(parents=True)
            (folder / "__init__.py").touch()

    @patch.object(wr, "download")
    def test_offline_and_cuda(self, fetch):
        with self.assertRaisesRegex(RuntimeError, "严格离线"):
            wr.prepare("auto", offline=True)
        fetch.assert_not_called()
        (wr.WHEELS / "cpu").mkdir(parents=True)
        with patch.object(wr, "install", side_effect=self.fake_install) as setup:
            cpu = wr.prepare("auto", offline=True)
            self.assertTrue(wr.ready(cpu))
            self.assertEqual(wr.prepare("cpu"), cpu)
            fetch.assert_not_called()
            self.assertEqual(setup.call_count, 1)
            gpu = wr.prepare("cuda")
            self.assertEqual(wr.prepare("auto", offline=True), gpu)
            self.assertEqual(wr.prepare("cpu"), cpu)
            self.assertNotEqual(gpu, cpu)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(setup.call_count, 2)

    @patch.object(wr, "download")
    def test_interrupted_install(self, fetch):
        with patch.object(wr, "install", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                wr.prepare("auto")
        self.assertFalse(wr.location("cpu").exists())
        with patch.object(wr, "install", side_effect=self.fake_install):
            self.assertTrue(wr.ready(wr.prepare("auto")))
        self.assertEqual(fetch.call_count, 2)
        with self.assertRaises(ValueError):
            wr.prepare("../invalid")

    @patch.object(wr.subprocess, "run")
    def test_isolated_pip(self, run):
        run.return_value.returncode = 0
        wr.install(wr.WHEELS / "cpu", wr.CACHE, "cpu")
        cmd = run.call_args_list[0].args[0]
        self.assertEqual(cmd[0], str(wr.PYTHON))
        for flag in ("--no-index", "--only-binary=:all:", "--target", "--isolated"):
            self.assertIn(flag, cmd)
        self.assertNotIn("--index-url", cmd)
        wr.download(wr.WHEELS / "cuda", "cuda")
        self.assertIn(wr.CUDA, run.call_args_list[-2].args[0])
        self.assertIn(wr.PYPI, run.call_args.args[0])
