"""Opaque sessions and isolated SQLite workspaces for the local-first release.

The legacy single-user file is never assigned to an arbitrary first visitor.
Its owner can transfer it using a one-time, locally provisioned restore code.
"""

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from contextvars import ContextVar
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.responses import JSONResponse

from .database import Base, make_database
from .models import Profile
from .interface_language import current_language, normalize_language

current_identity = ContextVar("icompass_identity", default=None)
COOKIE = os.getenv("ICOMPASS_COOKIE_NAME", "icompass_session")
ITERATIONS = 600_000


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    value = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return f"{salt}:{value}"


class IdentityStore:
    def __init__(self, legacy_engine, seed=True):
        if legacy_engine.dialect.name != "sqlite":
            raise RuntimeError("This local account release requires a SQLite DATABASE_URL.")
        self.legacy = Path(legacy_engine.url.database).resolve()
        self.root = self.legacy.parent / (self.legacy.stem + "-workspaces")
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "identity.sqlite"
        self.seed = seed
        self.pools = {}
        self.lock = threading.RLock()
        self.dummy_password = password_hash(secrets.token_urlsafe(32))
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL,workspace TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY,owner TEXT,created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,workspace TEXT NOT NULL,user_id TEXT,csrf TEXT NOT NULL,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts(key TEXT PRIMARY KEY,count INTEGER NOT NULL,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS restores(code TEXT PRIMARY KEY,workspace TEXT NOT NULL,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def workspace_factory(self, workspace):
        if not re.fullmatch(r"[a-f0-9]{32}", workspace):
            raise RuntimeError("Invalid workspace identifier")
        with self.lock:
            if workspace not in self.pools:
                from .advising import ResearchJob
                from .seed import seed_programs

                # API and Worker have separate in-process locks. Serialize cold
                # initialization through their shared identity database.
                with self.connect() as initialization_lock:
                    initialization_lock.execute("BEGIN IMMEDIATE")
                    engine, factory = make_database(
                        "sqlite:///" + str(self.root / (workspace + ".sqlite"))
                    )
                    Base.metadata.create_all(engine)
                    with factory() as session:
                        for job in session.scalars(
                            select(ResearchJob).where(ResearchJob.status.in_(["queued", "running"]))
                        ):
                            job.status = "failed"
                            job.error = "服务重启中断了研究任务，请重试。"
                        from .workflow_models import WorkflowRun, QueueJob
                        from .workflow_runs import WORKER  # noqa: F401 -- register ORM/runtime models

                        for run in session.scalars(
                            select(WorkflowRun).where(
                                WorkflowRun.status.in_(["queued", "running", "waiting", "blocked"])
                            )
                        ):
                            delivery = session.get(QueueJob, run.id)
                            if delivery and delivery.status in {
                                'ready',
                                'leased',
                                'waiting',
                                'blocked',
                            }:
                                continue
                            run.status = "interrupted"
                            run.error = "服务重启中断了操作。输入和已保存结果仍保留，可重试。"
                        session.commit()
                        if self.seed:
                            seed_programs(session)
                    self.pools[workspace] = (engine, factory)
            return self.pools[workspace][1]

    def factory(self):
        identity = current_identity.get()
        if not identity:
            raise RuntimeError("A workspace identity is required")
        return self.workspace_factory(identity["workspace"])()

    def has_data(self, workspace):
        from .advising import AdvisingState, StandardProfile, Intention
        from .models import Application

        with self.workspace_factory(workspace)() as session:
            state = session.get(AdvisingState, 1)
            if state:
                data = state.data
                if (
                    data.get("standard_profile", StandardProfile().model_dump())
                    != StandardProfile().model_dump()
                    or data.get("intention", Intention().model_dump()) != Intention().model_dump()
                    or data.get("shortlist_ids")
                ):
                    return True
            from .workflow_models import WorkflowRecord

            if session.scalar(
                select(WorkflowRecord.id)
                .where(
                    WorkflowRecord.kind.in_(
                        [
                            "message",
                            "conversation",
                            "candidate",
                            "application",
                            "file",
                            "experience",
                            "material",
                            "document",
                            "recommender",
                        ]
                    )
                )
                .limit(1)
            ):
                return True
            pref = session.get(WorkflowRecord, "preferences")
            if pref and (
                pref.data.get("directions") or pref.data.get("countries") or pref.data.get("notes")
            ):
                return True
            old = session.get(Profile, 1)
            return bool((old and old.data) or session.scalar(select(Application.id).limit(1)))

    def resolve(self, raw):
        if not raw:
            return None
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM sessions WHERE token=? AND expires>?", (digest(raw), time.time())
            ).fetchone()
            if not row:
                return None
            result = dict(row)
            if result["user_id"]:
                user = db.execute("SELECT * FROM users WHERE id=?", (result["user_id"],)).fetchone()
                if not user:
                    return None
                owner = db.execute(
                    "SELECT owner FROM workspaces WHERE id=?", (result["workspace"],)
                ).fetchone()
                if not owner or owner["owner"] != user["id"]:
                    return None
                result.update(email=user["email"])
            return result

    def new_session(self, db, workspace=None, user=None):
        workspace = workspace or secrets.token_hex(16)
        db.execute("INSERT OR IGNORE INTO workspaces VALUES(?,?,?)", (workspace, user, time.time()))
        raw, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        db.execute(
            "INSERT INTO sessions VALUES(?,?,?,?,?)",
            (digest(raw), workspace, user, csrf, time.time() + (30 if user else 90) * 86400),
        )
        return raw

    def guest(self):
        with self.connect() as db:
            raw = self.new_session(db)
        return raw, self.resolve(raw)

    def public(self, identity):
        return {
            "authenticated": bool(identity["user_id"]),
            "email": identity.get("email"),
            "workspace_id": identity["workspace"],
            "csrf_token": identity["csrf"],
        }

    def set_cookie(self, response, raw, request, authenticated=False):
        response.set_cookie(
            COOKIE,
            raw,
            httponly=True,
            samesite="lax",
            path="/",
            secure=os.getenv("COOKIE_SECURE") == "1" or request.url.scheme == "https",
            max_age=(30 if authenticated else 90) * 86400,
        )

    def limit(self, key, maximum=12):
        key = digest(key)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM attempts WHERE key=?", (key,)).fetchone()
            count = row["count"] + 1 if row and row["expires"] > time.time() else 1
            expiry = row["expires"] if row and row["expires"] > time.time() else time.time() + 900
            db.execute("INSERT OR REPLACE INTO attempts VALUES(?,?,?)", (key, count, expiry))
        if count > maximum:
            raise HTTPException(429, "尝试次数较多，请 15 分钟后重试。")

    def prepare_legacy(self):
        """Local administration only; never exposed as a provisioning endpoint."""
        with self.connect() as db:
            if db.execute("SELECT 1 FROM metadata WHERE key='legacy_imported'").fetchone():
                return None
            workspace = secrets.token_hex(16)
            with (
                sqlite3.connect(self.legacy) as source,
                sqlite3.connect(self.root / (workspace + ".sqlite")) as target,
            ):
                source.backup(target)
            db.execute("INSERT INTO workspaces VALUES(?,NULL,?)", (workspace, time.time()))
            code = secrets.token_urlsafe(32)
            db.execute(
                "INSERT INTO restores VALUES(?,?,?)", (digest(code), workspace, time.time() + 86400)
            )
            db.execute("INSERT INTO metadata VALUES('legacy_imported',?)", (workspace,))
            return code

    def close(self):
        for engine, _ in self.pools.values():
            engine.dispose()


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=6, max_length=128)
    draft_choice: str | None = None


