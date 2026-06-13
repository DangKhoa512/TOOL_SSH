"""
ai_generator.py - Tạo ảnh AI hàng loạt qua Stable Diffusion WebUI / Forge API
Kết nối local: http://localhost:7860  (bật với flag --api)
Hỗ trợ: AUTOMATIC1111 WebUI, SD WebUI Forge (cùng API endpoint)
"""
from __future__ import annotations

import base64
import json
import os
import random
import time
import urllib.parse
import urllib.request
from typing import Optional

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

from PyQt6.QtCore import QThread, pyqtSignal

# ── Random attribute pools ────────────────────────────────────────────

_AGES_MALE = [
    "18 year old man", "20 year old man", "22 year old man", "24 year old man",
    "26 year old man", "28 year old man", "30 year old man", "32 year old man",
    "35 year old man",
]
_AGES_FEMALE = [
    "18 year old woman", "20 year old woman", "22 year old woman", "24 year old woman",
    "26 year old woman", "28 year old woman", "30 year old woman", "32 year old woman",
    "35 year old woman",
]
_AGES_ANY = _AGES_MALE + _AGES_FEMALE

_HAIR = [
    "short hair", "long hair", "medium length hair", "wavy hair",
    "straight hair", "curly hair", "bob haircut", "ponytail",
    "side parted hair", "layered hair", "messy bun", "slicked back hair",
    "undercut hair", "shoulder length hair",
]

_GLASSES = [
    "no glasses", "no glasses", "no glasses", "no glasses",  # weighted no glasses
    "glasses", "thin frame glasses", "rimless glasses",
]

_EXPRESSION = [
    "natural smile", "slight smile", "happy smile", "natural expression",
    "confident look", "friendly smile", "relaxed expression",
    "cheerful", "calm expression", "soft smile", "bright smile",
]

_LIGHTING = [
    "natural lighting", "soft diffused light", "golden hour light",
    "studio lighting", "window light", "outdoor sunlight",
    "warm ambient light", "professional lighting", "cinematic lighting",
]

_CLOTHES_MALE = [
    "casual t-shirt", "polo shirt", "hoodie", "simple shirt",
    "formal shirt", "business casual shirt", "denim jacket",
    "white shirt", "striped shirt", "plain sweater",
]
_CLOTHES_FEMALE = [
    "casual blouse", "simple top", "white blouse", "floral blouse",
    "casual t-shirt", "cozy sweater", "formal shirt", "summer dress",
    "knit top", "elegant blouse",
]
_CLOTHES_ANY = _CLOTHES_MALE + _CLOTHES_FEMALE

_BACKGROUND = [
    "blurred background", "soft bokeh background", "simple background",
    "blurred indoor background", "blurred outdoor background",
    "blurred city background", "blurred nature background",
    "white background", "neutral background",
]

_CAMERA = [
    "portrait lens shot", "professional headshot",
    "close up portrait", "shoulder up portrait",
    "face portrait", "natural candid portrait",
    "three quarter view portrait", "slight angle portrait",
    "front facing portrait", "editorial portrait",
    "lifestyle portrait", "environmental portrait",
]

_SKIN = [
    "fair skin", "natural skin tone", "tan skin", "olive complexion",
    "warm skin tone",
]

_HAIR_COLOR = [
    "black hair", "black hair", "black hair",   # weighted: Asian is mostly black
    "dark brown hair", "soft brown hair", "chestnut hair",
    "dark hair", "jet black hair", "deep brown hair",
    "highlighted hair", "dark hair with highlights",
]

_ACCESSORIES = [
    "no accessories", "no accessories",          # weighted: cleaner look
    "small stud earrings", "delicate earrings",
    "simple necklace", "minimal jewelry",
    "natural makeup", "light makeup", "no makeup",
    "subtle eye makeup", "gloss lips",
]

_QUALITY_SUFFIX = [
    "sharp focus, ultra detailed, high resolution, 8k",
    "sharp focus, detailed, 4k, high quality",
    "ultra sharp, high resolution, professional photo",
    "detailed face, crisp focus, high quality photo",
    "photorealistic, sharp, high detail, natural colors",
]


