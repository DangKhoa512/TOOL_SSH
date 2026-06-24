"""
image_downloader.py - Tải ảnh từ thispersondoesnotexist.com
Mỗi request trả về 1 khuôn mặt AI ngẫu nhiên, dedup MD5 không trùng.
"""
from __future__ import annotations

import hashlib
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.utils import parsedate_to_datetime

from PyQt6.QtCore import QThread, pyqtSignal

_BASE_URL = "https://thispersondoesnotexist.com/"
_IMAGE_URL = f"{_BASE_URL}random-person.jpeg"
_WORKERS = 4
_MAX_WORKERS = 15
_REQUEST_DELAY = (1.2, 3.5)
_BLOCK_BACKOFF = (60, 180)
_UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) "
    "Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/17.4 Safari/605.1.15",
]

try:
    import requests as _requests
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    _HAS_REQUESTS = True
except ImportError:
    _HAS_REQUESTS = False


# ── Proxy helpers ──────────────────────────────────────────────────────

def _parse_proxy(line: str) -> str:
    """Chuyển đổi nhiều format proxy thành URL chuẩn.

    Hỗ trợ:
      host:port                  → http://host:port
      host:port:user:pass        → http://user:pass@host:port
      http://user:pass@host:port → giữ nguyên
      socks5://host:port         → giữ nguyên
    """
    p = line.strip()
    if not p or p.startswith("#"):
        return ""
    if "://" in p:
        return p
    parts = p.split(":")
    if len(parts) == 2:
        return f"http://{parts[0]}:{parts[1]}"
    if len(parts) >= 4:
        host, port, user, pw = parts[0], parts[1], parts[2], ":".join(parts[3:])
        return f"http://{user}:{pw}@{host}:{port}"
    return f"http://{p}"


def _parse_proxy_list(raw: str) -> list[str]:
    """Phân tích danh sách proxy từ chuỗi nhiều dòng."""
    result = []
    for line in raw.splitlines():
        url = _parse_proxy(line)
        if url:
            result.append(url)
    return result


class _ProxyRotator:
    """Xoay vòng proxy, tự động blacklist khi fail."""

    def __init__(self, proxies: list[str]) -> None:
        self._proxies = list(proxies)
        self._dead: set[str] = set()
        self._idx  = 0
        self._lock = threading.Lock()

    @property
    def total(self) -> int:
        return len(self._proxies)

    @property
    def live_count(self) -> int:
        with self._lock:
            return len(self._proxies) - len(self._dead)

    def get(self) -> str | None:
        """Trả về proxy tiếp theo (round-robin), None nếu hết proxy sống."""
        with self._lock:
            live = [p for p in self._proxies if p not in self._dead]
            if not live:
                return None
            proxy = live[self._idx % len(live)]
            self._idx += 1
            return proxy

    def mark_dead(self, proxy: str) -> None:
        """Blacklist 1 proxy vì kết nối lỗi."""
        with self._lock:
            self._dead.add(proxy)


# ── Worker ─────────────────────────────────────────────────────────────