def auth_router(store):
    router = APIRouter(prefix="/api/v1/auth", tags=["identity"])

    def identity():
        return current_identity.get()

    def finish(response, request, raw):
        result = store.resolve(raw)
        store.set_cookie(response, raw, request, bool(result["user_id"]))
        return store.public(result)

    @router.get("/session")
    def me():
        return store.public(identity())

    @router.post("/register")
    def register(payload: Credentials, request: Request, response: Response):
        current = identity()
        if current["user_id"]:
            raise HTTPException(400, "你已经登录。")
        email = payload.email.strip().casefold()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            raise HTTPException(422, "请输入有效的邮箱地址。")
        store.limit("register:" + (request.client.host if request.client else "local"), 15)
        encoded = password_hash(payload.password)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                raise HTTPException(409, "这个邮箱已注册，请切换到登录。")
            owner = db.execute(
                "SELECT owner FROM workspaces WHERE id=?", (current["workspace"],)
            ).fetchone()
            if not owner or owner["owner"] is not None:
                raise HTTPException(409, "会话已变化，请刷新后重试。")
            user = secrets.token_hex(16)
            db.execute(
                "INSERT INTO users VALUES(?,?,?,?)", (user, email, encoded, current["workspace"])
            )
            db.execute("UPDATE workspaces SET owner=? WHERE id=?", (user, current["workspace"]))
            db.execute(
                "DELETE FROM sessions WHERE workspace=? AND user_id IS NULL",
                (current["workspace"],),
            )
            raw = store.new_session(db, current["workspace"], user)
        return finish(response, request, raw)

    @router.post("/login")
    def login(payload: Credentials, request: Request, response: Response):
        current = identity()
        email = payload.email.strip().casefold()
        store.limit("login:" + email + ":" + (request.client.host if request.client else "local"))
        store.limit("login-ip:" + (request.client.host if request.client else "local"), 60)
        with store.connect() as db:
            user = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        encoded = user["password"] if user else store.dummy_password
        valid = hmac.compare_digest(password_hash(payload.password, encoded.split(":")[0]), encoded)
        if not user or not valid:
            raise HTTPException(401, "邮箱或密码不正确。")
        if current["user_id"]:
            raise HTTPException(400, "请先退出当前账号。")
        guest_data = store.has_data(current["workspace"])
        account_data = store.has_data(user["workspace"])
        if guest_data and account_data and payload.draft_choice not in {"guest", "account"}:
            raise HTTPException(409, "DRAFT_CHOICE_REQUIRED")
        workspace = (
            current["workspace"]
            if guest_data and (not account_data or payload.draft_choice == "guest")
            else user["workspace"]
        )
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            owner = db.execute(
                "SELECT owner FROM workspaces WHERE id=?", (current["workspace"],)
            ).fetchone()
            if not owner or owner["owner"] is not None:
                raise HTTPException(409, "会话已变化，请刷新后重试。")
            if guest_data:
                db.execute(
                    "UPDATE workspaces SET owner=? WHERE id=? AND owner IS NULL",
                    (user["id"], current["workspace"]),
                )
                db.execute(
                    "DELETE FROM sessions WHERE workspace=? AND user_id IS NULL",
                    (current["workspace"],),
                )
            db.execute("DELETE FROM sessions WHERE token=?", (current["token"],))
            db.execute("UPDATE users SET workspace=? WHERE id=?", (workspace, user["id"]))
            raw = store.new_session(db, workspace, user["id"])
        return finish(response, request, raw)

    @router.post("/logout")
    def logout(request: Request, response: Response):
        with store.connect() as db:
            db.execute("DELETE FROM sessions WHERE token=?", (identity()["token"],))
            raw = store.new_session(db)
        return finish(response, request, raw)

    @router.get("/workspaces")
    def workspaces():
        current = identity()
        if not current["user_id"]:
            raise HTTPException(401, "请先登录。")
        with store.connect() as db:
            rows = db.execute(
                "SELECT id,created FROM workspaces WHERE owner=? ORDER BY created DESC",
                (current["user_id"],),
            ).fetchall()
        result = []
        from .advising import state_data

        for row in rows:
            with store.workspace_factory(row["id"])() as session:
                data = state_data(session)
                education = data["standard_profile"]["education"]
                result.append(
                    {
                        "id": row["id"],
                        "label": " · ".join(
                            filter(None, [education["university"], education["major"]])
                        )
                        or "背景草稿",
                        "active": row["id"] == current["workspace"],
                    }
                )
        return result

    @router.post("/workspaces/{workspace}/use")
    def use_workspace(workspace: str):
        current = identity()
        with store.connect() as db:
            if (
                not current["user_id"]
                or not db.execute(
                    "SELECT 1 FROM workspaces WHERE id=? AND owner=?",
                    (workspace, current["user_id"]),
                ).fetchone()
            ):
                raise HTTPException(404, "找不到这份资料。")
            db.execute("UPDATE users SET workspace=? WHERE id=?", (workspace, current["user_id"]))
            db.execute(
                "UPDATE sessions SET workspace=? WHERE token=?", (workspace, current["token"])
            )
        return {"ok": True}

    @router.post("/restore-local")
    def restore(payload: dict, request: Request, response: Response):
        if identity()["user_id"]:
            raise HTTPException(400, "请在访客状态恢复本机资料。")
        code = payload.get("code", "")
        if not isinstance(code, str) or len(code) > 200:
            raise HTTPException(400, "恢复凭据无效。")
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM restores WHERE code=? AND expires>?", (digest(code), time.time())
            ).fetchone()
            if not row:
                raise HTTPException(404, "恢复凭据已失效。")
            db.execute("DELETE FROM restores WHERE code=?", (digest(code),))
            db.execute("DELETE FROM sessions WHERE token=?", (identity()["token"],))
            raw = store.new_session(db, row["workspace"])
        return finish(response, request, raw)

    return router