# ── Presets ───────────────────────────────────────────────────────────

PRESETS: dict[str, dict] = {
    "vn_portrait": {
        "label":    "🇻🇳 Chân Dung Việt Nam",
        "base_pos": "Vietnamese person portrait photo, real human, photorealistic, high quality",
        "base_neg": "ugly, blurry, deformed, watermark, text, logo, cartoon, anime, 3d render, painting, drawing, mutated, extra limbs, bad anatomy",
        "gender":   "any",
    },
    "vn_man": {
        "label":    "🇻🇳 Nam Trẻ Việt Nam",
        "base_pos": "Vietnamese young man portrait photo, real human, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime, female, woman, girl",
        "gender":   "male",
    },
    "vn_woman": {
        "label":    "🇻🇳 Nữ Trẻ Việt Nam",
        "base_pos": "Vietnamese young woman portrait photo, real human, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime, male, man, boy",
        "gender":   "female",
    },
    "asian_any": {
        "label":    "🌏 Châu Á Tổng Hợp",
        "base_pos": "Asian portrait photo, social media avatar, real human, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime, western",
        "gender":   "any",
    },
    "korean": {
        "label":    "🇰🇷 Hàn Quốc / K-beauty",
        "base_pos": "Korean person portrait photo, k-beauty style, flawless skin, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime, imperfect skin",
        "gender":   "any",
    },
    "korean_woman": {
        "label":    "🇰🇷 Nữ Hàn Quốc / Idol",
        "base_pos": "Korean woman portrait photo, k-pop idol style, beautiful, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime, male",
        "gender":   "female",
    },
    "chinese": {
        "label":    "🇨🇳 Trung Quốc",
        "base_pos": "Chinese person portrait photo, real human, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime",
        "gender":   "any",
    },
    "japanese": {
        "label":    "🇯🇵 Nhật Bản",
        "base_pos": "Japanese person portrait photo, real human, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime",
        "gender":   "any",
    },
    "professional": {
        "label":    "💼 Ảnh Thẻ Công Sở",
        "base_pos": "professional headshot, business portrait, LinkedIn photo, formal, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime, casual, messy background",
        "gender":   "any",
    },
    "student": {
        "label":    "🎓 Học Sinh / Sinh Viên",
        "base_pos": "young student portrait photo, university student, fresh face, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime, old, professional suit",
        "gender":   "any",
    },
    "selfie": {
        "label":    "📱 Selfie Tự Nhiên",
        "base_pos": "selfie portrait photo, casual natural photo, social media, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime, professional studio light",
        "gender":   "any",
    },
    "outdoor": {
        "label":    "🌿 Ngoài Trời / Thiên Nhiên",
        "base_pos": "outdoor portrait photo, nature background, lifestyle, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime, indoor",
        "gender":   "any",
    },
    "street": {
        "label":    "🌃 Đường Phố / Urban",
        "base_pos": "urban street portrait photo, city background, modern lifestyle, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime, rural",
        "gender":   "any",
    },
    "sporty": {
        "label":    "💪 Năng Động / Thể Thao",
        "base_pos": "sporty athletic portrait photo, active wear, energetic, photorealistic",
        "base_neg": "ugly, blurry, deformed, watermark, text, cartoon, anime, formal suit",
        "gender":   "any",
    },
}

PRESET_LABELS: dict[str, str] = {k: v["label"] for k, v in PRESETS.items()}

# ── Samplers & Sizes ──────────────────────────────────────────────────

SAMPLERS = [
    "DPM++ 2M Karras",
    "DPM++ SDE Karras",
    "DPM++ 2S a Karras",
    "Euler a",
    "Euler",
    "DDIM",
    "UniPC",
    "LMS Karras",
]

SIZES: dict[str, tuple[int, int]] = {
    "512×512":   (512, 512),
    "512×768":   (512, 768),   # portrait
    "768×512":   (768, 512),   # landscape
    "512×640":   (512, 640),   # portrait 4:5
    "640×640":   (640, 640),
    "768×768":   (768, 768),
    "896×1152":  (896, 1152),  # SDXL portrait
    "1024×1024": (1024, 1024), # SDXL square
}


