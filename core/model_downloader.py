"""
model_downloader.py - Tải model cho Stable Diffusion WebUI / Forge
HuggingFace (public, không cần auth) + CivitAI (cần API key cho một số model)
"""
from __future__ import annotations

import os
import ssl
import urllib.error
import urllib.request
from typing import Optional

from PyQt6.QtCore import QThread, pyqtSignal

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


# ── Model catalog ─────────────────────────────────────────────────────

MODELS: list[dict] = [
    {
        "id":          "realistic_vision",
        "name":        "Realistic Vision V5.1",
        "desc":        "Tốt nhất cho portrait tự nhiên, selfie, headshot",
        "size_mb":     2059,
        "filename":    "Realistic_Vision_V5.1.safetensors",
        "subfolder":   "models/Stable-diffusion",
        "hf_url":      (
            "https://huggingface.co/SG161222/Realistic_Vision_V5.1_noVAE"
            "/resolve/main/Realistic_Vision_V5.1_fp16-no-ema.safetensors"
        ),
        "civitai_vid": 130072,
        "default_on":  True,
    },
    {
        "id":          "epicrealism",
        "name":        "epiCRealism NaturalSin",
        "desc":        "Khuôn mặt Châu Á rất tự nhiên, da đẹp mịn",
        "size_mb":     2058,
        "filename":    "epiCRealism_naturalSin.safetensors",
        "subfolder":   "models/Stable-diffusion",
        "hf_url":      None,
        "civitai_vid": 143906,
        "default_on":  True,
    },
    {
        "id":          "chilloutmix",
        "name":        "ChilloutMix",
        "desc":        "Rất phổ biến, Asian / K-pop portrait đẹp",
        "size_mb":     1908,
        "filename":    "chilloutmix.safetensors",
        "subfolder":   "models/Stable-diffusion",
        "hf_url":      None,
        "civitai_vid": 11745,
        "default_on":  False,
    },
    {
        "id":          "dreamshaper",
        "name":        "DreamShaper 8",
        "desc":        "Linh hoạt, portrait + artistic style",
        "size_mb":     2082,
        "filename":    "dreamshaper_8.safetensors",
        "subfolder":   "models/Stable-diffusion",
        "hf_url":      None,
        "civitai_vid": 128713,
        "default_on":  False,
    },
    {
        "id":          "cyberrealistic",
        "name":        "CyberRealistic V4.2",
        "desc":        "Cực kỳ chân thực, tốt cho Asian portraits",
        "size_mb":     2032,
        "filename":    "cyberrealistic_v42.safetensors",
        "subfolder":   "models/Stable-diffusion",
        "hf_url":      None,
        "civitai_vid": 273102,
        "default_on":  False,
    },
    {
        "id":          "vae",
        "name":        "VAE ft-mse-840000",
        "desc":        "Cải thiện màu sắc & chi tiết — Khuyên dùng",
        "size_mb":     335,
        "filename":    "vae-ft-mse-840000.safetensors",
        "subfolder":   "models/VAE",
        "hf_url":      (
            "https://huggingface.co/stabilityai/sd-vae-ft-mse-original"
            "/resolve/main/vae-ft-mse-840000-ema-pruned.safetensors"
        ),
        "civitai_vid": None,
        "default_on":  True,
    },
]


# ── Helpers ───────────────────────────────────────────────────────────

def _ssl_ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode    = ssl.CERT_NONE
    return ctx


def get_model_path(sd_path: str, model: dict) -> str:
    sub = model["subfolder"].replace("/", os.sep)
    return os.path.join(sd_path, sub, model["filename"])


def is_installed(sd_path: str, model: dict) -> bool:
    return os.path.isfile(get_model_path(sd_path, model))


def _make_url(model: dict, civitai_key: str = "") -> Optional[str]:
    if model.get("hf_url"):
        return model["hf_url"]
    vid = model.get("civitai_vid")
    if vid:
        url = f"https://civitai.com/api/download/models/{vid}"
        if civitai_key:
            url += f"?token={civitai_key}"
        return url
    return None


