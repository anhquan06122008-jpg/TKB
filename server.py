"""
EduMate LMS 2.0 / QLHT — Unified Cloud Server, Real-time SSE Hub & REST API

Features:
1. User Authentication & Security (Register, Login, Logout, Change Password,
   Recovery Key Password Reset, Multi-Device Session List & Revocation)
   using PBKDF2-HMAC-SHA256 (100,000 iterations) + random 16-byte salt.
2. Normalized Cloud Storage via CloudStore (SQLite WAL locally, or Supabase
   PostgreSQL via PostgREST HTTPS when SUPABASE_URL & SUPABASE_SERVICE_ROLE_KEY
   environment variables are configured).
3. Multi-device Real-time Synchronization via Server-Sent Events (GET /api/events)
   with heartbeat, originDeviceId anti-loop filtering, optimistic version checks,
   3-way field-level conflict resolution, and offline operation idempotency.
4. User-isolated Audit Trail, Versioned Server Backups, and Notification Due API.
5. 100% Zero external pip dependencies (Pure Python Standard Library).
"""

from datetime import datetime, timezone
import http.server
import json
import os
import queue
import re
import secrets
import socket
import socketserver
import sys
import threading
import urllib.parse

from cloud_store import (
    CloudStore,
    hash_secret,
    verify_secret,
)
from fap_integration import (
    merge_fap_sync_into_snapshot,
    parse_fap_exams_html,
    parse_fap_weekly_html,
    validate_fap_payload,
)

def _load_dotenv_file():
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except OSError:
        pass


_load_dotenv_file()

DB_FILE = os.environ.get("QLHT_DB_PATH") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "database.db"
)
DEFAULT_PORT = int(os.environ.get("PORT", 8080))

STORE = CloudStore(lambda: DB_FILE)
SHUTDOWN_EVENT = threading.Event()


class SSEPubSubHub:
    """Thread-safe per-user pub/sub broker for Server-Sent Events (/api/events)."""

    def __init__(self):
        self._lock = threading.RLock()
        self._channels = {}  # user_id -> list of {q, deviceId, subId}

    def subscribe(self, user_id, device_id=""):
        q = queue.Queue(maxsize=200)
        sub = {"q": q, "deviceId": device_id or "", "subId": secrets.token_hex(4)}
        with self._lock:
            self._channels.setdefault(user_id, []).append(sub)
        return sub

    def unsubscribe(self, user_id, sub):
        with self._lock:
            subs = self._channels.get(user_id)
            if not subs:
                return
            self._channels[user_id] = [s for s in subs if s["subId"] != sub["subId"]]
            if not self._channels[user_id]:
                self._channels.pop(user_id, None)

    def publish(self, user_id, event_type, payload):
        mutation_id = payload.get("mutationId") or secrets.token_hex(6)
        msg = {"id": mutation_id, "event": event_type, "data": payload}
        with self._lock:
            subs = list(self._channels.get(user_id, []))
        for sub in subs:
            try:
                sub["q"].put_nowait(msg)
            except queue.Full:
                try:
                    sub["q"].get_nowait()
                    sub["q"].put_nowait(msg)
                except Exception:
                    pass

    def active_count(self, user_id=None):
        with self._lock:
            if user_id:
                return len(self._channels.get(user_id, []))
            return sum(len(v) for v in self._channels.values())


SSE_HUB = SSEPubSubHub()


# ==============================================================================
# LEGACY EXPORTED HELPERS (Preserved for tests & external tools)
# ==============================================================================
def init_db():
    STORE.init_schema()


def hash_password(password, salt=None):
    return hash_secret(password, salt)


def verify_password(password, stored_hash, salt):
    return verify_secret(password, stored_hash, salt)


def get_authenticated_user(headers):
    return STORE.get_authenticated_user(headers)