# ── Prompt builder ────────────────────────────────────────────────────

def build_prompt(
    preset_key:          str  = "vn_portrait",
    random_age:          bool = True,
    random_hair:         bool = True,
    random_hair_color:   bool = True,
    random_glasses:      bool = True,
    random_expr:         bool = True,
    random_clothes:      bool = True,
    random_light:        bool = True,
    random_bg:           bool = True,
    random_skin:         bool = True,
    random_accessories:  bool = False,
    random_preset:       bool = False,
) -> tuple[str, str]:
    """Return (positive_prompt, negative_prompt) với các biến thể ngẫu nhiên.

    random_preset=True → chọn ngẫu nhiên 1 preset khác nhau mỗi lần gọi.
    """
    if random_preset:
        preset_key = random.choice(list(PRESETS.keys()))

    p = PRESETS.get(preset_key, PRESETS["vn_portrait"])
    gender = p.get("gender", "any")

    parts: list[str] = [p["base_pos"]]

    if random_age:
        if gender == "male":
            parts.append(random.choice(_AGES_MALE))
        elif gender == "female":
            parts.append(random.choice(_AGES_FEMALE))
        else:
            parts.append(random.choice(_AGES_ANY))

    if random_hair:
        parts.append(random.choice(_HAIR))

    if random_hair_color:
        parts.append(random.choice(_HAIR_COLOR))
    elif random_hair:
        parts.append("black hair")   # default for Asian when no color randomization

    if random_glasses:
        parts.append(random.choice(_GLASSES))

    if random_expr:
        parts.append(random.choice(_EXPRESSION))

    if random_accessories:
        parts.append(random.choice(_ACCESSORIES))

    if random_clothes:
        if gender == "male":
            parts.append(random.choice(_CLOTHES_MALE))
        elif gender == "female":
            parts.append(random.choice(_CLOTHES_FEMALE))
        else:
            parts.append(random.choice(_CLOTHES_ANY))

    if random_light:
        parts.append(random.choice(_LIGHTING))

    if random_bg:
        parts.append(random.choice(_BACKGROUND))

    if random_skin:
        parts.append(random.choice(_SKIN))

    parts.append(random.choice(_CAMERA))
    parts.append(random.choice(_QUALITY_SUFFIX))

    return ", ".join(parts), p["base_neg"]


# ── SD WebUI client ───────────────────────────────────────────────────

