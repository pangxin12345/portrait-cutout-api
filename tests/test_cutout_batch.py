import base64
import json
import subprocess
import sys
import tempfile
import threading
import time
import os
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "scripts" / "cutout_batch.py"
# Minimal valid 1x1 transparent PNG
SAMPLE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class MockHandler(BaseHTTPRequestHandler):
    seen_auth = []
    seen_paths = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        MockHandler.seen_auth.append(self.headers.get("Authorization"))
        MockHandler.seen_paths.append(self.path)
        if self.headers.get("Authorization") == "Bearer expired-key":
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'{"error":{"code":"invalid_api_key","message":"token has expired"}}')
            return
        if self.headers.get("Authorization") == "Bearer broke-key":
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'{"error":{"code":"insufficient_user_quota","message":"user quota is not enough"}}')
            return
        if self.headers.get("Authorization") == "Bearer flaky-key":
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b'{"error":"busy"}')
            return
        if self.headers.get("Authorization") == "Bearer truncated-key":
            self.send_response(400)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"truncated reply")
            return
        if self.headers.get("Authorization") == "Bearer slow-key":
            time.sleep(3)
        elif self.headers.get("Authorization") != "Bearer test-key":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":"unauthorized"}')
            return
        body = json.dumps({
            "created": 1700000000,
            "data": [{"b64_json": base64.b64encode(SAMPLE_PNG).decode("ascii")}],
            "meta": {"model": "portrait-cutout-hq", "elapsed_ms": 12},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


class BatchClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        MockHandler.seen_auth.clear()
        MockHandler.seen_paths.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "in" / "sub").mkdir(parents=True)
        (self.root / "in" / "a.jpg").write_bytes(b"fake-jpg-a")
        (self.root / "in" / "sub" / "b.png").write_bytes(b"fake-png-b")
        (self.root / "in" / "note.txt").write_text("ignore me", encoding="utf-8")

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI), *map(str, args)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_batch_recursive_and_skip_existing(self):
        out_dir = self.root / "out"
        report = self.root / "report.json"
        res = self.run_cli(
            self.root / "in", "-r",
            "--out-dir", out_dir,
            "--base-url", f"http://127.0.0.1:{self.port}/v1",
            "--api-key", "test-key",
            "--concurrency", "2",
            "--json-report", report,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual((out_dir / "a_cutout.png").read_bytes(), SAMPLE_PNG)
        self.assertEqual((out_dir / "sub" / "b_cutout.png").read_bytes(), SAMPLE_PNG)
        self.assertEqual(len(MockHandler.seen_paths), 2)
        self.assertTrue(all(p == "/v1/images/edits" for p in MockHandler.seen_paths))
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(data["summary"], {"total": 2, "ok": 2, "skipped": 0, "failed": 0})

        # Second run with --skip-existing should not hit the API again
        MockHandler.seen_paths.clear()
        res2 = self.run_cli(
            self.root / "in", "-r",
            "--out-dir", out_dir,
            "--base-url", f"http://127.0.0.1:{self.port}/v1",
            "--api-key", "test-key",
            "--skip-existing",
        )
        self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
        self.assertEqual(len(MockHandler.seen_paths), 0)

    def test_rejects_bad_key(self):
        res = self.run_cli(
            self.root / "in" / "a.jpg",
            "--base-url", f"http://127.0.0.1:{self.port}",
            "--api-key", "wrong-key",
            "--retries", "0",
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse((self.root / "in" / "a_cutout.png").exists())

    def test_save_and_load_config_file(self):
        cfg = self.root / "user-config.json"
        r1 = self.run_cli(
            "--save-config",
            "--config", cfg,
            "--base-url", f"http://127.0.0.1:{self.port}/v1",
            "--api-key", "test-key",
            "--model", "portrait-cutout-fast",
        )
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assertTrue(cfg.is_file())

        r2 = self.run_cli(self.root / "in" / "a.jpg", "--config", cfg)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertEqual((self.root / "in" / "a_cutout.png").read_bytes(), SAMPLE_PNG)

    def test_codex_config_toml_bearer_fallback(self):
        codex_dir = self.root / "codex_home"
        codex_dir.mkdir()
        (codex_dir / "config.toml").write_text(
            'model_provider = "custom"\n'
            '[model_providers.custom]\n'
            f'base_url = "http://127.0.0.1:{self.port}/v1"\n'
            'experimental_bearer_token = "test-key"\n',
            encoding="utf-8",
        )
        env = dict(__import__("os").environ)
        env["CODEX_HOME"] = str(codex_dir)
        env.pop("PORTRAIT_CUTOUT_API_KEY", None)
        env.pop("PORTRAIT_CUTOUT_API_BASE", None)
        env.pop("OPENAI_API_KEY", None)
        env.pop("OPENAI_BASE_URL", None)
        res = subprocess.run(
            [sys.executable, str(CLI), str(self.root / "in" / "a.jpg"), "--config", str(self.root / "nonexistent.json")],
            capture_output=True, text=True, timeout=15, env=env,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual((self.root / "in" / "a_cutout.png").read_bytes(), SAMPLE_PNG)

    def test_quota_error_guides_topup_url(self):
        res = self.run_cli(
            self.root / "in" / "a.jpg",
            "--base-url", f"http://127.0.0.1:{self.port}/v1",
            "--api-key", "broke-key",
            "--retries", "2",
        )
        self.assertEqual(res.returncode, 4, res.stdout + res.stderr)
        self.assertIn("https://modelflux.cn", res.stderr)
        self.assertIn("QUOTA_REQUIRED", res.stderr)
        # Should stop immediately without retrying quota errors
        self.assertEqual(len(MockHandler.seen_paths), 1)

    def test_missing_or_expired_key_returns_auth_required(self):
        # 1. Missing key (non-TTY) -> exit code 3 + AUTH_REQUIRED
        empty_codex = self.root / "empty_codex"
        empty_codex.mkdir()
        env = dict(__import__("os").environ)
        env["CODEX_HOME"] = str(empty_codex)
        for k in ("PORTRAIT_CUTOUT_API_KEY", "PORTRAIT_CUTOUT_API_BASE", "OPENAI_API_KEY", "OPENAI_BASE_URL"):
            env.pop(k, None)
        res_missing = subprocess.run(
            [sys.executable, str(CLI), "--no-prompt", str(self.root / "in" / "a.jpg"), "--config", str(self.root / "none.json")],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, env=env,
        )
        self.assertEqual(res_missing.returncode, 3, res_missing.stdout + res_missing.stderr)
        self.assertIn("AUTH_REQUIRED", res_missing.stderr)

        # 2. Expired key (HTTP 403 token expired) -> exit code 3 + AUTH_REQUIRED
        res_exp = self.run_cli(
            self.root / "in" / "a.jpg",
            "--base-url", f"http://127.0.0.1:{self.port}/v1",
            "--api-key", "expired-key",
            "--retries", "2",
        )
        self.assertEqual(res_exp.returncode, 3, res_exp.stdout + res_exp.stderr)
        self.assertIn("AUTH_REQUIRED", res_exp.stderr)
        self.assertEqual(len(MockHandler.seen_paths), 1)

    def clean_env(self, **extra):
        env = dict(os.environ)
        empty_codex = self.root / "empty_codex"
        empty_codex.mkdir(exist_ok=True)
        env["CODEX_HOME"] = str(empty_codex)
        for k in ("PORTRAIT_CUTOUT_API_KEY", "PORTRAIT_CUTOUT_API_BASE", "OPENAI_API_KEY", "OPENAI_BASE_URL"):
            env.pop(k, None)
        env.update(extra)
        return env

    def test_rerun_in_place_does_not_reprocess_outputs(self):
        args = [self.root / "in", "-r", "--base-url", f"http://127.0.0.1:{self.port}/v1", "--api-key", "test-key"]
        res = self.run_cli(*args)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue((self.root / "in" / "a_cutout.png").exists())
        MockHandler.seen_paths.clear()
        res2 = self.run_cli(*args, "--skip-existing")
        self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
        self.assertEqual(len(MockHandler.seen_paths), 0)
        self.assertFalse((self.root / "in" / "a_cutout_cutout.png").exists())
        self.assertFalse((self.root / "in" / "sub" / "b_cutout_cutout.png").exists())

    def test_out_dir_inside_input_is_not_reprocessed(self):
        out_dir = self.root / "in" / "cutouts"
        args = [self.root / "in", "-r", "--out-dir", out_dir, "--base-url", f"http://127.0.0.1:{self.port}/v1", "--api-key", "test-key", "--suffix", ""]
        self.assertEqual(self.run_cli(*args).returncode, 0)
        MockHandler.seen_paths.clear()
        res2 = self.run_cli(*args, "--skip-existing")
        self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
        self.assertEqual(len(MockHandler.seen_paths), 0)

    def test_official_openai_key_is_never_sent_to_gateway(self):
        codex = self.root / "codex_official"
        codex.mkdir()
        (codex / "auth.json").write_text('{"OPENAI_API_KEY": "sk-official-auth"}', encoding="utf-8")
        env = self.clean_env(OPENAI_API_KEY="sk-official-env", CODEX_HOME=str(codex))
        res = subprocess.run(
            [sys.executable, str(CLI), "--no-prompt", str(self.root / "in" / "a.jpg"), "--config", str(self.root / "none.json")],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, env=env,
        )
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
        # 必须是“本地没找到可用 Key”，而不是“发出去后被网关拒绝”
        self.assertIn("未检测到可用的 API Key", res.stderr)

    def test_fallback_key_not_mixed_with_other_base(self):
        env = self.clean_env(OPENAI_BASE_URL="https://api.openai.com/v1", OPENAI_API_KEY="test-key")
        res = subprocess.run(
            [sys.executable, str(CLI), "--no-prompt", str(self.root / "in" / "a.jpg"), "--config", str(self.root / "none.json"),
             "--base-url", f"http://127.0.0.1:{self.port}/v1"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, env=env,
        )
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
        self.assertEqual(len(MockHandler.seen_paths), 0)

    def test_server_error_is_not_retried(self):
        res = self.run_cli(self.root / "in" / "a.jpg", "--base-url", f"http://127.0.0.1:{self.port}/v1",
                           "--api-key", "flaky-key", "--retries", "2")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertEqual(len(MockHandler.seen_paths), 1)

    def test_invalid_key_is_rejected_before_upload(self):
        config = self.root / "invalid.json"
        endpoint = f"http://127.0.0.1:{self.port}/v1"
        source = self.root / "in" / "a.jpg"
        for key in ("test-key\x01", "test-\x7fkey", "test-key\n", "test-key\t", "test key", "test-\u200bkey"):
            with self.subTest(key=key):
                MockHandler.seen_paths.clear()
                config.write_text(json.dumps({"base_url": endpoint, "api_key": key}), encoding="utf-8")
                res = self.run_cli(source, "--config", config, "--no-prompt", "--retries", "2")
                self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
                self.assertIn("AUTH_REQUIRED", res.stderr)
                self.assertIn("格式", res.stderr)
                self.assertEqual(MockHandler.seen_paths, [])
                self.assertFalse(source.with_name("a_cutout.png").exists())

    def test_truncated_http_error_keeps_status_without_retry(self):
        source = self.root / "in" / "a.jpg"
        res = self.run_cli(source, "--base-url", f"http://127.0.0.1:{self.port}/v1",
                           "--api-key", "truncated-key", "--retries", "2", "--no-prompt")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("HTTP 400", res.stderr)
        self.assertIn("15 bytes", res.stderr)
        self.assertEqual(len(MockHandler.seen_paths), 1)
        self.assertFalse(source.with_name("a_cutout.png").exists())

    def test_timeout_is_not_retried(self):
        res = self.run_cli(self.root / "in" / "a.jpg", "--base-url", f"http://127.0.0.1:{self.port}/v1",
                           "--api-key", "slow-key", "--retries", "2", "--timeout", "1")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("超时", res.stderr)
        self.assertEqual(len(MockHandler.seen_paths), 1)

    def test_default_is_no_retry(self):
        res = self.run_cli("--help")
        self.assertIn("default: 0", res.stdout)

    def test_save_config_strips_outer_whitespace_and_rejects_ctrl_v(self):
        cfg = self.root / "clean.json"
        r_ok = self.run_cli(
            "--save-config",
            "--config", cfg,
            "--base-url", f"http://127.0.0.1:{self.port}/v1",
            "--api-key", "  test-key \r\n",
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
        raw = cfg.read_text(encoding="utf-8")
        self.assertNotIn("\\u", raw)
        self.assertEqual(json.loads(raw)["api_key"], "test-key")

        bad_cfg = self.root / "bad.json"
        r_bad = self.run_cli(
            "--save-config",
            "--config", bad_cfg,
            "--api-key", "test-key\x16",
        )
        self.assertEqual(r_bad.returncode, 3, r_bad.stdout + r_bad.stderr)
        self.assertIn("AUTH_REQUIRED", r_bad.stderr)
        self.assertIn("Ctrl+V", r_bad.stderr)
        self.assertNotIn("test-key", r_bad.stderr)
        self.assertFalse(bad_cfg.exists())

    def test_load_config_with_utf8_bom(self):
        cfg = self.root / "bom.json"
        cfg.write_bytes(
            b"\xef\xbb\xbf"
            + json.dumps({"base_url": f"http://127.0.0.1:{self.port}/v1", "api_key": "test-key"}).encode("utf-8")
        )
        res = self.run_cli(self.root / "in" / "a.jpg", "--config", cfg, "--no-prompt")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_codex_config_toml_requires_openai_auth_uses_auth_json(self):
        codex_dir = self.root / "codex_auth_pair"
        codex_dir.mkdir()
        (codex_dir / "auth.json").write_text('{"OPENAI_API_KEY": "test-key"}', encoding="utf-8")
        (codex_dir / "config.toml").write_text(
            'model_provider = "modelflux"\n'
            '[model_providers.modelflux]\n'
            f'base_url = "http://127.0.0.1:{self.port}/v1"\n'
            'requires_openai_auth = true\n',
            encoding="utf-8",
        )
        env = self.clean_env(CODEX_HOME=str(codex_dir))
        res = subprocess.run(
            [sys.executable, str(CLI), "--no-prompt", str(self.root / "in" / "a.jpg"), "--config", str(self.root / "none.json")],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, env=env,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