def _extract_token(headers, query_dict=None):
    auth = headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        tok = auth[7:].strip()
        if tok:
            return tok
    if query_dict and "token" in query_dict and query_dict["token"]:
        return query_dict["token"][0].strip()
    return ""


def _device_meta_from_headers(headers, body=None, query_dict=None):
    b = body if isinstance(body, dict) else {}
    q = query_dict or {}
    dev_id = (
        str(b.get("deviceId") or headers.get("X-Device-Id") or (q.get("deviceId") or [""])[0] or "").strip()
    )[:64]
    dev_name = (
        str(b.get("deviceName") or headers.get("X-Device-Name") or (q.get("deviceName") or [""])[0] or "").strip()
    )[:80]
    ua = str(headers.get("User-Agent") or "")[:200]
    if not dev_name and ua:
        if "iPhone" in ua or "iPad" in ua:
            dev_name = "iPhone/iPad"
        elif "Android" in ua:
            dev_name = "Điện thoại Android"
        elif "Windows" in ua:
            dev_name = "Laptop Windows"
        elif "Macintosh" in ua:
            dev_name = "MacBook"
        else:
            dev_name = "Trình duyệt Web"
    return dev_id, dev_name or "Trình duyệt Web", ua


def _try_dispatch_web_push(user_id, alert_list):
    """
    Best-effort Web Push delivery ONLY if optional `pywebpush` and VAPID keys
    exist in server environment. Returns count dispatched without failing stdlib mode.
    """
    vapid_priv = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    vapid_claims_sub = os.environ.get("VAPID_SUBJECT", "mailto:admin@qlht.local").strip()
    if not vapid_priv or not alert_list:
        return 0
    try:
        from pywebpush import webpush  # type: ignore
    except ImportError:
        return 0

    subs = STORE.list_push_subscriptions(user_id)
    sent = 0
    for s in subs:
        for alert in alert_list[:3]:
            try:
                webpush(
                    subscription_info={
                        "endpoint": s["endpoint"],
                        "keys": {"p256dh": s.get("p256dh", ""), "auth": s.get("auth_secret", "")},
                    },
                    data=json.dumps({"title": alert["title"], "body": alert["body"], "tag": alert["key"]}, ensure_ascii=False),
                    vapid_private_key=vapid_priv,
                    vapid_claims={"sub": vapid_claims_sub},
                )
                sent += 1
            except Exception:
                pass
    return sent