class SDClient:
    """HTTP client cho Stable Diffusion WebUI / Forge API."""

    def __init__(self, base_url: str = "http://localhost:7860") -> None:
        self.base_url = base_url.rstrip("/")

    def ping(self) -> tuple[bool, str]:
        """Kiểm tra kết nối tới SD WebUI."""
        try:
            req = urllib.request.Request(
                f"{self.base_url}/sdapi/v1/options",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                if r.status == 200:
                    return True, f"Kết nối OK — {self.base_url}"
            return False, f"HTTP {r.status}"
        except Exception as e:
            return False, str(e)

    def get_samplers(self) -> list[str]:
        """Lấy danh sách sampler từ SD WebUI."""
        try:
            req = urllib.request.Request(f"{self.base_url}/sdapi/v1/samplers")
            with urllib.request.urlopen(req, timeout=5) as r:
                data = json.loads(r.read())
            return [s["name"] for s in data]
        except Exception:
            return SAMPLERS

    def txt2img(
        self,
        prompt:          str,
        negative_prompt: str   = "",
        width:           int   = 512,
        height:          int   = 512,
        steps:           int   = 20,
        cfg_scale:       float = 7.0,
        sampler:         str   = "DPM++ 2M Karras",
    ) -> Optional[bytes]:
        """Gọi txt2img API, trả về raw PNG bytes hoặc None nếu lỗi."""
        payload = {
            "prompt":          prompt,
            "negative_prompt": negative_prompt,
            "width":           width,
            "height":          height,
            "steps":           steps,
            "cfg_scale":       cfg_scale,
            "sampler_name":    sampler,
            "seed":            -1,        # random seed mỗi lần
            "n_iter":          1,
            "batch_size":      1,
            "save_images":     False,
            "send_images":     True,
        }
        body = json.dumps(payload).encode("utf-8")
        req  = urllib.request.Request(
            f"{self.base_url}/sdapi/v1/txt2img",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=180) as r:
            resp = json.loads(r.read())
        images = resp.get("images", [])
        if not images:
            return None
        return base64.b64decode(images[0])


# ── Worker thread ─────────────────────────────────────────────────────

class AIGeneratorWorker(QThread):
    """Tạo N ảnh AI hàng loạt, mỗi ảnh có prompt ngẫu nhiên khác nhau."""

    progress_signal = pyqtSignal(int, int)   # done_so_far, total
    log_signal      = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str)

    def __init__(
        self,
        folder:              str,
        count:               int,
        sd_url:              str   = "http://localhost:7860",
        preset_key:          str   = "vn_portrait",
        width:               int   = 512,
        height:              int   = 512,
        steps:               int   = 20,
        cfg_scale:           float = 7.0,
        sampler:             str   = "DPM++ 2M Karras",
        random_age:          bool  = True,
        random_hair:         bool  = True,
        random_hair_color:   bool  = True,
        random_glasses:      bool  = True,
        random_expr:         bool  = True,
        random_clothes:      bool  = True,
        random_light:        bool  = True,
        random_bg:           bool  = True,
        random_skin:         bool  = True,
        random_accessories:  bool  = False,
        random_preset:       bool  = False,
    ) -> None:
        super().__init__()
        self.folder     = folder
        self.count      = count
        self.client     = SDClient(sd_url)
        self.preset_key = preset_key
        self.width      = width
        self.height     = height
        self.steps      = steps
        self.cfg_scale  = cfg_scale
        self.sampler    = sampler
        self._stop      = False
        self._rand = dict(
            random_age=random_age,           random_hair=random_hair,
            random_hair_color=random_hair_color, random_glasses=random_glasses,
            random_expr=random_expr,         random_clothes=random_clothes,
            random_light=random_light,       random_bg=random_bg,
            random_skin=random_skin,         random_accessories=random_accessories,
            random_preset=random_preset,
        )

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        os.makedirs(self.folder, exist_ok=True)
        done = errors = 0
        preset_label = PRESETS.get(self.preset_key, {}).get("label", self.preset_key)

        self.log_signal.emit(f"🚀 Bắt đầu tạo {self.count} ảnh AI...")
        self.log_signal.emit(f"   Preset  : {preset_label}")
        self.log_signal.emit(f"   Kích thước: {self.width}×{self.height}  Bước: {self.steps}  CFG: {self.cfg_scale}")
        self.log_signal.emit(f"   Sampler : {self.sampler}")

        for i in range(self.count):
            if self._stop:
                break

            pos, neg = build_prompt(self.preset_key, **self._rand)

            try:
                img_bytes = self.client.txt2img(
                    prompt=pos, negative_prompt=neg,
                    width=self.width, height=self.height,
                    steps=self.steps, cfg_scale=self.cfg_scale,
                    sampler=self.sampler,
                )
                if img_bytes:
                    ts    = int(time.time() * 1_000)
                    fname = f"ai_{ts}_{i:05d}.png"
                    with open(os.path.join(self.folder, fname), "wb") as f:
                        f.write(img_bytes)
                    done += 1
                    # Log mỗi 10 ảnh hoặc 5 ảnh đầu
                    if done % 10 == 0 or done <= 5:
                        # Lấy vài token random để log brief
                        tokens = [t.strip() for t in pos.split(",")[2:7] if t.strip()]
                        brief  = ", ".join(tokens[:4])
                        self.log_signal.emit(f"✅ #{done}/{self.count}: {brief}")
                else:
                    errors += 1
                    self.log_signal.emit(f"⚠ Ảnh {i+1}: SD trả về rỗng")

            except urllib.error.URLError as e:
                errors += 1
                if errors <= 3:
                    self.log_signal.emit(
                        f"❌ Không kết nối được SD WebUI: {e}\n"
                        "   → Đảm bảo SD đang chạy với flag --api"
                    )
                    break
            except Exception as e:
                errors += 1
                if errors <= 5:
                    self.log_signal.emit(f"❌ Ảnh {i+1}: {e}")

            self.progress_signal.emit(done + errors, self.count)

        if self._stop:
            self.finished_signal.emit(False, f"Đã dừng — tạo được {done} ảnh")
        else:
            suf = f" ({errors} lỗi)" if errors else ""
            self.finished_signal.emit(done > 0, f"Hoàn tất {done}/{self.count} ảnh{suf}")