class ImageDownloadWorker(QThread):
    """Tải N ảnh từ thispersondoesnotexist.com, dedup MD5 đảm bảo không trùng."""

    progress_signal = pyqtSignal(int, int)
    log_signal      = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str)

    def __init__(
        self,
        folder:      str,
        count:       int,
        max_workers: int        = _WORKERS,
        filter_age:  bool       = False,
        min_age:     int        = 18,
        max_age:     int        = 35,
        proxy_url:   str        = "",     # single proxy (legacy)
        proxy_list:  list[str]  = [],     # multi-proxy list (raw lines)
        **_kwargs,
    ) -> None:
        super().__init__()
        self.folder      = folder
        self.count       = count
        self.max_workers = max(1, min(_MAX_WORKERS, max_workers))
        self.filter_age  = filter_age
        self.min_age     = min_age
        self.max_age     = max_age

        # Xây dựng rotator từ list; fallback về single proxy_url
        parsed = _parse_proxy_list("\n".join(proxy_list)) if proxy_list else []
        if not parsed and proxy_url.strip():
            parsed = [_parse_proxy(proxy_url)]
        self._rotator: _ProxyRotator | None = _ProxyRotator(parsed) if parsed else None

        self._stop        = False
        self._seen_hashes: set[str] = set()
        self._hash_lock   = threading.Lock()
        self._pause_lock   = threading.Lock()
        self._blocked_until = 0.0
        self._local       = threading.local()   # per-thread session cache

    def stop(self) -> None:
        self._stop = True

    # ── Session per (thread, proxy_url) ──────────────────────────────

    def _get_session(self, proxy_url: str | None) -> "_requests.Session":
        if not hasattr(self._local, "sessions"):
            self._local.sessions: dict[str, "_requests.Session"] = {}
        key = proxy_url or ""
        if key not in self._local.sessions:
            sess = _requests.Session()
            sess.headers.update({
                "User-Agent":      random.choice(_UA_POOL),
                "Accept":          "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
                "Cache-Control":   "no-cache",
                "Pragma":          "no-cache",
                "Referer":         _BASE_URL,
            })
            if proxy_url:
                sess.proxies = {"http": proxy_url, "https": proxy_url}
            sess.verify = False
            self._local.sessions[key] = sess
        return self._local.sessions[key]

    def _sleep_responsive(self, seconds: float) -> None:
        """Sleep in small chunks so Stop reacts quickly."""
        end_at = time.monotonic() + max(0.0, seconds)
        while not self._stop:
            left = end_at - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.5, left))

    def _respect_global_pause(self) -> None:
        while not self._stop:
            with self._pause_lock:
                wait = self._blocked_until - time.monotonic()
            if wait <= 0:
                return
            self._sleep_responsive(wait)

    @staticmethod
    def _retry_after_seconds(value: str) -> float | None:
        value = (value or "").strip()
        if not value:
            return None
        if value.isdigit():
            return float(value)
        try:
            target = parsedate_to_datetime(value)
            return max(0.0, target.timestamp() - time.time())
        except Exception:
            return None

    def _pause_after_block(self, resp=None) -> None:
        retry_after = None
        if resp is not None:
            retry_after = self._retry_after_seconds(
                resp.headers.get("Retry-After", "")
            )
        seconds = retry_after or random.uniform(*_BLOCK_BACKOFF)
        seconds = max(15.0, min(600.0, seconds))
        with self._pause_lock:
            until = time.monotonic() + seconds
            if until > self._blocked_until:
                self._blocked_until = until
        self.log_signal.emit(
            f"⏳ thispersondoesnotexist đang giới hạn request "
            f"({getattr(resp, 'status_code', 'blocked')}) — nghỉ {int(seconds)}s"
        )

    # ── Age filter ────────────────────────────────────────────────────

    def _check_age(self, data: bytes) -> bool:
        if not self.filter_age:
            return True
        from core.age_filter import estimate_age, is_ready
        if not is_ready():
            return True
        age = estimate_age(data)
        if age is None:
            return True
        return self.min_age <= age <= self.max_age

    # ── Download (requests) ───────────────────────────────────────────

    def _download_one_requests(self, idx: int) -> tuple[bool, str]:
        for attempt in range(15):
            if self._stop:
                return False, "cancelled"
            self._respect_global_pause()
            self._sleep_responsive(random.uniform(*_REQUEST_DELAY))

            proxy_url = self._rotator.get() if self._rotator else None

            try:
                url  = f"{_IMAGE_URL}?t={time.time()}"
                sess = self._get_session(proxy_url)
                resp = sess.get(url, timeout=8, allow_redirects=True)
                if resp.status_code in (403, 429):
                    self._pause_after_block(resp)
                    continue
                if resp.status_code >= 500:
                    self._sleep_responsive(min(20.0, 2.0 + attempt * 1.5))
                    continue
                ct   = resp.headers.get("Content-Type", "")
                data = resp.content
                if resp.status_code != 200 or "image" not in ct or len(data) < 5_000:
                    self._sleep_responsive(1.0 + attempt * 0.3)
                    continue
            except Exception:
                # Kết nối lỗi → blacklist proxy này, thử proxy khác
                if proxy_url and self._rotator:
                    self._rotator.mark_dead(proxy_url)
                self._sleep_responsive(1.0 + attempt * 0.5)
                continue

            # MD5 dedup
            md5 = hashlib.md5(data).hexdigest()
            with self._hash_lock:
                if md5 in self._seen_hashes:
                    continue
                self._seen_hashes.add(md5)

            if not self._check_age(data):
                continue

            ts       = int(time.time() * 1_000)
            filename = f"avt_{ts}_{idx:05d}.jpg"
            with open(os.path.join(self.folder, filename), "wb") as f:
                f.write(data)
            return True, filename

        return False, f"Thất bại sau nhiều lần thử (idx={idx})"

    # ── Download (urllib fallback) ────────────────────────────────────

    def _download_one_urllib(self, idx: int) -> tuple[bool, str]:
        import ssl
        import urllib.error
        import urllib.request

        def _ssl_ctx():
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode    = ssl.CERT_NONE
            return ctx

        for attempt in range(10):
            if self._stop:
                return False, "cancelled"
            self._respect_global_pause()
            self._sleep_responsive(random.uniform(*_REQUEST_DELAY))
            try:
                url = f"{_IMAGE_URL}?t={time.time()}"
                req = urllib.request.Request(url, headers={
                    "User-Agent":      random.choice(_UA_POOL),
                    "Accept":          "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                    "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
                    "Cache-Control":   "no-cache",
                    "Pragma":          "no-cache",
                    "Referer":         _BASE_URL,
                })
                with urllib.request.urlopen(req, timeout=8, context=_ssl_ctx()) as r:
                    ct   = r.headers.get("Content-Type", "")
                    data = r.read()
                if "image" not in ct or len(data) < 5_000:
                    self._sleep_responsive(1.0 + attempt * 0.3)
                    continue
            except urllib.error.HTTPError as e:
                if e.code in (403, 429):
                    self._pause_after_block(e)
                else:
                    self._sleep_responsive(1.0 + attempt * 0.5)
                continue
            except Exception:
                self._sleep_responsive(1.0 + attempt * 0.5)
                continue

            md5 = hashlib.md5(data).hexdigest()
            with self._hash_lock:
                if md5 in self._seen_hashes:
                    continue
                self._seen_hashes.add(md5)

            if not self._check_age(data):
                continue

            ts       = int(time.time() * 1_000)
            filename = f"avt_{ts}_{idx:05d}.jpg"
            with open(os.path.join(self.folder, filename), "wb") as f:
                f.write(data)
            return True, filename

        return False, f"Thất bại sau 10 lần thử (idx={idx})"

    def _download_one(self, idx: int) -> tuple[bool, str]:
        if _HAS_REQUESTS:
            return self._download_one_requests(idx)
        return self._download_one_urllib(idx)

    # ── Run ───────────────────────────────────────────────────────────

    def run(self) -> None:
        os.makedirs(self.folder, exist_ok=True)
        if self.filter_age:
            from core.age_filter import load_models, is_ready
            if not is_ready():
                load_models(log_fn=self.log_signal.emit)
            if not is_ready():
                self.log_signal.emit("⚠ Model lọc tuổi chưa sẵn sàng — bỏ qua lọc tuổi lần này")

        if self._rotator:
            proxy_info = f" | {self._rotator.total} proxies"
        else:
            proxy_info = ""
        backend = "requests" if _HAS_REQUESTS else "urllib"
        self.log_signal.emit(
            f"⬇ Bắt đầu tải {self.count} ảnh | {self.max_workers} workers"
            f" | {backend}{proxy_info} | delay {_REQUEST_DELAY[0]}–{_REQUEST_DELAY[1]}s"
        )
        done = errors = 0

        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            futures = {pool.submit(self._download_one, i): i for i in range(self.count)}
            for future in as_completed(futures):
                if self._stop:
                    break
                ok, msg = future.result()
                if ok:
                    done += 1
                else:
                    errors += 1
                    if "cancelled" not in msg:
                        self.log_signal.emit(f"⚠ {msg}")
                self.progress_signal.emit(done + errors, self.count)

        # Báo cáo proxy chết nếu có
        if self._rotator:
            dead = self._rotator.total - self._rotator.live_count
            if dead:
                self.log_signal.emit(f"⚠ {dead}/{self._rotator.total} proxy bị loại do lỗi kết nối")

        suffix = f" ({errors} lỗi)" if errors else ""
        self.finished_signal.emit(
            errors == 0,
            f"Tải xong {done}/{self.count} ảnh{suffix}",
        )
