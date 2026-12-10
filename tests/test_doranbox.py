"""doranbox.py 테스트 — 127.0.0.1 임의 포트의 가짜 HTTP 서버만 쓴다(실서버 접속 없음)."""
import hashlib
import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
SCRIPT = os.path.join(SKILL, "scripts", "doranbox.py")
sys.path.insert(0, os.path.join(SKILL, "scripts"))
import doranbox  # noqa: E402  (load_base_url 단위 테스트용)

# 테스트 전용 실행기: 스크립트 본체는 pocketlens.app만 허용하므로, 가짜 서버 origin을 파이썬에서 직접 허용 목록에
# 더해 main()을 부른다(환경 변수·플래그 우회 경로는 스크립트에 없다). 허용 목록 자체는 real=True 경로로 시험한다.
HARNESS = (
    "import sys; sys.path.insert(0, %r); import doranbox; "
    "doranbox.ALLOWED_ORIGINS = doranbox.ALLOWED_ORIGINS | {sys.argv.pop(1)}; sys.exit(doranbox.main())"
) % os.path.join(SKILL, "scripts")
FAKE_KEY = "pk_test_FAKE_not_a_real_key"
FAKE_EMAIL = "someone@example.invalid"


class FakeServer:
    def __init__(self):
        self.requests = []
        self.reply = (200, {}, {"success": True, "data": {}})
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                outer.requests.append({
                    "method": self.command,
                    "path": self.path,
                    "auth": self.headers.get("Authorization"),
                    "body": json.loads(body) if body else None,
                })
                status, headers, payload = outer.reply
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = _handle

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("DORANBOX_", "POCKET_LENS_")) and "proxy" not in k.lower()}
    env["NO_PROXY"] = "*"
    env.update(extra)
    return env


TX = {"merchant": "김밥천국", "amount": 7000, "date": "2026-12-10T12:30:00+09:00", "cardName": "신한카드"}
PAY = {"debtId": "debt_abc", "amount": 300000, "paidAt": "2026-11-17T09:00:00+09:00", "memo": "11월 상환"}