# ── Stable Horde (free, community GPU) ───────────────────────────────

STABLEHORDE_MODELS: dict[str, str] = {
    "Realistic Vision (Portrait)":  "Realistic Vision",
    "DreamShaper (Tổng hợp)":       "DreamShaper",
    "Deliberate (Chân thực)":       "Deliberate",
    "SDXL 1.0 (Chất lượng cao)":   "SDXL 1.0",
    "Stable Diffusion (Cơ bản)":   "stable_diffusion",
}

# keep alias so existing code referencing POLLINATIONS_MODELS still compiles
POLLINATIONS_MODELS = STABLEHORDE_MODELS


class StableHordeClient:
    """Client cho stablehorde.net — cộng đồng GPU, miễn phí 100%."""

    BASE = "https://stablehorde.net/api/v2"

    def __init__(self, api_key: str = "0000000000") -> None:
        self.api_key = api_key

    def _headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "apikey": self.api_key,
            "Client-Agent": "ToolSSH:1.0:local",
        }

    def submit(
        self,
        prompt:          str,
        negative_prompt: str   = "",
        width:           int   = 512,
        height:          int   = 512,
        steps:           int   = 20,
        cfg_scale:       float = 7.0,
        model:           str   = "Realistic Vision",
    ) -> str:
        full_prompt = f"{prompt}###{negative_prompt}" if negative_prompt else prompt
        payload = {
            "prompt":         full_prompt,
            "params": {
                "sampler_name":  "k_dpmpp_2m",
                "cfg_scale":     cfg_scale,
                "height":        height,
                "width":         width,
                "steps":         steps,
                "n":             1,
                "karras":        True,
                "seed":          str(random.randint(1, 2_000_000_000)),
            },
            "nsfw":            False,
            "censor_nsfw":     False,
            "trusted_workers": False,
            "slow_workers":    True,
            "models":          [model],
            "r2":              False,
        }
        body = json.dumps(payload).encode()
        req  = urllib.request.Request(
            f"{self.BASE}/generate/async",
            data=body, headers=self._headers(), method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())
        if "id" not in data:
            raise RuntimeError(f"Stable Horde từ chối: {data}")
        return data["id"]

    def wait_and_get(self, job_id: str, stop_fn=None, timeout_s: int = 600) -> Optional[bytes]:
        """Poll mỗi 5s cho đến khi xong, trả bytes ảnh."""
        check_url  = f"{self.BASE}/generate/check/{job_id}"
        status_url = f"{self.BASE}/generate/status/{job_id}"
        elapsed    = 0

        while elapsed < timeout_s:
            if stop_fn and stop_fn():
                raise InterruptedError("stopped")
            time.sleep(5)
            elapsed += 5

            req = urllib.request.Request(check_url)
            with urllib.request.urlopen(req, timeout=15) as r:
                status = json.loads(r.read())

            if status.get("faulted"):
                raise RuntimeError("Job lỗi trên Stable Horde")
            if status.get("done"):
                break
        else:
            raise TimeoutError(f"Timeout sau {timeout_s}s")

        req = urllib.request.Request(status_url)
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())

        generations = data.get("generations", [])
        if not generations:
            return None
        img_data = generations[0].get("img", "")
        if not img_data:
            return None
        if "," in img_data:
            img_data = img_data.split(",", 1)[1]
        return base64.b64decode(img_data)