def _safe_remove(path: str) -> None:
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def auto_detect_sd_path() -> Optional[str]:
    """Quét các thư mục phổ biến để tìm SD WebUI."""
    markers = {"webui.bat", "launch.py", "webui.py", "webui-user.bat"}
    drives  = ["C:", "D:", "E:", "F:", "G:"]
    subdirs = [
        "stable-diffusion-webui",
        "stable-diffusion-webui-forge",
        "sd-webui-forge",
        "sd-forge",
        "forge",
        "StableDiffusion",
        "sd",
        r"AI\stable-diffusion-webui",
        r"AI\forge",
    ]

    candidates: list[str] = []
    for drive in drives:
        for sub in subdirs:
            candidates.append(os.path.join(drive, os.sep, sub))

    home = os.path.expanduser("~")
    for sub in subdirs:
        for base in [home, os.path.join(home, "Desktop"),
                     os.path.join(home, "Documents"),
                     os.path.join(home, "Downloads")]:
            candidates.append(os.path.join(base, sub))

    for path in candidates:
        if not os.path.isdir(path):
            continue
        try:
            files = set(os.listdir(path))
        except PermissionError:
            continue
        if files & markers:
            return path
    return None


# ── Worker ────────────────────────────────────────────────────────────

class ModelDownloadWorker(QThread):
    """Tải từng model file tuần tự vào đúng thư mục SD WebUI."""

    progress_signal   = pyqtSignal(str, int, int)  # model_name, bytes_done, bytes_total
    log_signal        = pyqtSignal(str)
    model_done_signal = pyqtSignal(str, bool)       # model_id, success
    finished_signal   = pyqtSignal()

    def __init__(
        self,
        sd_path:     str,
        model_ids:   list[str],
        civitai_key: str = "",
    ) -> None:
        super().__init__()
        self.sd_path     = sd_path
        self.model_ids   = list(model_ids)
        self.civitai_key = civitai_key
        self._stop       = False
        self._map        = {m["id"]: m for m in MODELS}

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        for mid in self.model_ids:
            if self._stop:
                break
            m = self._map.get(mid)
            if not m:
                continue

            dest = get_model_path(self.sd_path, m)

            if is_installed(self.sd_path, m):
                self.log_signal.emit(f"✅ {m['name']}: đã có sẵn — bỏ qua")
                self.model_done_signal.emit(mid, True)
                continue

            url = _make_url(m, self.civitai_key)
            if not url:
                self.log_signal.emit(
                    f"🔑 {m['name']}: cần CivitAI API key\n"
                    "   → civitai.com → Account Settings → API Keys"
                )
                self.model_done_signal.emit(mid, False)
                continue

            os.makedirs(os.path.dirname(dest), exist_ok=True)
            part = dest + ".part"

            mb = m["size_mb"]
            self.log_signal.emit(f"⬇ Tải: {m['name']}  ({mb:,} MB)...")

            try:
                self._dl(m["name"], url, part)
                if self._stop:
                    self.log_signal.emit(f"⏸ {m['name']}: dừng giữa chừng")
                    self.model_done_signal.emit(mid, False)
                    _safe_remove(part)
                else:
                    os.rename(part, dest)
                    sz = os.path.getsize(dest) // (1024 * 1024)
                    self.log_signal.emit(f"✅ {m['name']}: xong ({sz} MB) → {dest}")
                    self.model_done_signal.emit(mid, True)

            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    self.log_signal.emit(
                        f"🔑 {m['name']}: yêu cầu đăng nhập (HTTP {e.code})\n"
                        "   → Nhập CivitAI API Key rồi thử lại\n"
                        "   → Hoặc tải thủ công tại civitai.com"
                    )
                else:
                    self.log_signal.emit(f"❌ {m['name']}: HTTP {e.code} {e.reason}")
                self.model_done_signal.emit(mid, False)
                _safe_remove(part)

            except Exception as e:
                self.log_signal.emit(f"❌ {m['name']}: {e}")
                self.model_done_signal.emit(mid, False)
                _safe_remove(part)

        self.finished_signal.emit()

    def _dl(self, name: str, url: str, dest: str) -> None:
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=60, context=_ssl_ctx()) as r:
            total = int(r.headers.get("Content-Length", 0))
            done  = 0
            with open(dest, "wb") as f:
                while not self._stop:
                    chunk = r.read(131_072)   # 128 KB chunks
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    self.progress_signal.emit(name, done, total)
