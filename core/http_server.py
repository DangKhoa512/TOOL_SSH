"""
http_server.py - API server cục bộ cho iPhone tải video và lấy cấu hình TikTok.

GET  /api/config              → JSON cấu hình hiện tại từ tab TikTok
GET  /api/videos              → JSON danh sách file video trong thư mục
GET  /api/videos/<filename>   → Tải file video cụ thể
GET  /api/videos/history      → JSON lịch sử video đã gửi theo từng username

POST /api/videos/random       → Tải 1 video ngẫu nhiên CHƯA gửi cho username này
     body: {"username": "ten_tai_khoan"}
     header X-History-Reset: true nếu đã hết video và reset vòng mới

POST /api/videos/reset        → Xóa lịch sử của 1 username (bắt đầu lại)
     body: {"username": "ten_tai_khoan"}  hoặc {"username": "ALL"} để xóa tất cả
"""
from __future__ import annotations

import json
import os
import random
import shutil
import socket
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

from PyQt6.QtCore import QThread, pyqtSignal

from core.logger import logger

# ── Trạng thái chia sẻ (UI thread ↔ server thread) ──────────────────
_config:        dict = {}
_video_folder:  str  = ""
_user_history:  dict[str, set[str]] = {}   # username → set(filename đã gửi)
_lock           = threading.Lock()

# ── Cache danh sách video (tránh scan disk mỗi request) ──────────────
_video_cache:   list[str] = []
_video_dirty:   bool      = True   # True = cần rescan

VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".3gp", ".webm"}

# ── Image state ───────────────────────────────────────────────────────
_image_folder:    str  = ""   # Nguồn 1: thispersondoesnotexist.com
_ai_image_folder: str  = ""   # Nguồn 2: ảnh AI gen từ tab AI Image
_image_lock       = threading.Lock()   # lock riêng để không tranh với video lock

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


def _list_images(folder: str) -> list[str]:
    if not folder or not os.path.isdir(folder):
        return []
    return sorted([
        f for f in os.listdir(folder)
        if os.path.isfile(os.path.join(folder, f))
        and os.path.splitext(f)[1].lower() in IMAGE_EXTS
        and not f.endswith(".serving")
    ])


class _ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    """HTTP server xử lý mỗi request trong thread riêng."""
    daemon_threads = True


def get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _list_videos(folder: str) -> list[str]:
    """Trả về danh sách file video đã sắp xếp trong folder."""
    if not folder or not os.path.isdir(folder):
        return []
    return sorted([
        f for f in os.listdir(folder)
        if os.path.isfile(os.path.join(folder, f))
        and os.path.splitext(f)[1].lower() in VIDEO_EXTS
    ])


def _get_cached_videos() -> list[str]:
    """Trả về danh sách video từ cache; chỉ rescan disk khi folder thay đổi."""
    global _video_cache, _video_dirty
    with _lock:
        if _video_dirty:
            _video_cache = _list_videos(_video_folder)
            _video_dirty = False
        return list(_video_cache)   # trả bản sao, tránh race condition


# ══════════════════════════════════════════════════════════════════════
# HTTP Handler
# ══════════════════════════════════════════════════════════════════════