class DoranboxTest(unittest.TestCase):
    def setUp(self):
        self.srv = FakeServer()

    def tearDown(self):
        self.srv.close()

    def run_cli(self, *args, env=None, real=False):
        """real=True: 실제 스크립트 그대로(허용 목록 적용). 기본: 가짜 서버 origin만 추가 허용하는 실행기."""
        env = env if env is not None else clean_env(DORANBOX_API_URL=self.srv.url, DORANBOX_API_KEY=FAKE_KEY)
        cmd = [sys.executable, SCRIPT] if real else [sys.executable, "-c", HARNESS, self.srv.url]
        p = subprocess.run(cmd + list(args), env=env, capture_output=True, text=True, timeout=30)
        for stream in (p.stdout, p.stderr):  # 8. 어떤 경우에도 키 문자열이 출력되지 않는다
            self.assertNotIn(FAKE_KEY, stream)
            self.assertNotIn("FAKE_not_a_real", stream)
        return p

    # 1. 7개 동작의 메서드·경로·Authorization
    def test_endpoints(self):
        cases = [
            (["verify"], "GET", "/api/external/me"),
            (["categories"], "GET", "/api/external/categories"),
            (["summary"], "GET", "/api/external/spending/summary"),
            (["summary", "--month", "2026-02"], "GET", "/api/external/spending/summary?month=2026-02"),
            (["bills"], "GET", "/api/external/spending/bills"),
            (["bills", "--month", "2026-12"], "GET", "/api/external/spending/bills?month=2026-12"),
            (["debts"], "GET", "/api/external/debts"),
            (["create-transaction", json.dumps(TX), "--yes"], "POST", "/api/external/transactions"),
            (["record-debt-payment", json.dumps(PAY), "--yes"], "POST", "/api/external/debts/payments"),
        ]
        for args, method, path in cases:
            self.srv.requests.clear()
            p = self.run_cli(*args)
            self.assertEqual(p.returncode, 0, (args, p.stderr))
            self.assertEqual(len(self.srv.requests), 1, args)
            r = self.srv.requests[0]
            self.assertEqual((r["method"], r["path"]), (method, path))
            self.assertEqual(r["auth"], "Bearer " + FAKE_KEY)

    # 2. --month 형식 오류
    def test_bad_month(self):
        for cmd in ("summary", "bills"):
            for m in ("2026-13", "2026-1", "abcd", "2026-00"):
                p = self.run_cli(cmd, "--month", m)
                self.assertEqual(p.returncode, 2, (cmd, m))
        self.assertEqual(self.srv.requests, [])

    # 3. 쓰기: --yes 없으면 미리보기만, 있으면 전송 + 본문 확인
    def test_write_preview_then_send(self):
        p = self.run_cli("create-transaction", json.dumps(TX))
        self.assertEqual(p.returncode, 0)
        preview = json.loads(p.stdout)
        self.assertTrue(preview["preview"])
        self.assertEqual(preview["path"], "/api/external/transactions")
        p = self.run_cli("record-debt-payment", json.dumps(PAY))
        self.assertEqual(p.returncode, 0)
        self.assertTrue(json.loads(p.stdout)["preview"])
        self.assertEqual(self.srv.requests, [])

        self.run_cli("create-transaction", json.dumps(TX), "--yes")
        body = self.srv.requests[-1]["body"]
        tx = body["transactions"][0]
        self.assertEqual(tx["source"], "muse")
        self.assertEqual({k: tx[k] for k in TX}, TX)
        base = hashlib.sha256("2026-12-10T12:30:00+09:00|7000|김밥천국|신한카드".encode()).hexdigest()[:32]
        self.assertEqual(tx["externalId"], base + "-1")
        self.assertEqual(preview["body"]["transactions"][0], tx)

        self.run_cli("record-debt-payment", json.dumps(PAY), "--yes")
        body = self.srv.requests[-1]["body"]
        self.assertEqual({k: body[k] for k in PAY}, PAY)
        self.assertEqual(body["externalId"],
                         hashlib.sha256(b"debt_abc|300000|2026-11-17").hexdigest()[:32] + "-1")

    def test_transaction_validation(self):
        bad = [
            dict(TX, merchant=""), dict(TX, merchant="x" * 201), dict(TX, amount=1.5), dict(TX, amount="7000"),
            dict(TX, date="2026-12-10"), dict(TX, cardName="x" * 101), [TX] * 51, [],
        ]
        for b in bad:
            self.assertEqual(self.run_cli("create-transaction", json.dumps(b), "--yes").returncode, 2, b)
        for b in (dict(PAY, amount=0), dict(PAY, debtId=""), dict(PAY, paidAt="yesterday")):
            self.assertEqual(self.run_cli("record-debt-payment", json.dumps(b), "--yes").returncode, 2, b)
        self.assertEqual(self.run_cli("create-transaction", "{not json", "--yes").returncode, 2)
        self.assertEqual(self.srv.requests, [])

    # 4. externalId 결정성
    def test_external_id_deterministic(self):
        def ids(payload, cmd="create-transaction"):
            out = json.loads(self.run_cli(cmd, json.dumps(payload)).stdout)["body"]
            return [t["externalId"] for t in out["transactions"]] if cmd == "create-transaction" else out["externalId"]

        self.assertEqual(ids(TX), ids(TX))
        self.assertNotEqual(ids(TX), ids(dict(TX, amount=7001)))
        dup = ids({"transactions": [TX, TX]})
        self.assertEqual([i[-2:] for i in dup], ["-1", "-2"])
        self.assertEqual(dup[0].rsplit("-", 1)[0], dup[1].rsplit("-", 1)[0])
        self.assertEqual(ids(dict(TX, externalId="mine")), ["mine"])
        self.assertEqual(ids(PAY, "record-debt-payment"), ids(PAY, "record-debt-payment"))
        self.assertNotEqual(ids(PAY, "record-debt-payment"), ids(dict(PAY, amount=1), "record-debt-payment"))
        no_date = {"debtId": "debt_abc", "amount": 5}
        self.assertEqual(ids(no_date, "record-debt-payment"), ids(no_date, "record-debt-payment"))

    # 5. 401: 재시도 없음
    def test_401_no_retry(self):
        self.srv.reply = (401, {}, {"success": False, "error": "Invalid or missing API key"})
        p = self.run_cli("verify")
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(len(self.srv.requests), 1)
        err = json.loads(p.stderr)
        self.assertEqual(err["status"], 401)
        self.assertIn("15", err["hint"])

    def test_403_permission_hint(self):
        self.srv.reply = (403, {}, {"success": False, "error": "Insufficient permissions. Requires write or full access."})
        p = self.run_cli("create-transaction", json.dumps(TX), "--yes")
        self.assertEqual(p.returncode, 1)
        self.assertIn("write", json.loads(p.stderr)["hint"])
        self.assertEqual(len(self.srv.requests), 1)

    # 6. 429: Retry-After 출력, 요청 1건
    def test_429_retry_after(self):
        self.srv.reply = (429, {"Retry-After": "1234"}, {"success": False, "error": "Rate limit exceeded."})
        p = self.run_cli("debts")
        self.assertEqual(p.returncode, 1)
        self.assertIn("Retry-After: 1234", p.stderr)
        self.assertEqual(len(self.srv.requests), 1)

    def test_non_json_and_redirect(self):
        self.srv.reply = (500, {}, b"<html>oops</html>")
        p = self.run_cli("debts")
        self.assertEqual((p.returncode, json.loads(p.stderr)["status"]), (1, 500))
        self.srv.reply = (302, {"Location": "http://127.0.0.1:1/elsewhere"}, b"")
        p = self.run_cli("debts")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(len(self.srv.requests), 2)  # 리다이렉트를 따라가지 않았다

    # 7. 이메일이 어디에도 출력되지 않는다
    def test_email_stripped(self):
        self.srv.reply = (200, {}, {"success": True, "data": {"id": "u1", "name": "홍길동", "email": FAKE_EMAIL}})
        p = self.run_cli("verify")
        self.assertEqual(json.loads(p.stdout), {"success": True, "data": {"name": "홍길동"}})
        self.srv.reply = (200, {}, {"success": True, "data": {"debts": [{"owner": {"Email": FAKE_EMAIL}}]}})
        p = self.run_cli("debts")
        self.srv.reply = (400, {}, {"success": False, "error": "x", "details": {"email": FAKE_EMAIL}})
        p2 = self.run_cli("categories")
        for s in (p.stdout, p.stderr, p2.stdout, p2.stderr):
            self.assertNotIn(FAKE_EMAIL, s)

    # 9. 허용 목록(https://pocketlens.app) 밖의 주소는 요청 전에 거부 — 실제 스크립트로 시험
    def test_insecure_url_rejected(self):
        for url in ("http://example.invalid", "http://10.0.0.1:8080", "ftp://127.0.0.1", "file:///etc/passwd"):
            p = self.run_cli("verify", real=True, env=clean_env(DORANBOX_API_URL=url, DORANBOX_API_KEY=FAKE_KEY))
            self.assertEqual(p.returncode, 2, url)  # 네트워크 오류(1)가 아니라 사전 거부(2)
            self.assertNotIn("Network error", p.stderr)
        p = self.run_cli("create-transaction", json.dumps(TX), "--yes", real=True,
                         env=clean_env(DORANBOX_API_URL="http://example.invalid", DORANBOX_API_KEY=FAKE_KEY))
        self.assertEqual(p.returncode, 2)

    # 9-b. 로컬 서버도 허용 목록에 없으면 거부: 가짜 서버가 받은 요청이 0건이어야 한다(키가 새지 않는다)
    def test_allowlist_blocks_localhost_and_other_https_hosts(self):
        for url in (self.srv.url, "https://evil.example", "https://pocketlens.app.evil.example",
                    "https://sub.pocketlens.app", "https://pocketlens.app:8443"):
            p = self.run_cli("verify", real=True, env=clean_env(DORANBOX_API_URL=url, DORANBOX_API_KEY=FAKE_KEY))
            self.assertEqual(p.returncode, 2, url)
            self.assertIn("allowlist", p.stderr, url)
        self.assertEqual(self.srv.requests, [])

    # 9-c. 허용 목록 문자열 판정(네트워크 없음): pocketlens.app https만 통과
    def test_load_base_url_allowlist(self):
        self.assertEqual(doranbox.ALLOWED_ORIGINS, frozenset({"https://pocketlens.app"}))
        saved = os.environ.get("DORANBOX_API_URL")
        try:
            ok = ["https://pocketlens.app", "https://pocketlens.app/", "HTTPS://PocketLens.App", "https://pocketlens.app:443"]
            for url in ok:
                os.environ["DORANBOX_API_URL"] = url
                self.assertEqual(doranbox.load_base_url(), "https://pocketlens.app", url)
            bad = ["http://pocketlens.app", "https://pocketlens.app.", "https://pocketlens.app@evil.example",
                   "https://evil.example@pocketlens.app", "https://pocketlens.app/evil", "https://pocketlens.app?x=1",
                   "https://pocketlens.app#x", "https://pocketlens.app:8443", "https://pocketlens.app:99999",
                   "https://www.pocketlens.app", "https://pocketlens.app.evil.example", "https://evil.example",
                   "http://127.0.0.1:8080", "http://localhost", "https://[::1]", "ftp://pocketlens.app", "pocketlens.app", ""]
            for url in bad:
                os.environ["DORANBOX_API_URL"] = url
                if url == "":  # 빈 값은 기본값(pocketlens.app)으로 취급
                    self.assertEqual(doranbox.load_base_url(), "https://pocketlens.app")
                    continue
                with self.assertRaises(doranbox.UsageError, msg=url):
                    doranbox.load_base_url()
            del os.environ["DORANBOX_API_URL"]
            self.assertEqual(doranbox.load_base_url(), "https://pocketlens.app")  # 기본값
        finally:
            if saved is None:
                os.environ.pop("DORANBOX_API_URL", None)
            else:
                os.environ["DORANBOX_API_URL"] = saved

    # 10. 키 env 우선순위
    def test_key_precedence(self):
        url = self.srv.url
        self.run_cli("verify", env=clean_env(DORANBOX_API_URL=url, DORANBOX_API_KEY=FAKE_KEY, POCKET_LENS_API_KEY="pk_test_FAKE_other"))
        self.assertEqual(self.srv.requests[-1]["auth"], "Bearer " + FAKE_KEY)
        p = self.run_cli("verify", env=clean_env(DORANBOX_API_URL=url, POCKET_LENS_API_KEY=FAKE_KEY))
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.srv.requests[-1]["auth"], "Bearer " + FAKE_KEY)
        n = len(self.srv.requests)
        p = self.run_cli("verify", env=clean_env(DORANBOX_API_URL=url))
        self.assertEqual(p.returncode, 2)
        self.assertEqual(len(self.srv.requests), n)


class ManifestTest(unittest.TestCase):
    def test_manifest_matches_files(self):
        p = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "gen_manifest.py"), "--check"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout)


if __name__ == "__main__":
    unittest.main()