# ==============================================================================
# HTTP REQUEST HANDLER
# ==============================================================================
class EduMateHandler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "application/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".webmanifest": "application/manifest+json; charset=utf-8",
        ".svg": "image/svg+xml",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=os.path.dirname(os.path.abspath(__file__)), **kwargs)

    def log_message(self, format, *args):
        # Scrub Bearer tokens from URL query logs (e.g. /api/events?token=...)
        safe_args = []
        for a in args:
            s = re.sub(r"token=[^&\s]+", "token=***", str(a))
            safe_args.append(s)
        super().log_message(format, *safe_args)

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Authorization, X-Device-Id, X-Device-Name, Cache-Control",
        )

    def send_json(self, status_code, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def _handle_sse_stream(self, user, device_id):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self._send_cors_headers()
        self.end_headers()

        sub = SSE_HUB.subscribe(user["id"], device_id)
        try:
            hello = json.dumps({
                "connected": True,
                "userId": user["id"],
                "backendMode": STORE.backend_mode(),
                "serverTime": datetime.now(timezone.utc).isoformat(),
            }, ensure_ascii=False)
            self.wfile.write(f"event: connected\ndata: {hello}\n\n".encode("utf-8"))
            self.wfile.flush()

            last_ping = 0.0
            while not SHUTDOWN_EVENT.is_set():
                try:
                    msg = sub["q"].get(timeout=1.0)
                    raw = json.dumps(msg["data"], ensure_ascii=False)
                    frame = f"id: {msg['id']}\nevent: {msg['event']}\ndata: {raw}\n\n"
                    self.wfile.write(frame.encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    last_ping += 1.0
                    if last_ping >= 12.0:
                        last_ping = 0.0
                        self.wfile.write(b": heartbeat\n\n")
                        self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            SSE_HUB.unsubscribe(user["id"], sub)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/api/health", "/api/ping"):
            vapid_pub = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
            return self.send_json(200, {
                "success": True,
                "status": "online",
                "app": "QLHT / EduMate Cloud Server",
                "version": "4.0.0",
                "backendMode": STORE.backend_mode(),
                "realtime": "sse",
                "sseSubscribers": SSE_HUB.active_count(),
                "vapidConfigured": bool(vapid_pub and os.environ.get("VAPID_PRIVATE_KEY")),
                "time": datetime.now(timezone.utc).isoformat(),
            })

        if path == "/api/config":
            sb_url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
            sb_anon = os.environ.get("SUPABASE_ANON_KEY", "").strip()
            auth_cfg = bool(sb_url and sb_anon)
            return self.send_json(200, {
                "ok": True,
                "app": "QLHT / EduMate TKB",
                "pythonServer": True,
                "authConfigured": auth_cfg,
                "supabaseUrl": sb_url if auth_cfg else "",
                "supabaseAnonKey": sb_anon if auth_cfg else "",
                "backendMode": STORE.backend_mode(),
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            })

        if path == "/api/push/vapid-public-key":
            vapid_pub = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
            return self.send_json(200, {
                "success": True,
                "configured": bool(vapid_pub),
                "publicKey": vapid_pub or None,
            })

        # SSE Real-time Event Stream
        if path == "/api/events":
            tok = _extract_token(self.headers, qs)
            user = STORE.get_authenticated_user({"Authorization": f"Bearer {tok}"})
            if not user:
                return self.send_json(401, {"success": False, "error": "Phiên SSE không hợp lệ hoặc đã hết hạn."})
            dev_id, _, _ = _device_meta_from_headers(self.headers, query_dict=qs)
            return self._handle_sse_stream(user, dev_id)

        if path == "/api/auth/me":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập hoặc phiên hết hạn."})
            return self.send_json(200, {"success": True, "user": user})

        if path == "/api/auth/sessions":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            tok = _extract_token(self.headers)
            return self.send_json(200, {
                "success": True,
                "sessions": STORE.list_user_sessions(user["id"], current_token=tok),
            })

        if path == "/api/sync/pull":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            boot = STORE.get_bootstrap_data(user["id"])
            return self.send_json(200, {
                "success": True,
                "data": boot["data"],
                "version": boot["version"],
                "updatedAt": boot["updatedAt"],
                "backendMode": STORE.backend_mode(),
            })

        if path == "/api/v2/sync/bootstrap":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            include_deleted = (qs.get("includeDeleted") or ["0"])[0] == "1"
            boot = STORE.get_bootstrap_data(user["id"], include_deleted=include_deleted)
            return self.send_json(200, {
                "success": True,
                "hasData": boot["hasData"],
                "data": boot["data"],
                "version": boot["version"],
                "updatedAt": boot["updatedAt"],
                "backendMode": STORE.backend_mode(),
                "serverTime": datetime.now(timezone.utc).isoformat(),
            })

        if path == "/api/audit":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            limit = int((qs.get("limit") or ["60"])[0] or 60)
            return self.send_json(200, {"success": True, "logs": STORE.list_audit_logs(user["id"], limit=limit)})

        if path == "/api/backups":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            return self.send_json(200, {"success": True, "backups": STORE.list_backups(user["id"])})

        if path == "/api/backups/detail":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            bid = (qs.get("id") or [""])[0].strip()
            detail = STORE.get_backup_detail(user["id"], bid)
            if not detail:
                return self.send_json(404, {"success": False, "error": "Không tìm thấy bản sao lưu."})
            return self.send_json(200, {"success": True, "backup": detail})

        if path == "/api/notifications/due":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            now_override = (qs.get("at") or [""])[0].strip()
            now_dt = None
            if now_override:
                try:
                    now_dt = datetime.fromisoformat(now_override.replace("Z", "+00:00"))
                except ValueError:
                    return self.send_json(400, {"success": False, "error": "Tham số thời gian `at` không hợp lệ."})
            alerts = STORE.evaluate_due_notifications(user["id"], now_dt=now_dt)
            pushed = _try_dispatch_web_push(user["id"], alerts) if alerts else 0
            return self.send_json(200, {
                "success": True,
                "alerts": alerts,
                "webPushDispatched": pushed,
                "evaluatedAt": (now_dt or datetime.now(timezone.utc)).isoformat(),
            })

        if path == "/api/fap/status":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            return self.send_json(200, {"success": True, "fap": STORE.get_fap_status(user["id"])})

        if path == "/api/fap/logs":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            limit = int((qs.get("limit") or ["30"])[0] or 30)
            return self.send_json(200, {"success": True, "logs": STORE.list_fap_sync_logs(user["id"], limit=limit)})

        if path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        content_length = int(self.headers.get("Content-Length", 0))
        post_data = self.rfile.read(content_length)
        try:
            body = json.loads(post_data.decode("utf-8")) if post_data else {}
        except Exception:
            return self.send_json(400, {"success": False, "error": "Dữ liệu JSON không hợp lệ."})

        dev_id, dev_name, ua = _device_meta_from_headers(self.headers, body=body)

        # --- 1. REGISTER ---
        if path == "/api/auth/register":
            username = str(body.get("username", "")).strip().lower()
            email = str(body.get("email", "")).strip().lower()
            password = str(body.get("password", "")).strip()
            display_name = str(body.get("displayName", "")).strip() or username

            if not username or len(username) < 3:
                return self.send_json(400, {"success": False, "error": "Tên đăng nhập tối thiểu 3 ký tự."})
            if not email or "@" not in email:
                return self.send_json(400, {"success": False, "error": "Email không hợp lệ."})
            if not password or len(password) < 6:
                return self.send_json(400, {"success": False, "error": "Mật khẩu tối thiểu 6 ký tự."})

            res, err = STORE.create_user(username, email, password, display_name, dev_id, dev_name, ua)
            if err:
                return self.send_json(409, {"success": False, "error": err})
            return self.send_json(201, {"success": True, **res})

        # --- 2. LOGIN ---
        if path == "/api/auth/login":
            login_id = str(body.get("login", "")).strip().lower()
            password = str(body.get("password", "")).strip()
            if not login_id or not password:
                return self.send_json(400, {"success": False, "error": "Vui lòng nhập tên đăng nhập/email và mật khẩu."})

            user_row = STORE.get_user_by_login(login_id)
            if not user_row or not verify_password(password, user_row["password_hash"], user_row["salt"]):
                return self.send_json(401, {"success": False, "error": "Tài khoản hoặc mật khẩu không chính xác."})

            token = STORE.create_session(user_row["id"], dev_id, dev_name, ua)
            user_obj = {
                "id": user_row["id"],
                "username": user_row["username"],
                "email": user_row["email"],
                "displayName": user_row["display_name"],
                "createdAt": user_row["created_at"],
                "hasRecoveryCode": bool(user_row.get("recovery_code_hash")),
                "sessionId": __import__("hashlib").sha256(token.encode()).hexdigest()[:12],
            }
            return self.send_json(200, {"success": True, "token": token, "user": user_obj})

        # --- 3. LOGOUT ---
        if path == "/api/auth/logout":
            tok = _extract_token(self.headers)
            STORE.delete_session_token(tok)
            return self.send_json(200, {"success": True, "message": "Đã đăng xuất thành công."})

        # --- 4. CHANGE PASSWORD ---
        if path == "/api/auth/change-password":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            old_password = str(body.get("oldPassword", "")).strip()
            new_password = str(body.get("newPassword", "")).strip()
            if not old_password or not new_password or len(new_password) < 6:
                return self.send_json(400, {"success": False, "error": "Mật khẩu mới phải có tối thiểu 6 ký tự."})
            row = STORE.get_user_by_id(user["id"])
            if not row or not verify_password(old_password, row["password_hash"], row["salt"]):
                return self.send_json(400, {"success": False, "error": "Mật khẩu hiện tại không đúng."})
            STORE.update_password(user["id"], new_password)
            return self.send_json(200, {"success": True, "message": "Đổi mật khẩu thành công!"})

        # --- 5. RECOVERY KEY GENERATION & PASSWORD RESET ---
        if path == "/api/auth/recovery-code":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            code = STORE.regenerate_recovery_code(user["id"])
            return self.send_json(200, {"success": True, "recoveryCode": code})

        if path == "/api/auth/reset-password":
            login_id = str(body.get("login", "")).strip().lower()
            recovery_code = str(body.get("recoveryCode", "")).strip()
            new_password = str(body.get("newPassword", "")).strip()
            if not login_id or not recovery_code or len(new_password) < 6:
                return self.send_json(400, {"success": False, "error": "Cần nhập tài khoản, mã khôi phục và mật khẩu mới (>= 6 ký tự)."})
            ok, err = STORE.reset_password_with_recovery(login_id, recovery_code, new_password)
            if not ok:
                return self.send_json(401, {"success": False, "error": err})
            return self.send_json(200, {"success": True, "message": "Khôi phục mật khẩu thành công. Các phiên cũ đã được thu hồi."})

        # --- 6. MULTI-DEVICE SESSION REVOCATION ---
        if path == "/api/auth/sessions/revoke":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            sid = str(body.get("sessionId", "")).strip()
            if not sid:
                return self.send_json(400, {"success": False, "error": "Thiếu sessionId."})
            if not STORE.revoke_user_session(user["id"], sid):
                return self.send_json(404, {"success": False, "error": "Không tìm thấy phiên thuộc tài khoản của bạn."})
            SSE_HUB.publish(user["id"], "session_revoked", {"sessionId": sid})
            return self.send_json(200, {"success": True, "message": "Đã đăng xuất thiết bị khỏi tài khoản."})

        # --- 7. LEGACY FULL-SNAPSHOT PUSH ---
        if path == "/api/sync/push":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            data_obj = body.get("data")
            if not data_obj or not isinstance(data_obj, dict):
                return self.send_json(400, {"success": False, "error": "Dữ liệu thời khóa biểu không hợp lệ."})
            res = STORE.legacy_sync_push(user["id"], data_obj, device_id=dev_id, device_name=dev_name)
            SSE_HUB.publish(user["id"], "sync_refresh", {
                "mutationId": secrets.token_hex(6),
                "originDeviceId": dev_id,
                "originDeviceName": dev_name,
                "summary": "Đồng bộ toàn bộ thời khóa biểu",
                "version": res["version"],
            })
            return self.send_json(200, {"success": True, **res})

        # --- 8. GRANULAR REAL-TIME MUTATION & FIELD-LEVEL CONFLICT SYNC ---
        if path == "/api/v2/sync/mutate":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            ops = body.get("ops")
            if not isinstance(ops, list) or not ops:
                return self.send_json(400, {"success": False, "error": "Danh sách thao tác `ops` không hợp lệ."})
            payload, code = STORE.apply_ops_batch(user["id"], dev_id, dev_name, ops)
            if payload.get("deltas"):
                SSE_HUB.publish(user["id"], "sync_delta", {
                    "mutationId": secrets.token_hex(6),
                    "originDeviceId": dev_id,
                    "originDeviceName": dev_name,
                    "deltas": payload["deltas"],
                    "serverTime": payload.get("serverTime"),
                })
            return self.send_json(code, payload)

        # --- 9. SERVER BACKUPS & SAFE RESTORE ---
        if path == "/api/backups":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            label = str(body.get("label") or "").strip()
            bak = STORE.create_backup(user["id"], label=label, trigger_type="manual")
            return self.send_json(201, {"success": True, "backup": bak})

        if path == "/api/backups/restore":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            bid = str(body.get("backupId") or "").strip()
            if not bid:
                return self.send_json(400, {"success": False, "error": "Thiếu backupId."})
            res, err = STORE.restore_backup(user["id"], bid, device_id=dev_id, device_name=dev_name)
            if err:
                return self.send_json(404, {"success": False, "error": err})
            SSE_HUB.publish(user["id"], "sync_refresh", {
                "mutationId": secrets.token_hex(6),
                "originDeviceId": dev_id,
                "originDeviceName": dev_name,
                "summary": f"Khôi phục bản sao lưu: {res['restored']['label']}",
            })
            return self.send_json(200, {"success": True, **res})

        # --- 10. WEB PUSH SUBSCRIPTION ---
        if path == "/api/push/subscribe":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            sub_obj = body.get("subscription") if isinstance(body.get("subscription"), dict) else {}
            res, err = STORE.save_push_subscription(user["id"], dev_id, sub_obj, ua)
            if err:
                return self.send_json(400, {"success": False, "error": err})
            return self.send_json(200, {"success": True, "subscription": res})

        # --- 11. AUTOMATED FAP INTEGRATION (READ-ONLY PARSE + CONFLICT-SAFE MERGE) ---
        if path == "/api/fap/settings":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            fap_state = STORE.update_fap_settings(
                user["id"],
                auto_sync_enabled=bool(body.get("autoSyncEnabled", True)),
                auto_sync_interval_min=body.get("autoSyncIntervalMin", 30),
                conflict_policy=str(body.get("conflictPolicy") or "preserve_user_edits"),
            )
            return self.send_json(200, {"success": True, "fap": fap_state})

        if path == "/api/fap/disconnect":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            fap_state = STORE.disconnect_fap(user["id"])
            return self.send_json(200, {"success": True, "fap": fap_state})

        if path == "/api/fap/sync":
            user = STORE.get_authenticated_user(self.headers)
            if not user:
                return self.send_json(401, {"success": False, "error": "Chưa đăng nhập."})
            t0 = datetime.now(timezone.utc)
            trigger = str(body.get("trigger") or "extension")[:24]
            fap_cfg = STORE.get_fap_status(user["id"])
            conflict_policy = str(body.get("conflictPolicy") or fap_cfg.get("conflictPolicy") or "preserve_user_edits")

            raw_payload = dict(body)
            # Support raw HTML arrays from Authorized Companion Extension or pre-parsed JSON
            weekly_htmls = body.get("weeklyHtmls") if isinstance(body.get("weeklyHtmls"), list) else []
            if isinstance(body.get("weeklyHtml"), str) and body["weeklyHtml"].strip():
                weekly_htmls = [body["weeklyHtml"]] + weekly_htmls
            if weekly_htmls:
                parsed_sessions = []
                parsed_dates = []
                student_meta = {}
                for html_chunk in weekly_htmls[:8]:
                    res_w = parse_fap_weekly_html(html_chunk, fallback_year=body.get("year"))
                    if res_w["warnings"] and any("Cloudflare" in w for w in res_w["warnings"]):
                        dur_ms = int((datetime.now(timezone.utc) - t0).total_seconds() * 1000)
                        err_msg = res_w["warnings"][0]
                        fap_state = STORE.record_fap_sync_result(
                            user["id"], "failed", trigger=trigger, summary="Bị chặn xác minh Cloudflare trên FAP",
                            error_message=err_msg, duration_ms=dur_ms,
                        )
                        return self.send_json(422, {"success": False, "error": err_msg, "fap": fap_state})
                    parsed_sessions.extend(res_w["sessions"])
                    parsed_dates.extend(res_w["weekDates"])
                    if res_w["student"].get("rollNumber"):
                        student_meta = res_w["student"]
                raw_payload["sessions"] = parsed_sessions
                if student_meta:
                    raw_payload["student"] = {**student_meta, **(raw_payload.get("student") or {})}
                if parsed_dates:
                    sorted_d = sorted(set(parsed_dates))
                    raw_payload["syncedWindow"] = {"from": sorted_d[0], "to": sorted_d[-1]}

            if isinstance(body.get("examsHtml"), str) and body["examsHtml"].strip():
                res_e = parse_fap_exams_html(body["examsHtml"], fallback_year=body.get("year"))
                raw_payload["exams"] = res_e["exams"]

            validated, err = validate_fap_payload(raw_payload)
            if err:
                dur_ms = int((datetime.now(timezone.utc) - t0).total_seconds() * 1000)
                fap_state = STORE.record_fap_sync_result(
                    user["id"], "failed", trigger=trigger, summary="Dữ liệu FAP không hợp lệ",
                    error_message=err, duration_ms=dur_ms,
                )
                return self.send_json(400, {"success": False, "error": err, "fap": fap_state})

            boot = STORE.get_bootstrap_data(user["id"])
            current_snap = boot["data"] if (boot["hasData"] and boot["data"]) else {"v": 4, "subjects": [], "rules": [], "tasks": [], "exams": [], "settings": {}}
            merged_snap, stats = merge_fap_sync_into_snapshot(current_snap, validated, conflict_policy=conflict_policy)
            push_res = STORE.legacy_sync_push(user["id"], merged_snap, device_id=dev_id or "fap_sync", device_name="FAP Auto Sync")
            dur_ms = int((datetime.now(timezone.utc) - t0).total_seconds() * 1000)
            summary = (
                f"Đồng bộ FAP: +{stats['sessionsAdded']} buổi mới, "
                f"{stats['sessionsUpdated']} cập nhật, -{stats['sessionsRemoved']} hủy, "
                f"+{stats['examsAdded']} lịch thi"
            )
            fap_state = STORE.record_fap_sync_result(
                user["id"], "synced", student=validated["student"], stats=stats,
                trigger=trigger, summary=summary, duration_ms=dur_ms,
            )
            SSE_HUB.publish(user["id"], "sync_refresh", {
                "mutationId": secrets.token_hex(6),
                "originDeviceId": dev_id or "fap_sync",
                "originDeviceName": "FAP Auto Sync",
                "summary": summary,
                "version": push_res["version"],
            })
            return self.send_json(200, {
                "success": True,
                "stats": stats,
                "version": push_res["version"],
                "data": merged_snap,
                "fap": fap_state,
            })

        return self.send_json(404, {"success": False, "error": "API route không tồn tại."})


class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def run_server(port=DEFAULT_PORT):
    SHUTDOWN_EVENT.clear()
    init_db()
    local_ip = get_local_ip()
    server_address = ("", port)
    with ThreadedTCPServer(server_address, EduMateHandler) as httpd:
        print("=" * 70)
        print("🚀 HỆ THỐNG QUẢN LÝ HỌC TẬP (QLHT) 4.0 - CLOUD & REAL-TIME SYNC")
        print(f"   Storage Driver: {STORE.backend_mode()}")
        print("=" * 70)
        print(f"💻 Trên Máy tính (Laptop):       http://localhost:{port}")
        if local_ip != "127.0.0.1":
            print(f"📱 Trên Điện thoại (cùng Wi-Fi): http://{local_ip}:{port}")
        print("=" * 70)
        print("Nhấn Ctrl + C để dừng máy chủ.\n")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nĐang tắt server...")
            SHUTDOWN_EVENT.set()
            httpd.server_close()


if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PORT))
    run_server(port)
