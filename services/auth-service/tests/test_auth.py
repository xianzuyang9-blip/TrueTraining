"""
services/auth-service/tests/test_auth.py

Unit tests for the auth-service endpoints.

Covers: rate limiting (SEC-08), email enumeration prevention (SEC-09),
token denylist (SEC-07), JWT error sanitisation (SEC-06), and password
strength enforcement (SEC-10).

Fixture dependency: conftest.py in this directory.
"""

from __future__ import annotations

import uuid
import pytest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

TENANT_SLUG = "test-tenant"


def _reg_payload(email: str = None, password: str = "SecurePass1!") -> dict:
    """Return a minimal RegisterRequest body."""
    return {
        "email": email or f"user-{uuid.uuid4().hex[:8]}@example.com",
        "password": password,
        "tenant_slug": TENANT_SLUG,
    }


def _login_payload(email: str, password: str = "SecurePass1!") -> dict:
    return {"email": email, "password": password, "tenant_slug": TENANT_SLUG}


# ---------------------------------------------------------------------------
# /register
# ---------------------------------------------------------------------------

class TestRegister:
    @pytest.mark.asyncio
    async def test_register_success_returns_token(self, client, db_session):
        """Happy-path: new user gets a 201 + bearer token."""
        resp = await client.post("/auth/register", json=_reg_payload())
        assert resp.status_code == 201
        body = resp.json()
        assert "access_token" in body
        assert body["token_type"] == "bearer"

    @pytest.mark.asyncio
    async def test_register_short_password_rejected(self, client, db_session):
        """SEC-10: passwords shorter than 8 chars are rejected (422)."""
        resp = await client.post("/auth/register", json=_reg_payload(password="short"))
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_register_invalid_email_rejected(self, client, db_session):
        """Pydantic EmailStr validation rejects non-email strings."""
        payload = _reg_payload()
        payload["email"] = "not-an-email"
        resp = await client.post("/auth/register", json=payload)
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_register_duplicate_email_no_409(self, client, db_session):
        """
        SEC-09: registering an existing email must NOT return 409.

        The response must be indistinguishable from a successful new
        registration to prevent email enumeration.
        """
        payload = _reg_payload()
        resp1 = await client.post("/auth/register", json=payload)
        assert resp1.status_code == 201

        payload2 = dict(payload, password="WrongPassword9!")
        resp2 = await client.post("/auth/register", json=payload2)
        assert resp2.status_code == 201
        assert "access_token" in resp2.json()
        assert "exist" not in resp2.text.lower()

    @pytest.mark.asyncio
    async def test_register_rate_limit(self, client, db_session, redis_mock):
        """
        SEC-08: the 11th request from the same IP within the window is 429.
        """
        for i in range(10):
            payload = _reg_payload()  # unique emails so DB inserts succeed
            r = await client.post("/auth/register", json=payload)
            assert r.status_code == 201, f"Expected 201 on attempt {i + 1}, got {r.status_code}"

        r = await client.post("/auth/register", json=_reg_payload())
        assert r.status_code == 429
        assert "Retry-After" in r.headers


# ---------------------------------------------------------------------------
# /login
# ---------------------------------------------------------------------------

class TestLogin:
    @pytest.mark.asyncio
    async def test_login_success(self, client, db_session):
        """Happy-path: correct credentials -> 200 + token."""
        payload = _reg_payload()
        await client.post("/auth/register", json=payload)
        resp = await client.post("/auth/login", json=_login_payload(payload["email"], payload["password"]))
        assert resp.status_code == 200
        assert "access_token" in resp.json()

    @pytest.mark.asyncio
    async def test_login_wrong_password_401(self, client, db_session):
        """Wrong password must return 401, not 500."""
        payload = _reg_payload()
        await client.post("/auth/register", json=payload)
        resp = await client.post("/auth/login", json=_login_payload(payload["email"], "WrongPassword9!"))
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_login_unknown_user_401(self, client, db_session):
        """Unknown email must return 401 (no email enumeration via 404)."""
        resp = await client.post("/auth/login", json=_login_payload("nobody@example.com"))
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_login_rate_limit(self, client, db_session, redis_mock):
        """SEC-08: 11th login attempt from the same IP is 429."""
        payload = _reg_payload()
        await client.post("/auth/register", json=payload)
        for _ in range(10):
            await client.post("/auth/login", json=_login_payload(payload["email"]))
        r = await client.post("/auth/login", json=_login_payload(payload["email"]))
        assert r.status_code == 429
        assert "Retry-After" in r.headers


# ---------------------------------------------------------------------------
# /logout + /me + denylist (SEC-07)
# ---------------------------------------------------------------------------

class TestLogoutAndDenylist:
    @pytest.mark.asyncio
    async def test_logout_revokes_token(self, client, db_session):
        """SEC-07: a logged-out token must be rejected on /me."""
        payload = _reg_payload()
        reg = await client.post("/auth/register", json=payload)
        token = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        me_resp = await client.get("/auth/me", headers=headers)
        assert me_resp.status_code == 200

        logout_resp = await client.post("/auth/logout", headers=headers)
        assert logout_resp.status_code == 204

        me_after = await client.get("/auth/me", headers=headers)
        assert me_after.status_code == 401

    @pytest.mark.asyncio
    async def test_refresh_revokes_old_token(self, client, db_session):
        """SEC-07: the old token must be rejected after a refresh."""
        payload = _reg_payload()
        reg = await client.post("/auth/register", json=payload)
        old_token = reg.json()["access_token"]
        old_headers = {"Authorization": f"Bearer {old_token}"}

        refresh_resp = await client.post("/auth/refresh", headers=old_headers)
        assert refresh_resp.status_code == 200
        new_token = refresh_resp.json()["access_token"]
        assert new_token != old_token

        me_old = await client.get("/auth/me", headers=old_headers)
        assert me_old.status_code == 401

        new_headers = {"Authorization": f"Bearer {new_token}"}
        me_new = await client.get("/auth/me", headers=new_headers)
        assert me_new.status_code == 200

    @pytest.mark.asyncio
    async def test_me_bad_token_returns_generic_error(self, client, db_session):
        """SEC-06: malformed token detail must not leak library internals."""
        resp = await client.get(
            "/auth/me",
            headers={"Authorization": "Bearer this.is.garbage"},
        )
        assert resp.status_code == 401
        detail = resp.json().get("detail", "")
        assert "Invalid or expired token" in detail
        assert "jose" not in detail.lower()
        assert "Traceback" not in detail

    @pytest.mark.asyncio
    async def test_me_no_token_401(self, client):
        """Missing Authorization header -> 401."""
        resp = await client.get("/auth/me")
        assert resp.status_code == 401
