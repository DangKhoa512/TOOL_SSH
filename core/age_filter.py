"""
age_filter.py — Lọc ảnh theo độ tuổi ước tính bằng OpenCV DNN
Face detection: Haar Cascade (có sẵn trong opencv, không cần tải)
Age model: GoogLeNet Caffe (~27MB, tải 1 lần)
Cache tại: %USERPROFILE%\\.cache\\tool_ssh_models\\
"""
from __future__ import annotations

import os
import ssl
import subprocess
import sys
import threading
import urllib.request
from typing import Callable, Optional

from PyQt6.QtCore import QThread, pyqtSignal

# ── Cấu hình ──────────────────────────────────────────────────────────
_MODEL_DIR = os.path.join(os.path.expanduser("~"), ".cache", "tool_ssh_models")
_UA        = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

# URLs đã verify hoạt động (2026-06-11)
# prototxt: spmallick/learnopencv/AgeGender/ (không có /models/ subfolder)
# caffemodel: GilLevi original repo (~45MB, raw, không LFS)
_FILES: dict[str, list[str]] = {
    "age_deploy.prototxt": [
        "https://raw.githubusercontent.com/spmallick/learnopencv/master/AgeGender/age_deploy.prototxt",
    ],
    "age_net.caffemodel": [
        "https://raw.githubusercontent.com/GilLevi/AgeGenderDeepLearning/master/models/age_net.caffemodel",
    ],
}

# 8 nhóm tuổi của model Caffe; midpoint dùng tính weighted average
_AGE_MIDPOINTS = [1, 5, 10, 17, 28, 40, 50, 70]
_MEAN_VALUES   = (78.4263377603, 87.7689143744, 114.895847746)

# Singleton (load vào RAM 1 lần)
_age_net   = None
_load_lock = threading.Lock()


# ── Helpers ────────────────────────────────────────────────────────────

def cv2_available() -> bool:
    try:
        import cv2  # noqa: F401
        return True
    except ImportError:
        return False


def install_cv2(log_fn: Optional[Callable[[str], None]] = None) -> bool:
    """Tự động cài opencv-python qua pip."""
    if log_fn:
        log_fn("📦 Đang cài opencv-python (lần đầu dùng)...")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "opencv-python", "--quiet"],
            capture_output=True, text=True, timeout=180,
        )
        if result.returncode == 0:
            if log_fn:
                log_fn("✅ Cài opencv-python thành công")
            return True
        if log_fn:
            log_fn(f"❌ Lỗi cài opencv-python: {result.stderr.strip()[:200]}")
        return False
    except Exception as e:
        if log_fn:
            log_fn(f"❌ Không thể chạy pip: {e}")
        return False


def models_cached() -> bool:
    return all(
        os.path.exists(os.path.join(_MODEL_DIR, f)) and
        os.path.getsize(os.path.join(_MODEL_DIR, f)) > 500
        for f in _FILES
    )


def _ssl_ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode    = ssl.CERT_NONE
    return ctx


# ── Download ───────────────────────────────────────────────────────────

def _download_file(url: str, dest: str) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    tmp = dest + ".tmp"
    try:
        with urllib.request.urlopen(req, timeout=180, context=_ssl_ctx()) as r, \
             open(tmp, "wb") as f:
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                f.write(chunk)
        size = os.path.getsize(tmp)
        if size < 500:   # LFS pointer file chỉ ~130 bytes → bỏ
            os.remove(tmp)
            return False
        os.replace(tmp, dest)
        return True
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def download_models(log_fn: Optional[Callable[[str], None]] = None) -> bool:
    """Tải age model về cache (~27 MB). Trả True nếu thành công."""
    os.makedirs(_MODEL_DIR, exist_ok=True)
    for name, urls in _FILES.items():
        dest = os.path.join(_MODEL_DIR, name)
        if os.path.exists(dest) and os.path.getsize(dest) > 500:
            continue
        if log_fn:
            log_fn(f"⬇ Đang tải {name}...")
        ok = False
        for url in urls:
            ok = _download_file(url, dest)
            if ok:
                break
            if log_fn:
                log_fn(f"   ⚠ URL thất bại, thử nguồn khác...")
        if ok:
            if log_fn:
                log_fn(f"   ✓ {name} ({os.path.getsize(dest)//1024} KB)")
        else:
            if log_fn:
                log_fn(f"❌ Lỗi tải {name}: hết tất cả URL")
            return False
    return True