class WorkspaceMiddleware:
    def __init__(self, app, store):
        self.app, self.store = app, store

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        request = Request(scope)
        raw = request.cookies.get(COOKIE)
        identity = self.store.resolve(raw)
        fresh = None
        unsafe = request.method not in {"GET", "HEAD", "OPTIONS"}
        if not identity:
            if unsafe:
                return await JSONResponse(
                    {"detail": "会话已过期，请刷新后重试。"}, status_code=401
                )(scope, receive, send)
            fresh, identity = self.store.guest()
        if unsafe:
            supplied = request.headers.get("x-csrf-token", "")
            origin = request.headers.get("origin")
            expected_host = request.url.hostname
            if not hmac.compare_digest(supplied, identity["csrf"]) or (
                origin and urlparse(origin).hostname != expected_host
            ):
                return await JSONResponse(
                    {"detail": "请求验证失败，请刷新后重试。"}, status_code=403
                )(scope, receive, send)
        gated = request.method == "POST" and (
            scope["path"] == "/api/v1/advising/jobs"
            or scope["path"].startswith("/api/v1/advising/confirm/")
            or re.fullmatch(r"/api/v1/applications/[^/]+/plan", scope["path"])
        )
        if gated and not identity["user_id"]:
            return await JSONResponse(
                {"detail": "请先登录，再开始项目研究或生成申请计划。"}, status_code=401
            )(scope, receive, send)
        token = current_identity.set(identity)
        language_token = current_language.set(
            normalize_language(request.headers.get('x-icompass-language'))
        )

        async def sender(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"cache-control", b"no-store"))
                if fresh:
                    response = Response()
                    self.store.set_cookie(response, fresh, request)
                    headers.extend((k, v) for k, v in response.raw_headers if k == b"set-cookie")
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, sender)
        finally:
            current_identity.reset(token)
            current_language.reset(language_token)