class StableHordeWorker(QThread):
    """Tạo N ảnh qua Stable Horde — miễn phí, không cần cài local SD."""

    progress_signal = pyqtSignal(int, int)
    log_signal      = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str)

    def __init__(
        self,
        folder:              str,
        count:               int,
        preset_key:          str   = "vn_portrait",
        width:               int   = 512,
        height:              int   = 512,
        steps:               int   = 20,
        cfg_scale:           float = 7.0,
        model:               str   = "Realistic Vision",
        api_key:             str   = "0000000000",
        random_age:          bool  = True,
        random_hair:         bool  = True,
        random_hair_color:   bool  = True,
        random_glasses:      bool  = True,
        random_expr:         bool  = True,
        random_clothes:      bool  = True,
        random_light:        bool  = True,
        random_bg:           bool  = True,
        random_skin:         bool  = True,
        random_accessories:  bool  = False,
        random_preset:       bool  = False,
    ) -> None:
        super().__init__()
        self.folder     = folder
        self.count      = count
        self.preset_key = preset_key
        self.width      = width
        self.height     = height
        self.steps      = steps
        self.cfg_scale  = cfg_scale
        self.model      = model
        self._stop      = False
        self._rand      = dict(
            random_age=random_age,           random_hair=random_hair,
            random_hair_color=random_hair_color, random_glasses=random_glasses,
            random_expr=random_expr,         random_clothes=random_clothes,
            random_light=random_light,       random_bg=random_bg,
            random_skin=random_skin,         random_accessories=random_accessories,
            random_preset=random_preset,
        )
        self._client = StableHordeClient(api_key)

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        os.makedirs(self.folder, exist_ok=True)
        done = errors = 0
        preset_label = PRESETS.get(self.preset_key, {}).get("label", self.preset_key)

        self.log_signal.emit(f"🌐 Stable Horde — tạo {self.count} ảnh (miễn phí)...")
        self.log_signal.emit(f"   Preset : {preset_label}")
        self.log_signal.emit(f"   Model  : {self.model}  |  {self.width}x{self.height}")
        self.log_signal.emit(f"   Lưu ý  : anonymous key chờ ~2–5 phút/ảnh trong hàng đợi")

        for i in range(self.count):
            if self._stop:
                break

            pos, neg = build_prompt(self.preset_key, **self._rand)

            try:
                job_id = self._client.submit(
                    pos, neg, self.width, self.height,
                    self.steps, self.cfg_scale, self.model,
                )
                self.log_signal.emit(f"⏳ #{i+1}/{self.count}: gửi xong, chờ hàng đợi...")

                img_bytes = self._client.wait_and_get(
                    job_id, stop_fn=lambda: self._stop,
                )

                if img_bytes:
                    ts    = int(time.time() * 1_000)
                    fname = f"ai_{ts}_{i:05d}.webp"
                    with open(os.path.join(self.folder, fname), "wb") as f:
                        f.write(img_bytes)
                    done += 1
                    self.log_signal.emit(f"✅ #{done}/{self.count}: lưu {fname}")
                else:
                    errors += 1
                    self.log_signal.emit(f"⚠ #{i+1}: không nhận được ảnh")

            except InterruptedError:
                break
            except TimeoutError:
                errors += 1
                self.log_signal.emit(f"⚠ #{i+1}: timeout — hàng đợi quá lâu")
            except Exception as e:
                errors += 1
                self.log_signal.emit(f"❌ #{i+1}: {e}")
                if errors >= 5:
                    self.log_signal.emit("Quá nhiều lỗi liên tiếp — dừng")
                    break

            self.progress_signal.emit(done + errors, self.count)

        if self._stop:
            self.finished_signal.emit(False, f"Đã dừng — tạo được {done} ảnh")
        else:
            suf = f" ({errors} lỗi)" if errors else ""
            self.finished_signal.emit(done > 0, f"Hoàn tất {done}/{self.count} ảnh{suf}")


# backward-compat alias
PollinationsWorker = StableHordeWorker