def load_models(log_fn: Optional[Callable[[str], None]] = None) -> bool:
    """Nạp age model vào RAM. Trả True nếu sẵn sàng."""
    global _age_net
    with _load_lock:
        if _age_net is not None:
            return True
        if not cv2_available():
            if log_fn:
                log_fn("⚠ Thiếu opencv-python")
            return False
        if not models_cached():
            if log_fn:
                log_fn("⚠ Model chưa tải xong")
            return False
        import cv2
        try:
            _age_net = cv2.dnn.readNetFromCaffe(
                os.path.join(_MODEL_DIR, "age_deploy.prototxt"),
                os.path.join(_MODEL_DIR, "age_net.caffemodel"),
            )
            if log_fn:
                log_fn("✅ Model lọc tuổi đã sẵn sàng")
            return True
        except Exception as e:
            if log_fn:
                log_fn(f"❌ Lỗi load model: {e}")
            return False


def is_ready() -> bool:
    return _age_net is not None


# ── Age estimation ─────────────────────────────────────────────────────

def estimate_age(img_bytes: bytes) -> Optional[float]:
    """
    Ước tính tuổi từ raw image bytes.
    Dùng Haar Cascade (có sẵn trong OpenCV) để detect mặt.
    Trả weighted-average age (float), hoặc None nếu không tìm thấy mặt.
    """
    if not is_ready():
        return None
    try:
        import cv2
        import numpy as np

        nparr = np.frombuffer(img_bytes, np.uint8)
        img   = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return None

        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

        # Haar Cascade — có sẵn trong cv2, không cần tải thêm
        cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        face_cascade = cv2.CascadeClassifier(cascade_path)
        faces = face_cascade.detectMultiScale(
            gray, scaleFactor=1.1, minNeighbors=5, minSize=(60, 60)
        )

        if len(faces) == 0:
            return None  # không phát hiện mặt → giữ ảnh (safe fallback)

        # Lấy khuôn mặt lớn nhất
        x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
        pad = 15
        h_img, w_img = img.shape[:2]
        x1 = max(0, x - pad);  y1 = max(0, y - pad)
        x2 = min(w_img, x + w + pad);  y2 = min(h_img, y + h + pad)
        face = img[y1:y2, x1:x2]
        if face.size == 0:
            return None

        # Age estimation
        blob = cv2.dnn.blobFromImage(face, 1.0, (227, 227), _MEAN_VALUES, swapRB=False)
        _age_net.setInput(blob)
        preds = _age_net.forward()[0].tolist()

        # Softmax → weighted average
        mx    = max(preds)
        exps  = [2.71828 ** (v - mx) for v in preds]
        total = sum(exps)
        probs = [e / total for e in exps]
        return sum(m * p for m, p in zip(_AGE_MIDPOINTS, probs))

    except Exception:
        return None


# ── QThread worker ─────────────────────────────────────────────────────

class AgeModelWorker(QThread):
    """Cài opencv (nếu cần) + tải + load age model trong background."""

    log_signal      = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str)

    def run(self) -> None:
        # Bước 0: tự cài opencv-python nếu chưa có
        if not cv2_available():
            if not install_cv2(log_fn=self.log_signal.emit):
                self.finished_signal.emit(False, "❌ Không cài được opencv-python")
                return
            if not cv2_available():
                self.finished_signal.emit(False, "❌ opencv-python đã cài nhưng import lỗi — khởi động lại app")
                return

        # Bước 1: tải age model files (~27 MB)
        if not download_models(log_fn=self.log_signal.emit):
            self.finished_signal.emit(False, "❌ Lỗi tải model — kiểm tra kết nối mạng")
            return

        # Bước 2: load vào RAM
        if load_models(log_fn=self.log_signal.emit):
            self.finished_signal.emit(True, "✅ Model lọc tuổi sẵn sàng")
        else:
            self.finished_signal.emit(False, "❌ Lỗi khởi động model")
