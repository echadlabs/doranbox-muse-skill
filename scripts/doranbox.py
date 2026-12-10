#!/usr/bin/env python3
"""DoranBox(도란박스) CLI for the Muse skill. Python 3.8+, standard library only.

Usage:
  python3 doranbox.py verify
  python3 doranbox.py categories
  python3 doranbox.py summary [--month YYYY-MM]
  python3 doranbox.py bills [--month YYYY-MM]
  python3 doranbox.py debts
  python3 doranbox.py create-transaction '<json>' [--yes]
  python3 doranbox.py record-debt-payment '<json>' [--yes]

Env:
  DORANBOX_API_KEY (or POCKET_LENS_API_KEY)  required
  DORANBOX_API_URL                           optional, default https://pocketlens.app.
                                             Allowlist: only https://pocketlens.app is accepted; anything else
                                             is refused before any request (the API key is never sent elsewhere).

Exit codes: 0 success (or write preview), 1 server/network error, 2 usage/input error.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_URL = "https://pocketlens.app"
TIMEOUT_SEC = 20
SOURCE = "muse"
MAX_SAFE_INT = 2**53 - 1
# 허용 목록: API 키를 보낼 수 있는 origin(scheme://host[:port]). 이 목록 밖의 DORANBOX_API_URL은 요청 전에 거부한다.
# 프롬프트 주입 등으로 환경 변수가 바뀌어도 키가 다른 호스트로 나가지 않게 하는 장치다. 사용자가 명시적으로
# 요청하지 않는 한 바꾸지 않는다(SKILL.md). 테스트는 이 집합을 파이썬에서 직접 확장한다(환경 변수·플래그 우회 없음).
ALLOWED_ORIGINS = frozenset({"https://pocketlens.app"})
DEFAULT_PORTS = {"https": 443, "http": 80}
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
# 서버(valibot isoTimestamp)와 같은 형태: 초 필수, 타임존(Z 또는 ±hh[:mm]) 필수
ISO_TS_RE = re.compile(
    r"^\d{4}-(?:0[1-9]|1[0-2])-(?:[12]\d|0[1-9]|3[01])[T ](?:0\d|1\d|2[0-3])(?::[0-5]\d){2}"
    r"(?:[.,]\d+)?(?:Z|[+-](?:0\d|1\d|2[0-3])(?::?[0-5]\d)?)$"
)
KST = datetime.timezone(datetime.timedelta(hours=9))

_SECRET = ""  # 출력 직전 마스킹용(키가 어떤 경로로든 섞여 나오지 않게)


class UsageError(Exception):
    pass


# ---------------------------------------------------------------- output

def _scrub(text: str) -> str:
    return text.replace(_SECRET, "***") if _SECRET else text


def _dump(obj, pretty: bool) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2 if pretty else None)


def emit(obj) -> None:
    sys.stdout.write(_scrub(_dump(obj, True)) + "\n")


def fail(error: str, code: int, status=None, **extra) -> None:
    body = {"success": False, "error": error, "status": status}
    body.update(extra)
    sys.stderr.write(_scrub(_dump(strip_email(body), False)) + "\n")
    sys.exit(code)


def strip_email(value):
    """email 키를 재귀적으로 제거한다(대소문자 무시)."""
    if isinstance(value, dict):
        return {k: strip_email(v) for k, v in value.items() if str(k).lower() != "email"}
    if isinstance(value, list):
        return [strip_email(v) for v in value]
    return value


# ---------------------------------------------------------------- config

def load_key() -> str:
    key = os.environ.get("DORANBOX_API_KEY") or os.environ.get("POCKET_LENS_API_KEY") or ""
    key = key.strip()
    if not key:
        raise UsageError(
            "API key not set. Set DORANBOX_API_KEY (or POCKET_LENS_API_KEY) to a key from "
            "DoranBox Settings > API Keys. In Muse, enter it only in the secure credential prompt. / "
            "API 키가 없습니다. 도란박스 설정 > API 키에서 발급한 키를 DORANBOX_API_KEY로 설정하세요."
        )
    return key


def load_base_url() -> str:
    raw = (os.environ.get("DORANBOX_API_URL") or DEFAULT_URL).strip()
    try:
        parts = urllib.parse.urlsplit(raw)
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        raise UsageError("DORANBOX_API_URL is not a valid URL")
    if not host:
        raise UsageError("DORANBOX_API_URL is not a valid URL")
    # origin만 허용한다: 사용자정보(user:pass@)·경로·쿼리·프래그먼트가 붙은 주소는 거부
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment \
            or parts.path not in ("", "/"):
        raise UsageError("DORANBOX_API_URL must be a bare origin such as https://pocketlens.app (no credentials, path or query)")
    origin = "%s://%s" % (scheme, host if ":" not in host else "[%s]" % host)
    if port is not None and port != DEFAULT_PORTS.get(scheme):
        origin += ":%d" % port
    if origin not in ALLOWED_ORIGINS:
        raise UsageError(
            "DORANBOX_API_URL is not on the allowlist (only %s). The API key is never sent to other hosts. "
            "Do not change it unless the user explicitly asks. / "
            "허용 목록에 없는 주소입니다(허용: %s). 키는 다른 호스트로 보내지 않습니다."
            % (", ".join(sorted(ALLOWED_ORIGINS)), ", ".join(sorted(ALLOWED_ORIGINS)))
        )
    return origin


# ---------------------------------------------------------------- http

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # 리다이렉트를 따라가지 않는다 — Authorization 헤더가 다른 호스트로 새지 않게. 3xx는 HTTPError로 올라온다.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(method: str, base_url: str, path: str, key: str, body=None):
    """요청 1회. 재시도 없음. 성공 시 JSON dict 반환, 실패 시 fail()로 종료."""
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base_url + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + key)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=TIMEOUT_SEC) as res:
            status, raw = res.status, res.read()
    except urllib.error.HTTPError as e:
        handle_http_error(e)
        return None  # unreachable
    except urllib.error.URLError as e:
        fail("Network error: " + str(getattr(e, "reason", e)), 1)
    except OSError as e:  # 타임아웃 등
        fail("Network error: " + e.__class__.__name__, 1)
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:
        fail("Non-JSON response from server", 1, status)


def handle_http_error(e: urllib.error.HTTPError) -> None:
    status = e.code
    try:
        payload = json.loads(e.read().decode("utf-8"))
    except Exception:
        payload = None
    if not isinstance(payload, dict):
        fail("HTTP %d (non-JSON response)" % status, 1, status)
    server_error = str(payload.get("error") or "HTTP %d" % status)
    extra = {}
    if payload.get("details") is not None:
        extra["details"] = payload["details"]
    retry_after = e.headers.get("Retry-After") if e.headers else None
    if retry_after:
        extra["retryAfter"] = "Retry-After: %s초" % retry_after
    if 300 <= status < 400:
        fail("Redirect refused (not followed, to protect the API key)", 1, status)
    if status == 401:
        extra["hint"] = (
            "API 키가 유효하지 않습니다. 도란박스 설정 > API 키에서 키를 확인하세요. 재시도하지 마세요 — "
            "같은 IP에서 인증 실패가 5회 쌓이면 15분 차단됩니다. / Invalid API key. Do not retry: "
            "5 failures from one IP block it for 15 minutes."
        )
    elif status == 403:
        if "Too many failed" in server_error:
            extra["hint"] = "인증 실패 반복으로 이 IP가 잠시 차단되었습니다. 키를 확인하고 기다린 뒤 다시 시도하세요."
        else:
            extra["hint"] = (
                "API 키 권한이 부족합니다. read 키로는 쓰기를 할 수 없습니다 — write 또는 full 키가 필요합니다. / "
                "Insufficient permission: writes need a write or full key."
            )
    elif status == 429:
        extra["hint"] = "요청 한도 초과(키당 시간당 100회). Retry-After만큼 기다린 뒤 사용자가 다시 요청할 때만 호출하세요."
    fail(server_error, 1, status, **extra)


# ---------------------------------------------------------------- validation

def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _opt_str(obj: dict, field: str, max_len: int, where: str):
    if field not in obj or obj[field] is None:
        return None
    v = obj[field]
    if not isinstance(v, str) or len(v) > max_len:
        raise UsageError("%s: %r must be a string of at most %d chars" % (where, field, max_len))
    return v


def _external_id(obj: dict, where: str):
    v = _opt_str(obj, "externalId", 200, where)
    if v is None:
        return None
    v = v.strip()
    if not v:
        raise UsageError("%s: 'externalId' must not be empty" % where)
    return v


def _sha32(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def parse_json_arg(raw: str):
    try:
        return json.loads(raw)
    except ValueError:
        raise UsageError("Invalid JSON argument")


def build_transactions(raw: str) -> dict:
    parsed = parse_json_arg(raw)
    if isinstance(parsed, list):
        items = parsed
    elif isinstance(parsed, dict) and isinstance(parsed.get("transactions"), list):
        items = parsed["transactions"]
    elif isinstance(parsed, dict):
        items = [parsed]
    else:
        raise UsageError('JSON must be a transaction object, an array, or {"transactions": [...]}')
    if not 1 <= len(items) <= 50:
        raise UsageError("1 to 50 transactions per request")

    out = []
    seen = {}  # 같은 요청 안 동일 행 카운터(base hash → n)
    for i, tx in enumerate(items):
        where = "Transaction %d" % i
        if not isinstance(tx, dict):
            raise UsageError(where + ": must be an object")
        merchant = tx.get("merchant")
        if not isinstance(merchant, str) or not 1 <= len(merchant) <= 200:
            raise UsageError(where + ": 'merchant' must be a string of 1-200 chars")
        amount = tx.get("amount")
        if not _is_int(amount) or abs(amount) > MAX_SAFE_INT:
            raise UsageError(where + ": 'amount' must be an integer (KRW)")
        date = tx.get("date")
        if not isinstance(date, str) or not ISO_TS_RE.match(date):
            raise UsageError(where + ": 'date' must be an ISO 8601 timestamp with timezone, e.g. 2026-12-10T12:30:00+09:00")
        row = {"merchant": merchant, "amount": amount, "date": date}
        for field, max_len in (("cardName", 100), ("categoryHint", 100), ("description", 500)):
            v = _opt_str(tx, field, max_len, where)
            if v is not None:
                row[field] = v
        row["source"] = SOURCE
        ext = _external_id(tx, where)
        if ext is None:
            base = _sha32("%s|%d|%s|%s" % (date, amount, merchant, row.get("cardName", "")))
            seen[base] = seen.get(base, 0) + 1
            ext = "%s-%d" % (base, seen[base])
        row["externalId"] = ext
        out.append(row)
    return {"transactions": out}


def build_payment(raw: str, today=None) -> dict:
    p = parse_json_arg(raw)
    if not isinstance(p, dict):
        raise UsageError('JSON must be a payment object, e.g. {"debtId": "...", "amount": 300000}')
    where = "Payment"
    debt_id = p.get("debtId")
    if not isinstance(debt_id, str) or not 1 <= len(debt_id) <= 100:
        raise UsageError("Payment: 'debtId' must be a string of 1-100 chars (take it from `debts`)")
    amount = p.get("amount")
    if not _is_int(amount) or not 1 <= amount <= MAX_SAFE_INT:
        raise UsageError("Payment: 'amount' must be a positive integer (KRW)")
    body = {"debtId": debt_id, "amount": amount}
    paid_at = p.get("paidAt")
    if paid_at is not None:
        if not isinstance(paid_at, str) or not ISO_TS_RE.match(paid_at):
            raise UsageError("Payment: 'paidAt' must be an ISO 8601 timestamp with timezone")
        body["paidAt"] = paid_at
    memo = _opt_str(p, "memo", 200, where)
    if memo is not None:
        body["memo"] = memo
    ext = _external_id(p, where)
    if ext is None:
        # 날짜 단위 키: paidAt이 없으면 오늘(KST) — 같은 날 재시도는 같은 키가 된다
        day = paid_at[:10] if paid_at else (today or datetime.datetime.now(KST).strftime("%Y-%m-%d"))
        ext = _sha32("%s|%d|%s" % (debt_id, amount, day)) + "-1"
    body["externalId"] = ext
    return body


def month_query(month):
    if month is None:
        return ""
    if not MONTH_RE.match(month):
        raise UsageError("Invalid --month %r. Expected YYYY-MM (01-12), e.g. 2026-02" % month)
    return "?month=" + month


# ---------------------------------------------------------------- main

class _Parser(argparse.ArgumentParser):
    def error(self, message):
        fail("Usage error: " + message, 2)


def make_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="doranbox.py", description="DoranBox API helper for Muse")
    sub = p.add_subparsers(dest="cmd", metavar="command")
    sub.required = True
    sub.add_parser("verify", help="check the connection (name only)")
    sub.add_parser("categories", help="list categories")
    for name in ("summary", "bills"):
        sp = sub.add_parser(name, help="monthly spending summary" if name == "summary" else "card bills")
        sp.add_argument("--month", help="YYYY-MM (default: current month, KST)")
    sub.add_parser("debts", help="list active debts")
    for name in ("create-transaction", "record-debt-payment"):
        sp = sub.add_parser(name, help="WRITE: preview unless --yes")
        sp.add_argument("json", help="JSON string")
        sp.add_argument("--yes", action="store_true", help="actually send (after the user approved the preview)")
    return p


GET_PATHS = {
    "verify": "/api/external/me",
    "categories": "/api/external/categories",
    "summary": "/api/external/spending/summary",
    "bills": "/api/external/spending/bills",
    "debts": "/api/external/debts",
}
POST_PATHS = {
    "create-transaction": "/api/external/transactions",
    "record-debt-payment": "/api/external/debts/payments",
}


def main(argv=None) -> int:
    global _SECRET
    args = make_parser().parse_args(argv)
    try:
        if args.cmd in GET_PATHS:
            path = GET_PATHS[args.cmd] + month_query(getattr(args, "month", None))
            body = None
        else:
            path = POST_PATHS[args.cmd]
            body = build_transactions(args.json) if args.cmd == "create-transaction" else build_payment(args.json)
        base_url = load_base_url()
        key = load_key()
    except UsageError as e:
        fail(str(e), 2)
        return 2
    _SECRET = key

    if body is not None and not args.yes:
        emit({
            "success": True,
            "preview": True,
            "sent": False,
            "message": "미리보기입니다. 아직 저장되지 않았습니다. 사용자가 승인하면 같은 명령에 --yes를 붙여 실행하세요. / "
                       "Preview only, nothing was sent. Re-run with --yes after the user approves.",
            "method": "POST",
            "path": path,
            "body": body,
        })
        return 0

    result = request("POST" if body is not None else "GET", base_url, path, key, body)
    result = strip_email(result)
    if args.cmd == "verify" and isinstance(result, dict) and isinstance(result.get("data"), dict):
        result = {"success": result.get("success", True), "data": {"name": result["data"].get("name")}}
    emit(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