class _TikTokHandler(BaseHTTPRequestHandler):

    # ── GET ───────────────────────────────────────────────────────────

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/") or "/"

        if path == "/api/config":
            self._serve_config()
        elif path == "/api/videos":
            self._serve_video_list()
        elif path == "/api/videos/history":
            self._serve_history()
        elif path == "/api/videos/random":
            self._send_json(405, {
                "error": "Method Not Allowed",
                "hint": "Dùng POST với body {\"username\": \"ten_tai_khoan\"}"
            })
        elif path.startswith("/api/videos/"):
            filename = os.path.basename(path[len("/api/videos/"):])
            self._serve_video_file(filename)
        elif path == "/api/images":
            self._serve_image_list()
        elif path.startswith("/api/images/next"):
            # Dùng startswith để tránh lỗi so sánh path không khớp chính xác
            segment = path[len("/api/images/next"):].strip("/").lower()
            if segment == "tpde":
                with _image_lock:
                    folder = _image_folder
                self._serve_next_image_from(folder, "tpde")
            elif segment == "ai":
                with _image_lock:
                    folder = _ai_image_folder
                self._serve_next_image_from(folder, "ai")
            else:
                self._serve_next_image_combined()
        else:
            self._send_json(404, {"error": "Not found", "path": path})

    # ── POST ──────────────────────────────────────────────────────────

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/") or "/"
        body = self._read_body()

        if path == "/api/videos/random":
            self._post_random_video(body)
        elif path == "/api/videos/reset":
            self._post_reset_history(body)
        else:
            self._send_json(404, {"error": "Not found", "path": path})

    # ── GET endpoints ─────────────────────────────────────────────────

    def _serve_config(self):
        with _lock:
            data = _config.copy()
        self._send_json(200, data)

    def _serve_video_list(self):
        videos = _get_cached_videos()
        self._send_json(200, {"videos": videos, "count": len(videos)})

    def _serve_history(self):
        with _lock:
            snapshot = {u: sorted(v) for u, v in _user_history.items()}
        self._send_json(200, {
            "users":      list(snapshot.keys()),
            "user_count": len(snapshot),
            "history":    snapshot,
        })

    def _serve_image_list(self):
        with _image_lock:
            f1, f2 = _image_folder, _ai_image_folder
        imgs1 = _list_images(f1)
        imgs2 = _list_images(f2) if f2 and f2 != f1 else []
        self._send_json(200, {
            "tpde":  {"folder": f1, "count": len(imgs1)},
            "ai":    {"folder": f2, "count": len(imgs2)},
            "total": len(imgs1) + len(imgs2),
        })

    # ── Image serving helpers ─────────────────────────────────────────

    def _claim_one(self, all_images: list[tuple[str, str]]) -> tuple[str, str, str] | None:
        """Atomic-claim one image from list. Returns (folder, filename, tmp_path) or None."""
        for folder, img in all_images:
            src  = os.path.join(folder, img)
            _tmp = src + ".serving"
            try:
                os.rename(src, _tmp)
                return folder, img, _tmp
            except OSError:
                continue
        return None

    def _send_image_file(self, tmp: str, name: str, remaining: int) -> None:
        ext  = os.path.splitext(name)[1].lower()
        mime = {
            ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".png": "image/png",  ".webp": "image/webp",
            ".gif": "image/gif",
        }.get(ext, "image/jpeg")
        try:
            size = os.path.getsize(tmp)
            self.send_response(200)
            self.send_header("Content-Type",        mime)
            self.send_header("Content-Length",      str(size))
            self.send_header("X-Image-Name",        name)
            self.send_header("X-Images-Remaining",  str(remaining))
            self.end_headers()
            with open(tmp, "rb") as f:
                shutil.copyfileobj(f, self.wfile, 65536)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:
            logger.warning(f"[ImageAPI] Error serving {name}: {e}")
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    def _serve_next_image_from(self, folder: str, source: str) -> None:
        """Serve 1 ảnh từ đúng 1 nguồn (tpde hoặc ai)."""
        if not folder:
            self._send_json(503, {"error": f"Chưa cấu hình thư mục ảnh nguồn '{source}'"})
            return
        images = _list_images(folder)
        if not images:
            self._send_json(404, {"error": f"Không còn ảnh trong nguồn '{source}'"})
            return
        random.shuffle(images)
        result = self._claim_one([(folder, img) for img in images])
        if result is None:
            self._send_json(503, {"error": "Tất cả ảnh đang được xử lý, thử lại"})
            return
        _, chosen, tmp = result
        self._send_image_file(tmp, chosen, max(0, len(images) - 1))

    def _serve_next_image_combined(self) -> None:
        """Serve 1 ảnh từ pool gộp cả 2 nguồn (TPDE + AI), shuffle ngẫu nhiên."""
        with _image_lock:
            f1, f2 = _image_folder, _ai_image_folder

        if not f1 and not f2:
            self._send_json(503, {"error": "Chưa cấu hình thư mục ảnh"})
            return

        all_images: list[tuple[str, str]] = []
        if f1:
            all_images += [(f1, img) for img in _list_images(f1)]
        if f2 and f2 != f1:
            all_images += [(f2, img) for img in _list_images(f2)]

        if not all_images:
            self._send_json(404, {"error": "Không còn ảnh trong thư mục"})
            return

        random.shuffle(all_images)
        result = self._claim_one(all_images)
        if result is None:
            self._send_json(503, {"error": "Tất cả ảnh đang được xử lý, thử lại"})
            return
        _, chosen, tmp = result
        self._send_image_file(tmp, chosen, max(0, len(all_images) - 1))

    def _serve_video_file(self, filename: str, extra_headers: dict = None) -> bool:
        with _lock:
            folder = _video_folder
        filepath = os.path.join(folder, filename)

        # Bảo mật: chặn path traversal
        if not folder or not os.path.isfile(filepath) or \
           not os.path.abspath(filepath).startswith(os.path.abspath(folder)):
            self._send_json(404, {"error": f"File not found: {filename}"})
            return False

        size = os.path.getsize(filepath)
        ext  = os.path.splitext(filename)[1].lower()
        mime = {
            ".mp4": "video/mp4", ".mov": "video/quicktime",
            ".avi": "video/x-msvideo", ".mkv": "video/x-matroska",
            ".m4v": "video/mp4", ".3gp": "video/3gpp", ".webm": "video/webm",
        }.get(ext, "application/octet-stream")

        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        safe_name = filename.encode("ascii", errors="ignore").decode("ascii") or "video.mp4"
        quoted_name = urllib.parse.quote(filename, safe="")
        self.send_header(
            "Content-Disposition",
            f"attachment; filename=\"{safe_name}\"; filename*=UTF-8''{quoted_name}",
        )
        self.send_header("X-Video-Name", quoted_name)
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            with open(filepath, "rb") as f:
                shutil.copyfileobj(f, self.wfile, 65536)
            return True
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as e:
            logger.warning(f"[VideoAPI] Client aborted while downloading {filename}: {e}")
            return False
        except Exception as e:
            logger.warning(f"[VideoAPI] Failed while sending {filename}: {e}")
            return False

    # ── POST endpoints ────────────────────────────────────────────────

    def _post_random_video(self, body: dict):
        username = body.get("username", "").strip()
        if not username:
            self._send_json(400, {"error": "Thiếu trường 'username'"})
            return

        # Lấy danh sách video từ cache — không giữ lock khi scan disk
        all_vids = _get_cached_videos()
        if not all_vids:
            self._send_json(404, {"error": "Không có video trong thư mục"})
            return

        # Chỉ lock phần thao tác history (in-memory, rất nhanh)
        was_reset = False
        with _lock:
            used      = _user_history.get(username, set())
            available = [v for v in all_vids if v not in used]

            if not available:
                _user_history[username] = set()
                available = list(all_vids)
                was_reset = True

            chosen = random.choice(available)

        extra = {"X-History-Reset": "true"} if was_reset else {}
        sent_ok = self._serve_video_file(chosen, extra_headers=extra)
        if sent_ok:
            with _lock:
                _user_history.setdefault(username, set()).add(chosen)
            logger.info(
                f"[VideoAPI] random username={username!r} video={chosen!r} "
                f"sent_ok=True reset={was_reset}"
            )
        else:
            logger.warning(
                f"[VideoAPI] random username={username!r} video={chosen!r} "
                f"sent_ok=False reset={was_reset}"
            )

    def _post_reset_history(self, body: dict):
        username = body.get("username", "").strip()
        if not username:
            self._send_json(400, {"error": "Thiếu trường 'username'"})
            return

        with _lock:
            if username.upper() == "ALL":
                _user_history.clear()
                self._send_json(200, {"message": "Đã xóa lịch sử tất cả username"})
            elif username in _user_history:
                del _user_history[username]
                self._send_json(200, {"message": f"Đã reset lịch sử của '{username}'"})
            else:
                self._send_json(200, {"message": f"'{username}' chưa có lịch sử"})

    # ── Helpers ───────────────────────────────────────────────────────

    def _read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", 0))
            raw    = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw)
        except Exception:
            return {}

    def _send_json(self, code: int, data: dict):
        body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


