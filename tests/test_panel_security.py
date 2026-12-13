from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "site" / "backend"))

from panel import auth
from panel.security import security_headers


def _request(*, method: str = "POST", headers: dict[str, str] | None = None, session: dict | None = None):
    return SimpleNamespace(method=method, headers=headers or {}, session=session if session is not None else {})


class CsrfGuardTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_safe_methods_need_no_token(self) -> None:
        await auth.csrf_guard(_request(method="GET"))
        await auth.csrf_guard(_request(method="HEAD"))

    async def test_missing_token_is_rejected(self) -> None:
        request = _request(headers={"x-requested-with": "tybee-panel"}, session={"csrf_token": "a" * 32})
        with self.assertRaises(HTTPException) as raised:
            await auth.csrf_guard(request)
        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.headers["X-Tybee-Reason"], "csrf")

    async def test_wrong_token_is_rejected(self) -> None:
        request = _request(
            headers={"x-requested-with": "tybee-panel", "x-csrf-token": "b" * 32},
            session={"csrf_token": "a" * 32},
        )
        with self.assertRaises(HTTPException):
            await auth.csrf_guard(request)

    async def test_matching_token_is_accepted(self) -> None:
        token = "a" * 43
        request = _request(
            headers={"x-requested-with": "tybee-panel", "x-csrf-token": token},
            session={"csrf_token": token},
        )
        await auth.csrf_guard(request)

    async def test_cross_site_request_is_rejected(self) -> None:
        token = "a" * 43
        request = _request(
            headers={"x-requested-with": "tybee-panel", "x-csrf-token": token, "sec-fetch-site": "cross-site"},
            session={"csrf_token": token},
        )
        with self.assertRaises(HTTPException):
            await auth.csrf_guard(request)

    async def test_token_endpoint_is_stable(self) -> None:
        request = _request(method="GET")
        first = await auth.csrf_token(request)
        second = await auth.csrf_token(request)
        self.assertEqual(first, second)
        self.assertGreaterEqual(len(first["token"]), 32)


class SecurityHeadersTestCase(unittest.TestCase):
    def _request(self, path: str = "/", scheme: str = "https", forwarded: str | None = None):
        headers = {"host": "panel.example"}
        if forwarded is not None:
            headers["x-forwarded-proto"] = forwarded
        return SimpleNamespace(url=SimpleNamespace(path=path, scheme=scheme), headers=headers)

    def test_core_headers_and_csp(self) -> None:
        headers = security_headers(self._request())
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertIn("wss://panel.example", headers["Content-Security-Policy"])
        self.assertIn("Strict-Transport-Security", headers)

    def test_plain_http_has_no_hsts(self) -> None:
        headers = security_headers(self._request(scheme="http"))
        self.assertNotIn("Strict-Transport-Security", headers)

    def test_forwarded_proto_enables_hsts(self) -> None:
        headers = security_headers(self._request(scheme="http", forwarded="https"))
        self.assertIn("Strict-Transport-Security", headers)

    def test_telegram_widget_is_allowed_only_on_login_pages(self) -> None:
        login = security_headers(self._request(path="/login"))["Content-Security-Policy"]
        panel = security_headers(self._request(path="/finance"))["Content-Security-Policy"]
        self.assertIn("https://telegram.org", login)
        self.assertIn("'unsafe-eval'", login)
        self.assertNotIn("https://telegram.org", panel)
        self.assertNotIn("'unsafe-eval'", panel)


class _FakeSession:
    def __init__(self) -> None:
        self.executed: list[object] = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, statement: object) -> None:
        self.executed.append(statement)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


class LogoutRevocationTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_token_is_revoked_when_shift_bookkeeping_fails(self) -> None:
        request = SimpleNamespace(session={"session_token": "t" * 43})
        session = _FakeSession()
        with (
            patch.object(auth, "session_staff", AsyncMock(return_value=SimpleNamespace(telegram_id=7))),
            patch.object(auth, "end_shift", AsyncMock(side_effect=RuntimeError("shift storage is down"))),
            patch.object(auth, "write_audit", AsyncMock()),
            self.assertLogs("panel.auth", level="ERROR"),
        ):
            result = await auth.logout(request, session)
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(session.executed), 1)
        self.assertGreaterEqual(session.commits, 1)
        self.assertGreaterEqual(session.rollbacks, 1)
        self.assertNotIn("session_token", request.session)

    async def test_token_is_revoked_when_staff_lookup_fails(self) -> None:
        request = SimpleNamespace(session={"session_token": "t" * 43})
        session = _FakeSession()
        with (
            patch.object(auth, "session_staff", AsyncMock(side_effect=RuntimeError("database is down"))),
            self.assertLogs("panel.auth", level="ERROR"),
        ):
            result = await auth.logout(request, session)
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(session.executed), 1)
        self.assertGreaterEqual(session.commits, 1)
        self.assertNotIn("session_token", request.session)


if __name__ == "__main__":
    unittest.main()