# ══════════════════════════════════════════════════════════════════════
# Worker QThread
# ══════════════════════════════════════════════════════════════════════

class VideoServerWorker(QThread):
    """
    Chạy API server trong QThread riêng, không block UI.
    Class methods push_config / push_folder có thể gọi từ UI thread bất kỳ lúc.
    """
    started_signal = pyqtSignal(str, int)
    stopped_signal = pyqtSignal()
    error_signal   = pyqtSignal(str)

    def __init__(self, folder: str, port: int = 8765) -> None:
        super().__init__()
        self.port    = port
        self._server: HTTPServer | None = None
        VideoServerWorker.push_folder(folder)

    @classmethod
    def push_config(cls, config: dict) -> None:
        global _config
        with _lock:
            _config = config.copy()

    @classmethod
    def push_folder(cls, folder: str) -> None:
        global _video_folder, _video_dirty
        with _lock:
            _video_folder = folder
            _video_dirty  = True   # invalidate cache

    @classmethod
    def push_image_folder(cls, folder: str) -> None:
        global _image_folder
        with _image_lock:
            _image_folder = folder

    @classmethod
    def push_ai_image_folder(cls, folder: str) -> None:
        global _ai_image_folder
        with _image_lock:
            _ai_image_folder = folder

    def run(self) -> None:
        try:
            self._server = _ThreadingHTTPServer(("0.0.0.0", self.port), _TikTokHandler)
            self.started_signal.emit(get_local_ip(), self.port)
            self._server.serve_forever()
        except OSError as e:
            self.error_signal.emit(f"Không thể khởi động server port {self.port}: {e}")
        except Exception as e:
            self.error_signal.emit(str(e))
        finally:
            self.stopped_signal.emit()

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server = None
