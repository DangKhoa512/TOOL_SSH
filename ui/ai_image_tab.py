"""
ai_image_tab.py - Tab tạo ảnh AI hàng loạt
Hỗ trợ 2 nguồn: Local SD WebUI/Forge  hoặc  Pollinations.ai (online, miễn phí)
"""
from __future__ import annotations

import os
from typing import Optional, Union

from PyQt6.QtCore import Qt, QSettings, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.ai_generator import (
    AIGeneratorWorker,
    StableHordeWorker,
    SDClient,
    PRESET_LABELS,
    STABLEHORDE_MODELS,
    SAMPLERS,
    SIZES,
)
from core.model_downloader import (
    ModelDownloadWorker,
    MODELS,
    auto_detect_sd_path,
    is_installed,
)
from core.forge_installer import (
    ForgeInfoWorker,
    ForgeDownloadWorker,
    ForgeExtractWorker,
    ForgeSetupWorker,
    CUDA_VARIANTS,
    find_7zip,
    launch_forge,
)
from core.logger import logger

_SETTINGS_KEY = "IphoneSSHManager/AIImageTab"

_AnyGenWorker = Union[AIGeneratorWorker, StableHordeWorker]


# ── Helper thread: ping SD WebUI ──────────────────────────────────────

class _PingWorker(QThread):
    result = pyqtSignal(bool, str)

    def __init__(self, url: str) -> None:
        super().__init__()
        self._url = url

    def run(self) -> None:
        self.result.emit(*SDClient(self._url).ping())


# ══════════════════════════════════════════════════════════════════════
# Tab
# ══════════════════════════════════════════════════════════════════════

class AIImageTab(QWidget):
    """Tab tạo ảnh AI — Local SD WebUI hoặc Pollinations.ai (online)."""

    def __init__(self) -> None:
        super().__init__()
        self._gen_worker:     Optional[_AnyGenWorker]        = None
        self._dl_worker:      Optional[ModelDownloadWorker]  = None
        self._ping:           Optional[_PingWorker]          = None

        # Forge installer workers
        self._forge_info_w:    Optional[ForgeInfoWorker]     = None
        self._forge_dl_w:      Optional[ForgeDownloadWorker] = None
        self._forge_extract_w: Optional[ForgeExtractWorker]  = None
        self._forge_fix_w:     Optional[ForgeSetupWorker]    = None
        self._forge_dl_url:    str = ""
        self._forge_dl_name:   str = ""

        self._model_status: dict[str, QLabel]    = {}
        self._model_checks: dict[str, QCheckBox] = {}

        self._build_ui()
        self._load_settings()

    # ──────────────────────────────────────────────────────────────────
    # UI build
    # ──────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")

        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        lay.addWidget(self._build_source_group())
        lay.addWidget(self._build_setup_group())
        lay.addWidget(self._build_model_group())
        lay.addWidget(self._build_folder_group())
        lay.addWidget(self._build_preset_group())
        lay.addWidget(self._build_params_group())
        lay.addWidget(self._build_control_group())
        lay.addWidget(self._build_log_group())

        scroll.setWidget(content)
        root.addWidget(scroll)

    # ── 1. Nguồn tạo ảnh ─────────────────────────────────────────

    def _build_source_group(self) -> QGroupBox:
        grp = QGroupBox("🔌 Nguồn Tạo Ảnh")
        lay = QVBoxLayout(grp)
        lay.setSpacing(8)

        # Source selector
        src_row = QHBoxLayout()
        lbl_src = QLabel("Chọn nguồn:")
        lbl_src.setFixedWidth(90)
        self.combo_source = QComboBox()
        self.combo_source.addItem("🖥  Local SD WebUI / Forge  (chất lượng cao nhất)", "local")
        self.combo_source.addItem("🌐  Stable Horde  (online, miễn phí, cộng đồng GPU)", "pollinations")
        src_row.addWidget(lbl_src)
        src_row.addWidget(self.combo_source, 1)
        lay.addLayout(src_row)

        # ── SD section ──────────────────────────────────────────
        self._sd_section = QWidget()
        sd_lay = QVBoxLayout(self._sd_section)
        sd_lay.setContentsMargins(0, 4, 0, 0)
        sd_lay.setSpacing(6)

        url_row = QHBoxLayout()
        lbl_url = QLabel("SD URL:")
        lbl_url.setFixedWidth(65)
        self.edit_sd_url = QLineEdit("http://localhost:7860")
        self.btn_test = QPushButton("🔍 Kiểm Tra")
        self.btn_test.setProperty("class", "secondary")
        self.btn_test.setFixedWidth(110)
        self.lbl_conn = QLabel("● Chưa kiểm tra")
        self.lbl_conn.setStyleSheet("color: #6c7086;")
        url_row.addWidget(lbl_url)
        url_row.addWidget(self.edit_sd_url, 1)
        url_row.addWidget(self.btn_test)
        url_row.addWidget(self.lbl_conn)
        sd_lay.addLayout(url_row)

        sd_hint = QLabel(
            "💡 Bật SD WebUI Forge với flag:  <b>--api</b>  "
            "  |  Ví dụ: <code>webui-user.bat  →  set COMMANDLINE_ARGS=--api</code>"
        )
        sd_hint.setProperty("class", "subtitle")
        sd_lay.addWidget(sd_hint)

        lay.addWidget(self._sd_section)

        # ── Pollinations section ─────────────────────────────────
        self._poll_section = QWidget()
        poll_lay = QVBoxLayout(self._poll_section)
        poll_lay.setContentsMargins(0, 4, 0, 0)
        poll_lay.setSpacing(4)

        poll_info = QLabel(
            "<b>stablehorde.net</b> — Cộng đồng GPU chia sẻ, miễn phí 100%.<br>"
            "Key mặc định <b>0000000000</b> (ẩn danh) hoạt động ngay — không cần đăng ký.<br>"
            "Đăng ký miễn phí tại <i>stablehorde.net</i> để được ưu tiên cao hơn &amp; nhanh hơn.<br>"
            "Tốc độ: ~2–5 phút/ảnh với key ẩn danh, ~30–90 giây với key đăng ký."
        )
        poll_info.setWordWrap(True)
        poll_info.setProperty("class", "subtitle")
        poll_lay.addWidget(poll_info)

        key_row = QHBoxLayout()
        lbl_hk = QLabel("API Key:")
        lbl_hk.setFixedWidth(65)
        self.edit_horde_key = QLineEdit("0000000000")
        self.edit_horde_key.setPlaceholderText("0000000000 = ẩn danh miễn phí")
        key_row.addWidget(lbl_hk)
        key_row.addWidget(self.edit_horde_key, 1)
        poll_lay.addLayout(key_row)

        lay.addWidget(self._poll_section)
        self._poll_section.setVisible(False)

        self.btn_test.clicked.connect(self._on_test_connection)
        self.combo_source.currentIndexChanged.connect(self._update_source_ui)
        return grp

    # ── 2. Cài đặt & Vá lỗi SD WebUI Forge ──────────────────────

    def _build_setup_group(self) -> QGroupBox:
        grp = QGroupBox("🚀 Cài Đặt & Vá Lỗi SD WebUI Forge Tự Động")
        lay = QVBoxLayout(grp)
        lay.setSpacing(8)

        # ── Quick actions (dùng edit_sd_path ở trên) ────────────
        quick = QHBoxLayout()
        self.btn_fix_forge    = QPushButton("🔧 Vá Lỗi Tự Động")
        self.btn_fix_forge.setProperty("class", "warning")
        self.btn_fix_forge.setFixedHeight(34)
        self.btn_launch_forge = QPushButton("▶ Chạy SD WebUI")
        self.btn_launch_forge.setProperty("class", "success")
        self.btn_launch_forge.setFixedHeight(34)
        self.lbl_setup_status = QLabel("Chọn thư mục SD WebUI ở mục bên dưới trước")
        self.lbl_setup_status.setProperty("class", "subtitle")
        self.lbl_setup_status.setWordWrap(True)
        quick.addWidget(self.btn_fix_forge)
        quick.addWidget(self.btn_launch_forge)
        quick.addWidget(self.lbl_setup_status, 1)
        lay.addLayout(quick)

        hint_quick = QLabel(
            "💡 <b>Vá Lỗi</b>: sửa fastapi/pydantic/protobuf — dùng sau khi cài Forge lần đầu hoặc sau khi chuyển PC<br>"
            "💡 <b>Chạy SD WebUI</b>: mở Forge trong terminal mới (dùng thư mục ở mục 'Tải Model')"
        )
        hint_quick.setWordWrap(True)
        hint_quick.setProperty("class", "subtitle")
        lay.addWidget(hint_quick)

        # ── Divider ──────────────────────────────────────────────
        div = QLabel("─────  Tải & Cài Đặt Forge Mới (dành cho PC chưa có)  ─────")
        div.setAlignment(Qt.AlignmentFlag.AlignCenter)
        div.setProperty("class", "subtitle")
        lay.addWidget(div)

        # Install folder
        irow = QHBoxLayout()
        lbl_if = QLabel("Cài vào:")
        lbl_if.setFixedWidth(65)
        self.edit_install_dir = QLineEdit()
        self.edit_install_dir.setPlaceholderText("Chọn thư mục để cài (VD: D:\\)")
        self.edit_install_dir.setReadOnly(True)
        btn_if = QPushButton("📂 Chọn")
        btn_if.setProperty("class", "secondary")
        btn_if.setFixedWidth(75)
        irow.addWidget(lbl_if)
        irow.addWidget(self.edit_install_dir, 1)
        irow.addWidget(btn_if)
        lay.addLayout(irow)

        # CUDA variant + fetch release info
        crow = QHBoxLayout()
        lbl_cuda = QLabel("CUDA:")
        lbl_cuda.setFixedWidth(65)
        self.combo_cuda = QComboBox()
        for label in CUDA_VARIANTS:
            self.combo_cuda.addItem(label)
        self.btn_fetch_release = QPushButton("🔍 Kiểm Tra Phiên Bản Mới")
        self.btn_fetch_release.setProperty("class", "secondary")
        self.btn_fetch_release.setFixedWidth(185)
        crow.addWidget(lbl_cuda)
        crow.addWidget(self.combo_cuda, 1)
        crow.addWidget(self.btn_fetch_release)
        lay.addLayout(crow)

        # Asset info row
        arow = QHBoxLayout()
        self.lbl_release_info = QLabel("Nhấn 'Kiểm Tra' để lấy link tải mới nhất từ GitHub")
        self.lbl_release_info.setProperty("class", "subtitle")
        self.lbl_release_info.setWordWrap(True)
        self.btn_start_install = QPushButton("⬇ Tải & Cài Tự Động")
        self.btn_start_install.setProperty("class", "success")
        self.btn_start_install.setFixedWidth(155)
        self.btn_start_install.setEnabled(False)
        self.btn_cancel_install = QPushButton("⏹")
        self.btn_cancel_install.setProperty("class", "danger")
        self.btn_cancel_install.setFixedWidth(45)
        self.btn_cancel_install.setEnabled(False)
        arow.addWidget(self.lbl_release_info, 1)
        arow.addWidget(self.btn_start_install)
        arow.addWidget(self.btn_cancel_install)
        lay.addLayout(arow)

        # Install progress
        self.install_progress = QProgressBar()
        self.install_progress.setRange(0, 100)
        self.install_progress.setValue(0)
        self.install_progress.setFixedHeight(12)
        self.install_progress.setTextVisible(False)
        lay.addWidget(self.install_progress)

        # 7-zip hint
        self.lbl_7zip_hint = QLabel("")
        self.lbl_7zip_hint.setProperty("class", "subtitle")
        self.lbl_7zip_hint.setWordWrap(True)
        lay.addWidget(self.lbl_7zip_hint)

        # Signals
        self.btn_fix_forge.clicked.connect(self._on_fix_forge)
        self.btn_launch_forge.clicked.connect(self._on_launch_forge)
        btn_if.clicked.connect(self._on_browse_install_dir)
        self.btn_fetch_release.clicked.connect(self._on_fetch_release)
        self.btn_start_install.clicked.connect(self._on_start_install)
        self.btn_cancel_install.clicked.connect(self._on_cancel_install)

        # Check 7zip on startup
        self._check_7zip_hint()
        return grp

    def _check_7zip_hint(self) -> None:
        z = find_7zip()
        if z:
            self.lbl_7zip_hint.setText(f"✅ 7-Zip: {z}")
            self.lbl_7zip_hint.setStyleSheet("color: #a6e3a1; font-size: 11px;")
        else:
            self.lbl_7zip_hint.setText(
                "⚠ 7-Zip chưa được cài — cần để giải nén file Forge (.7z)  "
                "→ Tải tại: 7-zip.org  (miễn phí)"
            )
            self.lbl_7zip_hint.setStyleSheet("color: #fab387; font-size: 11px;")

    # ── 3. Tải Model (chỉ dùng cho Local SD) ─────────────────────

    def _build_model_group(self) -> QGroupBox:
        grp = QGroupBox("⬇ Tải Model SD WebUI (Chuyển PC / Cài Mới)")
        lay = QVBoxLayout(grp)
        lay.setSpacing(7)

        sd_row = QHBoxLayout()
        lbl_sd = QLabel("Thư mục SD:")
        lbl_sd.setFixedWidth(90)
        self.edit_sd_path = QLineEdit()
        self.edit_sd_path.setPlaceholderText("Thư mục cài SD WebUI Forge...")
        self.edit_sd_path.setReadOnly(True)
        btn_sd = QPushButton("📂 Chọn")
        btn_sd.setProperty("class", "secondary")
        btn_sd.setFixedWidth(75)
        self.btn_detect = QPushButton("🔍 Tự tìm")
        self.btn_detect.setProperty("class", "secondary")
        self.btn_detect.setFixedWidth(85)
        sd_row.addWidget(lbl_sd)
        sd_row.addWidget(self.edit_sd_path, 1)
        sd_row.addWidget(btn_sd)
        sd_row.addWidget(self.btn_detect)
        lay.addLayout(sd_row)

        key_row = QHBoxLayout()
        lbl_key = QLabel("CivitAI Key:")
        lbl_key.setFixedWidth(90)
        self.edit_civitai_key = QLineEdit()
        self.edit_civitai_key.setPlaceholderText(
            "Tùy chọn — cần cho ChilloutMix, DreamShaper, CyberRealistic"
        )
        self.edit_civitai_key.setEchoMode(QLineEdit.EchoMode.Password)
        btn_show = QPushButton("***")
        btn_show.setProperty("class", "secondary")
        btn_show.setFixedWidth(40)
        btn_show.setCheckable(True)
        key_row.addWidget(lbl_key)
        key_row.addWidget(self.edit_civitai_key, 1)
        key_row.addWidget(btn_show)
        lay.addLayout(key_row)

        hint_key = QLabel("💡 Lấy key: civitai.com → Account Settings → API Keys")
        hint_key.setProperty("class", "subtitle")
        lay.addWidget(hint_key)

        for m in MODELS:
            row = QHBoxLayout()
            chk = QCheckBox(f"{m['name']}  ({m['size_mb']:,} MB)")
            chk.setChecked(m["default_on"])
            chk.setFixedWidth(290)
            self._model_checks[m["id"]] = chk

            lbl_desc = QLabel(m["desc"])
            lbl_desc.setProperty("class", "subtitle")

            lbl_st = QLabel("—")
            lbl_st.setStyleSheet("color: #6c7086; font-size: 11px;")
            lbl_st.setFixedWidth(120)
            self._model_status[m["id"]] = lbl_st

            row.addWidget(chk)
            row.addWidget(lbl_desc, 1)
            row.addWidget(lbl_st)
            lay.addLayout(row)

        ctrl = QHBoxLayout()
        self.btn_dl_start = QPushButton("⬇ Tải Model Đã Chọn")
        self.btn_dl_start.setProperty("class", "success")
        self.btn_dl_start.setFixedHeight(32)
        self.btn_dl_stop = QPushButton("⏹ Dừng")
        self.btn_dl_stop.setProperty("class", "danger")
        self.btn_dl_stop.setFixedWidth(80)
        self.btn_dl_stop.setEnabled(False)
        self.lbl_dl_status = QLabel("Sẵn sàng")
        self.lbl_dl_status.setProperty("class", "subtitle")
        ctrl.addWidget(self.btn_dl_start)
        ctrl.addWidget(self.btn_dl_stop)
        ctrl.addWidget(self.lbl_dl_status, 1)
        lay.addLayout(ctrl)

        self.dl_progress = QProgressBar()
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(0)
        self.dl_progress.setFixedHeight(12)
        self.dl_progress.setTextVisible(False)
        lay.addWidget(self.dl_progress)

        btn_sd.clicked.connect(self._on_browse_sd_path)
        self.btn_detect.clicked.connect(self._on_detect_sd)
        btn_show.toggled.connect(
            lambda on: self.edit_civitai_key.setEchoMode(
                QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password
            )
        )
        self.btn_dl_start.clicked.connect(self._on_dl_start)
        self.btn_dl_stop.clicked.connect(self._on_dl_stop)
        self.edit_sd_path.textChanged.connect(self._refresh_model_status)
        return grp

    # ── 3. Thư mục lưu ảnh ────────────────────────────────────────

    def _build_folder_group(self) -> QGroupBox:
        grp = QGroupBox("📁 Thư Mục Lưu Ảnh")
        lay = QHBoxLayout(grp)
        self.edit_folder = QLineEdit()
        self.edit_folder.setPlaceholderText("Chọn thư mục lưu ảnh AI tạo ra...")
        self.edit_folder.setReadOnly(True)
        btn = QPushButton("📂 Chọn")
        btn.setProperty("class", "secondary")
        btn.setFixedWidth(80)
        lay.addWidget(self.edit_folder, 1)
        lay.addWidget(btn)
        btn.clicked.connect(self._on_browse_folder)
        return grp

    # ── 4. Preset + Random ────────────────────────────────────────

    def _build_preset_group(self) -> QGroupBox:
        grp = QGroupBox("🎨 Preset — Biến Thể Ngẫu Nhiên")
        lay = QVBoxLayout(grp)
        lay.setSpacing(7)

        # Preset selector + random preset toggle
        prow = QHBoxLayout()
        lbl_p = QLabel("Preset:")
        lbl_p.setFixedWidth(55)
        self.combo_preset = QComboBox()
        for key, label in PRESET_LABELS.items():
            self.combo_preset.addItem(label, key)
        self.chk_rand_preset = QCheckBox("🔀 Random preset mỗi ảnh")
        self.chk_rand_preset.setToolTip(
            "Mỗi ảnh sẽ tự động chọn 1 preset khác nhau (VN, Hàn, Nhật,...)\n"
            "→ Ra nhiều style khuôn mặt đa dạng nhất"
        )
        prow.addWidget(lbl_p)
        prow.addWidget(self.combo_preset, 1)
        prow.addWidget(self.chk_rand_preset)
        lay.addLayout(prow)

        # Quick-select buttons
        qrow = QHBoxLayout()
        qrow.setSpacing(6)
        btn_all  = QPushButton("🎲 Chọn Tất Cả")
        btn_none = QPushButton("✖ Bỏ Tất Cả")
        btn_all.setProperty("class",  "secondary")
        btn_none.setProperty("class", "secondary")
        btn_all.setFixedHeight(26)
        btn_none.setFixedHeight(26)
        qrow.addWidget(btn_all)
        qrow.addWidget(btn_none)
        qrow.addStretch()
        lay.addLayout(qrow)

        # All randomizable attributes (10 checkboxes, 2 columns)
        checks = [
            ("chk_age",          "Tuổi (18–35)",         True),
            ("chk_hair",         "Kiểu tóc",             True),
            ("chk_hair_color",   "Màu tóc",              True),
            ("chk_glasses",      "Kính / Không kính",    True),
            ("chk_expr",         "Biểu cảm",             True),
            ("chk_clothes",      "Trang phục",           True),
            ("chk_light",        "Ánh sáng",             True),
            ("chk_bg",           "Nền",                  True),
            ("chk_skin",         "Màu da",               True),
            ("chk_accessories",  "Phụ kiện / Makeup",    False),
        ]
        col_l = QVBoxLayout()
        col_r = QVBoxLayout()
        col_l.setSpacing(3)
        col_r.setSpacing(3)
        for i, (attr, text, default) in enumerate(checks):
            chk = QCheckBox(text)
            chk.setChecked(default)
            setattr(self, attr, chk)
            (col_l if i % 2 == 0 else col_r).addWidget(chk)

        cols = QHBoxLayout()
        cols.addLayout(col_l)
        cols.addLayout(col_r)
        lay.addLayout(cols)

        # Wire "Chọn/Bỏ tất cả"
        all_chk_attrs = [a for a, _, _ in checks] + ["chk_rand_preset"]
        btn_all.clicked.connect(
            lambda: [getattr(self, a).setChecked(True)  for a in all_chk_attrs]
        )
        btn_none.clicked.connect(
            lambda: [getattr(self, a).setChecked(False) for a in all_chk_attrs]
        )

        # Disable combo when random_preset is on
        self.chk_rand_preset.toggled.connect(
            lambda on: self.combo_preset.setEnabled(not on)
        )

        return grp

    # ── 5. Tham số kỹ thuật ───────────────────────────────────────

    def _build_params_group(self) -> QGroupBox:
        grp = QGroupBox("⚙ Tham Số Kỹ Thuật")
        vlay = QVBoxLayout(grp)
        vlay.setSpacing(8)

        def _item(label, widget, w):
            r = QHBoxLayout()
            if label:
                r.addWidget(QLabel(label))
            widget.setFixedWidth(w)
            r.addWidget(widget)
            return r

        self.spin_count = QSpinBox()
        self.spin_count.setRange(1, 10_000)
        self.spin_count.setValue(100)
        self.spin_count.setSuffix(" ảnh")

        self.combo_size = QComboBox()
        for label in SIZES:
            self.combo_size.addItem(label)
        self.combo_size.setCurrentText("512×512")

        row_common = QHBoxLayout()
        row_common.setSpacing(14)
        row_common.addLayout(_item("Số ảnh:", self.spin_count, 105))
        row_common.addLayout(_item("Kích thước:", self.combo_size, 115))
        row_common.addStretch()
        vlay.addLayout(row_common)

        # SD-only: steps, cfg, sampler
        self._sd_params = QWidget()
        sd_row = QHBoxLayout(self._sd_params)
        sd_row.setContentsMargins(0, 0, 0, 0)
        sd_row.setSpacing(14)

        self.spin_steps = QSpinBox()
        self.spin_steps.setRange(10, 150)
        self.spin_steps.setValue(20)
        self.spin_steps.setSuffix(" bước")

        self.spin_cfg = QDoubleSpinBox()
        self.spin_cfg.setRange(1.0, 20.0)
        self.spin_cfg.setValue(7.0)
        self.spin_cfg.setSingleStep(0.5)

        self.combo_sampler = QComboBox()
        for s in SAMPLERS:
            self.combo_sampler.addItem(s)

        sd_row.addLayout(_item("Bước:", self.spin_steps, 95))
        sd_row.addLayout(_item("CFG:", self.spin_cfg, 75))
        sd_row.addLayout(_item("Sampler:", self.combo_sampler, 190))
        sd_row.addStretch()
        vlay.addWidget(self._sd_params)

        # Pollinations-only: model
        self._poll_params = QWidget()
        poll_row = QHBoxLayout(self._poll_params)
        poll_row.setContentsMargins(0, 0, 0, 0)
        poll_row.setSpacing(14)

        lbl_m = QLabel("Model:")
        lbl_m.setFixedWidth(65)
        self.combo_poll_model = QComboBox()
        for label in STABLEHORDE_MODELS:
            self.combo_poll_model.addItem(label)
        self.combo_poll_model.setFixedWidth(250)

        poll_row.addWidget(lbl_m)
        poll_row.addWidget(self.combo_poll_model)
        poll_row.addStretch()
        vlay.addWidget(self._poll_params)
        self._poll_params.setVisible(False)

        return grp

    # ── 6. Điều khiển tạo ảnh ────────────────────────────────────

    def _build_control_group(self) -> QGroupBox:
        grp = QGroupBox("▶ Tạo Ảnh AI")
        lay = QVBoxLayout(grp)
        lay.setSpacing(6)

        ctrl = QHBoxLayout()
        self.btn_start = QPushButton("▶  Bắt Đầu Tạo Ảnh")
        self.btn_start.setProperty("class", "success")
        self.btn_start.setFixedHeight(36)
        self.btn_stop = QPushButton("⏹ Dừng")
        self.btn_stop.setProperty("class", "danger")
        self.btn_stop.setFixedWidth(90)
        self.btn_stop.setEnabled(False)
        self.lbl_gen_status = QLabel("Sẵn sàng")
        self.lbl_gen_status.setProperty("class", "subtitle")
        ctrl.addWidget(self.btn_start)
        ctrl.addWidget(self.btn_stop)
        ctrl.addWidget(self.lbl_gen_status, 1)
        lay.addLayout(ctrl)

        self.gen_progress = QProgressBar()
        self.gen_progress.setRange(0, 100)
        self.gen_progress.setValue(0)
        self.gen_progress.setFixedHeight(14)
        self.gen_progress.setTextVisible(False)
        lay.addWidget(self.gen_progress)

        self.btn_start.clicked.connect(self._on_gen_start)
        self.btn_stop.clicked.connect(self._on_gen_stop)
        return grp

    # ── 7. Log ───────────────────────────────────────────────────

    def _build_log_group(self) -> QGroupBox:
        grp = QGroupBox("📋 Log")
        lay = QVBoxLayout(grp)
        lay.setContentsMargins(6, 6, 6, 6)
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumBlockCount(600)
        self.log_edit.setMinimumHeight(180)
        self.log_edit.setPlaceholderText(
            "Hướng dẫn:\n\n"
            "[ Local SD WebUI ]\n"
            "1. Tải SD WebUI Forge: github.com/lllyasviel/stable-diffusion-webui-forge\n"
            "2. Bật với flag --api  →  webui-user.bat  →  set COMMANDLINE_ARGS=--api\n"
            "3. [Tùy chọn] Tải model tự động ở mục bên trên\n"
            "4. Kiểm tra kết nối → Chọn preset → Bắt đầu tạo ảnh\n\n"
            "[ Stable Horde — Online miễn phí ]\n"
            "1. Chọn nguồn 'Stable Horde' ở trên\n"
            "2. Key mặc định 0000000000 (ẩn danh) — hoạt động ngay\n"
            "3. Đăng ký miễn phí tại stablehorde.net để nhanh hơn\n"
            "4. Chọn thư mục → Bắt đầu tạo ảnh\n\n"
            "Tốc độ ước tính:\n"
            "  Local SD (GTX 1650Ti): 100 ảnh ≈ 30–60 phút\n"
            "  Stable Horde (anonymous): 10 ảnh ≈ 30–60 phút\n"
            "  Stable Horde (registered key): 10 ảnh ≈ 5–15 phút"
        )
        lay.addWidget(self.log_edit)
        return grp

    # ──────────────────────────────────────────────────────────────────
    # Source UI toggle
    # ──────────────────────────────────────────────────────────────────

    def _update_source_ui(self) -> None:
        is_local = self.combo_source.currentData() == "local"
        self._sd_section.setVisible(is_local)
        self._poll_section.setVisible(not is_local)
        self._sd_params.setVisible(is_local)
        self._poll_params.setVisible(not is_local)

    # ──────────────────────────────────────────────────────────────────
    # Settings
    # ──────────────────────────────────────────────────────────────────

    def _load_settings(self) -> None:
        s = QSettings(_SETTINGS_KEY, "")

        source = s.value("source", "local")
        idx = self.combo_source.findData(source)
        if idx >= 0:
            self.combo_source.setCurrentIndex(idx)

        self.edit_sd_url.setText(s.value("sd_url", "http://localhost:7860"))

        sd_path = s.value("sd_path", "")
        if sd_path and os.path.isdir(sd_path):
            self.edit_sd_path.setText(sd_path)

        self.edit_civitai_key.setText(s.value("civitai_key", ""))

        folder = s.value("folder", "")
        if folder and os.path.isdir(folder):
            self.edit_folder.setText(folder)

        self.spin_count.setValue(int(s.value("count", 100)))
        self.spin_steps.setValue(int(s.value("steps", 20)))
        self.spin_cfg.setValue(float(s.value("cfg", 7.0)))

        preset = s.value("preset", "vn_portrait")
        keys = [self.combo_preset.itemData(i) for i in range(self.combo_preset.count())]
        if preset in keys:
            self.combo_preset.setCurrentIndex(keys.index(preset))

        size = s.value("size", "512×512")
        idx = self.combo_size.findText(size)
        if idx >= 0:
            self.combo_size.setCurrentIndex(idx)

        sampler = s.value("sampler", "DPM++ 2M Karras")
        idx = self.combo_sampler.findText(sampler)
        if idx >= 0:
            self.combo_sampler.setCurrentIndex(idx)

        poll_model = s.value("poll_model", "")
        if poll_model:
            idx = self.combo_poll_model.findText(poll_model)
            if idx >= 0:
                self.combo_poll_model.setCurrentIndex(idx)

        horde_key = s.value("horde_key", "0000000000")
        self.edit_horde_key.setText(horde_key or "0000000000")

        _chk_defaults = {
            "chk_age": "true", "chk_hair": "true", "chk_hair_color": "true",
            "chk_glasses": "true", "chk_expr": "true", "chk_clothes": "true",
            "chk_light": "true", "chk_bg": "true", "chk_skin": "true",
            "chk_accessories": "false", "chk_rand_preset": "false",
        }
        for attr, default in _chk_defaults.items():
            val = s.value(attr, default) == "true"
            getattr(self, attr).setChecked(val)

        for m in MODELS:
            saved = s.value(f"model_{m['id']}", None)
            if saved is not None:
                self._model_checks[m["id"]].setChecked(saved == "true")

        self._refresh_model_status()
        self._update_source_ui()

    def _save_settings(self) -> None:
        s = QSettings(_SETTINGS_KEY, "")
        s.setValue("source",      self.combo_source.currentData())
        s.setValue("sd_url",      self.edit_sd_url.text())
        s.setValue("sd_path",     self.edit_sd_path.text())
        s.setValue("civitai_key", self.edit_civitai_key.text())
        s.setValue("folder",      self.edit_folder.text())
        s.setValue("count",       self.spin_count.value())
        s.setValue("steps",       self.spin_steps.value())
        s.setValue("cfg",         self.spin_cfg.value())
        s.setValue("preset",      self.combo_preset.currentData())
        s.setValue("size",        self.combo_size.currentText())
        s.setValue("sampler",     self.combo_sampler.currentText())
        s.setValue("poll_model",   self.combo_poll_model.currentText())
        s.setValue("horde_key",   self.edit_horde_key.text())
        for attr in ("chk_age", "chk_hair", "chk_hair_color", "chk_glasses",
                     "chk_expr", "chk_clothes", "chk_light", "chk_bg",
                     "chk_skin", "chk_accessories", "chk_rand_preset"):
            s.setValue(attr, "true" if getattr(self, attr).isChecked() else "false")
        for m in MODELS:
            s.setValue(f"model_{m['id']}",
                       "true" if self._model_checks[m["id"]].isChecked() else "false")

    # ──────────────────────────────────────────────────────────────────
    # Public
    # ──────────────────────────────────────────────────────────────────

    def shutdown(self) -> None:
        self._save_settings()
        for w in (
            self._gen_worker, self._dl_worker,
            self._forge_dl_w, self._forge_extract_w, self._forge_fix_w,
        ):
            if w and w.isRunning():
                if hasattr(w, "stop"):
                    w.stop()
                w.wait(2000)

    # ──────────────────────────────────────────────────────────────────
    # Internal helpers
    # ──────────────────────────────────────────────────────────────────

    def _log(self, text: str) -> None:
        self.log_edit.appendPlainText(text)
        logger.info(f"[AIImage] {text}")

    def _set_btn_style(self, btn: QPushButton, cls: str) -> None:
        btn.setProperty("class", cls)
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _refresh_model_status(self) -> None:
        sd = self.edit_sd_path.text().strip()
        for m in MODELS:
            lbl = self._model_status[m["id"]]
            if not sd:
                lbl.setText("—")
                lbl.setStyleSheet("color: #6c7086; font-size: 11px;")
            elif is_installed(sd, m):
                lbl.setText("Đã có sẵn")
                lbl.setStyleSheet("color: #a6e3a1; font-size: 11px; font-weight: bold;")
            else:
                lbl.setText("Chưa có")
                lbl.setStyleSheet("color: #fab387; font-size: 11px;")

    # ──────────────────────────────────────────────────────────────────
    # Slots — SD connection
    # ──────────────────────────────────────────────────────────────────

    def _on_test_connection(self) -> None:
        url = self.edit_sd_url.text().strip()
        self.lbl_conn.setText("⏳ Đang kiểm tra...")
        self.lbl_conn.setStyleSheet("color: #fab387;")
        self.btn_test.setEnabled(False)
        self._ping = _PingWorker(url)
        self._ping.result.connect(self._on_ping_result)
        self._ping.start()

    def _on_ping_result(self, ok: bool, msg: str) -> None:
        self.btn_test.setEnabled(True)
        if ok:
            self.lbl_conn.setText("● Đã kết nối")
            self.lbl_conn.setStyleSheet("color: #a6e3a1; font-weight: bold;")
            self._log(f"✅ {msg}")
        else:
            self.lbl_conn.setText("● Lỗi kết nối")
            self.lbl_conn.setStyleSheet("color: #f38ba8; font-weight: bold;")
            self._log(f"❌ {msg}")
            self._log("   → Đảm bảo SD WebUI đang chạy với flag --api")
        self._save_settings()

    # ──────────────────────────────────────────────────────────────────
    # Slots — Model download
    # ──────────────────────────────────────────────────────────────────

    def _on_browse_sd_path(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục SD WebUI")
        if folder:
            self.edit_sd_path.setText(folder)
            self._save_settings()

    def _on_detect_sd(self) -> None:
        self.btn_detect.setEnabled(False)
        self.btn_detect.setText("⏳...")
        path = auto_detect_sd_path()
        self.btn_detect.setEnabled(True)
        self.btn_detect.setText("🔍 Tự tìm")
        if path:
            self.edit_sd_path.setText(path)
            self._log(f"✅ Tìm thấy SD WebUI: {path}")
            self._save_settings()
        else:
            self._log("⚠ Không tìm thấy SD WebUI — vui lòng chọn thủ công")

    def _on_dl_start(self) -> None:
        sd = self.edit_sd_path.text().strip()
        if not sd or not os.path.isdir(sd):
            self._log("⚠ Chọn thư mục SD WebUI hợp lệ trước!")
            return

        selected = [mid for mid, chk in self._model_checks.items() if chk.isChecked()]
        if not selected:
            self._log("⚠ Chọn ít nhất 1 model!")
            return

        self._dl_worker = ModelDownloadWorker(
            sd_path     = sd,
            model_ids   = selected,
            civitai_key = self.edit_civitai_key.text().strip(),
        )
        self._dl_worker.progress_signal.connect(self._on_dl_progress)
        self._dl_worker.log_signal.connect(self._log)
        self._dl_worker.model_done_signal.connect(self._on_model_done)
        self._dl_worker.finished_signal.connect(self._on_dl_finished)
        self._dl_worker.start()

        self.btn_dl_start.setEnabled(False)
        self.btn_dl_stop.setEnabled(True)
        self.dl_progress.setValue(0)
        self.dl_progress.setRange(0, 100)
        self.lbl_dl_status.setText(f"Đang tải {len(selected)} model...")
        self._save_settings()

    def _on_dl_stop(self) -> None:
        if self._dl_worker and self._dl_worker.isRunning():
            self._dl_worker.stop()
            self._log("⏸ Dừng download...")

    def _on_dl_progress(self, name: str, done: int, total: int) -> None:
        if total > 0:
            pct = int(done * 100 / total)
            self.dl_progress.setValue(pct)
            done_mb  = done  // (1024 * 1024)
            total_mb = total // (1024 * 1024)
            self.lbl_dl_status.setText(f"{name}: {done_mb}/{total_mb} MB  ({pct}%)")
        else:
            self.lbl_dl_status.setText(f"{name}: {done // (1024*1024)} MB...")

    def _on_model_done(self, model_id: str, success: bool) -> None:
        lbl = self._model_status.get(model_id)
        if not lbl:
            return
        sd = self.edit_sd_path.text().strip()
        if success and sd:
            from core.model_downloader import MODELS as _ML, is_installed as _chk
            m = next((x for x in _ML if x["id"] == model_id), None)
            if m and _chk(sd, m):
                lbl.setText("Đã có sẵn")
                lbl.setStyleSheet("color: #a6e3a1; font-size: 11px; font-weight: bold;")
                return
        lbl.setText("Lỗi tải")
        lbl.setStyleSheet("color: #f38ba8; font-size: 11px;")

    def _on_dl_finished(self) -> None:
        self._log("✅ Hoàn tất tải model")
        self.lbl_dl_status.setText("Hoàn tất")
        self.dl_progress.setValue(100)
        self.btn_dl_start.setEnabled(True)
        self.btn_dl_stop.setEnabled(False)
        self._refresh_model_status()

    # ──────────────────────────────────────────────────────────────────
    # Slots — Forge installer
    # ──────────────────────────────────────────────────────────────────

    def _on_fix_forge(self) -> None:
        sd = self.edit_sd_path.text().strip()
        if not sd or not os.path.isdir(sd):
            self._log("⚠ Chọn thư mục SD WebUI hợp lệ ở mục 'Tải Model' trước!")
            return
        self.btn_fix_forge.setEnabled(False)
        self.lbl_setup_status.setText("Đang vá lỗi...")
        self._forge_fix_w = ForgeSetupWorker(sd)
        self._forge_fix_w.log_signal.connect(self._log)
        self._forge_fix_w.finished_signal.connect(self._on_fix_done)
        self._forge_fix_w.start()

    def _on_fix_done(self, ok: bool, msg: str) -> None:
        self.btn_fix_forge.setEnabled(True)
        self._log(("✅ " if ok else "❌ ") + msg)
        self.lbl_setup_status.setText(msg)

    def _on_launch_forge(self) -> None:
        sd = self.edit_sd_path.text().strip()
        if not sd or not os.path.isdir(sd):
            self._log("⚠ Chọn thư mục SD WebUI hợp lệ ở mục 'Tải Model' trước!")
            return
        try:
            proc = launch_forge(sd)
            self._log(f"✅ Đã mở SD WebUI Forge (PID {proc.pid})")
            self._log("   Chờ ~30–60 giây → mở http://127.0.0.1:7860")
            self.lbl_setup_status.setText(f"Forge đang chạy (PID {proc.pid})")
        except Exception as e:
            self._log(f"❌ Không chạy được Forge: {e}")
            self.lbl_setup_status.setText(str(e))

    def _on_browse_install_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục cài SD WebUI Forge")
        if folder:
            self.edit_install_dir.setText(folder)

    def _on_fetch_release(self) -> None:
        self.btn_fetch_release.setEnabled(False)
        self.btn_fetch_release.setText("⏳ Đang tải...")
        self.lbl_release_info.setText("Đang kết nối GitHub...")
        self._forge_info_w = ForgeInfoWorker()
        self._forge_info_w.result.connect(self._on_release_info)
        self._forge_info_w.start()

    def _on_release_info(self, ok: bool, msg: str, rows: list) -> None:
        self.btn_fetch_release.setEnabled(True)
        self.btn_fetch_release.setText("🔍 Kiểm Tra Phiên Bản Mới")
        if not ok:
            self._log(f"❌ Không lấy được thông tin release: {msg}")
            self.lbl_release_info.setText(f"Lỗi: {msg}")
            return

        # Filter by CUDA variant
        variant = CUDA_VARIANTS.get(self.combo_cuda.currentText(), "cu121")
        matches = [(n, u, s) for n, u, s in rows if variant in n.lower()]
        if not matches:
            matches = rows  # fallback: show all

        if matches:
            name, url, size_mb = matches[0]
            self._forge_dl_url  = url
            self._forge_dl_name = name
            self.lbl_release_info.setText(
                f"📦 {msg}  |  {name}  ({size_mb:,} MB)"
            )
            self.btn_start_install.setEnabled(True)
            self._log(f"✅ {msg}: {name} ({size_mb:,} MB)")
        else:
            self.lbl_release_info.setText("Không tìm thấy file phù hợp")
            self._log("⚠ Không tìm thấy file .7z phù hợp trong release")

    def _on_start_install(self) -> None:
        dest_dir = self.edit_install_dir.text().strip()
        if not dest_dir or not os.path.isdir(dest_dir):
            self._log("⚠ Chọn thư mục cài đặt hợp lệ trước!")
            return
        if not self._forge_dl_url:
            self._log("⚠ Nhấn 'Kiểm Tra Phiên Bản Mới' trước!")
            return

        z7 = find_7zip()
        if not z7:
            self._log("❌ Cần cài 7-Zip trước khi giải nén: 7-zip.org")
            return

        self.btn_start_install.setEnabled(False)
        self.btn_cancel_install.setEnabled(True)
        self.install_progress.setValue(0)
        self._log(f"⬇ Bắt đầu tải: {self._forge_dl_name}")

        self._forge_dl_w = ForgeDownloadWorker(
            self._forge_dl_url, dest_dir, self._forge_dl_name
        )
        self._forge_dl_w.progress_signal.connect(self._on_install_dl_progress)
        self._forge_dl_w.log_signal.connect(self._log)
        self._forge_dl_w.finished_signal.connect(
            lambda ok, msg, path: self._on_dl_finished_install(ok, msg, path, dest_dir, z7)
        )
        self._forge_dl_w.start()

    def _on_install_dl_progress(self, done: int, total: int) -> None:
        if total > 0:
            pct = int(done * 100 / total)
            self.install_progress.setValue(pct)
            done_mb  = done  // (1024 * 1024)
            total_mb = total // (1024 * 1024)
            self.lbl_setup_status.setText(f"Đang tải: {done_mb}/{total_mb} MB ({pct}%)")

    def _on_dl_finished_install(
        self, ok: bool, msg: str, archive_path: str,
        dest_dir: str, z7: str,
    ) -> None:
        if not ok:
            self._log(f"❌ Tải thất bại: {msg}")
            self.btn_start_install.setEnabled(True)
            self.btn_cancel_install.setEnabled(False)
            return

        # Phase 2: extract
        self._log("📦 Bắt đầu giải nén...")
        self.lbl_setup_status.setText("Đang giải nén...")
        self.install_progress.setRange(0, 0)   # indeterminate

        self._forge_extract_w = ForgeExtractWorker(archive_path, dest_dir, z7)
        self._forge_extract_w.log_signal.connect(self._log)
        self._forge_extract_w.finished_signal.connect(
            lambda ok2, msg2, fp: self._on_extract_done(ok2, msg2, fp)
        )
        self._forge_extract_w.start()

    def _on_extract_done(self, ok: bool, msg: str, forge_path: str) -> None:
        self.install_progress.setRange(0, 100)
        if not ok:
            self._log(f"❌ Giải nén thất bại: {msg}")
            self.btn_start_install.setEnabled(True)
            self.btn_cancel_install.setEnabled(False)
            return

        # Auto-fill SD path
        if forge_path and os.path.isdir(forge_path):
            self.edit_sd_path.setText(forge_path)
            self._log(f"✅ Đặt thư mục SD: {forge_path}")

        # Phase 3: auto-fix
        self._log("🔧 Tự động vá lỗi...")
        self.lbl_setup_status.setText("Đang vá lỗi tự động...")
        self._forge_fix_w = ForgeSetupWorker(forge_path)
        self._forge_fix_w.log_signal.connect(self._log)
        self._forge_fix_w.finished_signal.connect(self._on_install_fix_done)
        self._forge_fix_w.start()

    def _on_install_fix_done(self, ok: bool, msg: str) -> None:
        self.install_progress.setValue(100)
        self.btn_start_install.setEnabled(True)
        self.btn_cancel_install.setEnabled(False)
        self._log(("✅ " if ok else "⚠ ") + msg)
        if ok:
            self._log("🎉 Cài đặt hoàn tất! Nhấn '▶ Chạy SD WebUI' để khởi động.")
            self.lbl_setup_status.setText("Hoàn tất — nhấn ▶ Chạy SD WebUI")
        else:
            self.lbl_setup_status.setText(f"Vá lỗi: {msg}")
        self._refresh_model_status()

    def _on_cancel_install(self) -> None:
        if self._forge_dl_w and self._forge_dl_w.isRunning():
            self._forge_dl_w.stop()
            self._log("⏸ Đã dừng tải")
        self.btn_start_install.setEnabled(True)
        self.btn_cancel_install.setEnabled(False)
        self.install_progress.setRange(0, 100)
        self.install_progress.setValue(0)

    # ──────────────────────────────────────────────────────────────────
    # Slots — Image folder
    # ──────────────────────────────────────────────────────────────────

    def _on_browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu ảnh AI")
        if folder:
            self.edit_folder.setText(folder)
            self._save_settings()

    # ──────────────────────────────────────────────────────────────────
    # Slots — Image generation
    # ──────────────────────────────────────────────────────────────────

    def _on_gen_start(self) -> None:
        folder = self.edit_folder.text().strip()
        if not folder:
            self._log("⚠ Chọn thư mục lưu ảnh trước!")
            return

        os.makedirs(folder, exist_ok=True)
        w, h  = SIZES.get(self.combo_size.currentText(), (512, 512))
        count = self.spin_count.value()
        is_local = self.combo_source.currentData() == "local"

        rand_kwargs = dict(
            random_age          = self.chk_age.isChecked(),
            random_hair         = self.chk_hair.isChecked(),
            random_hair_color   = self.chk_hair_color.isChecked(),
            random_glasses      = self.chk_glasses.isChecked(),
            random_expr         = self.chk_expr.isChecked(),
            random_clothes      = self.chk_clothes.isChecked(),
            random_light        = self.chk_light.isChecked(),
            random_bg           = self.chk_bg.isChecked(),
            random_skin         = self.chk_skin.isChecked(),
            random_accessories  = self.chk_accessories.isChecked(),
            random_preset       = self.chk_rand_preset.isChecked(),
        )

        if is_local:
            self._gen_worker = AIGeneratorWorker(
                folder     = folder,
                count      = count,
                sd_url     = self.edit_sd_url.text().strip(),
                preset_key = self.combo_preset.currentData(),
                width      = w,
                height     = h,
                steps      = self.spin_steps.value(),
                cfg_scale  = self.spin_cfg.value(),
                sampler    = self.combo_sampler.currentText(),
                **rand_kwargs,
            )
        else:
            model_id = STABLEHORDE_MODELS.get(
                self.combo_poll_model.currentText(), "Realistic Vision"
            )
            self._gen_worker = StableHordeWorker(
                folder     = folder,
                count      = count,
                preset_key = self.combo_preset.currentData(),
                width      = w,
                height     = h,
                steps      = self.spin_steps.value(),
                cfg_scale  = self.spin_cfg.value(),
                model      = model_id,
                api_key    = self.edit_horde_key.text().strip() or "0000000000",
                **rand_kwargs,
            )

        self._gen_worker.progress_signal.connect(self._on_gen_progress)
        self._gen_worker.log_signal.connect(self._log)
        self._gen_worker.finished_signal.connect(self._on_gen_finished)
        self._gen_worker.start()

        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.gen_progress.setRange(0, count)
        self.gen_progress.setValue(0)
        self.lbl_gen_status.setText(f"Đang tạo 0/{count}...")
        self._save_settings()

    def _on_gen_stop(self) -> None:
        if self._gen_worker and self._gen_worker.isRunning():
            self._gen_worker.stop()
            self._log("⏸ Đang dừng sau ảnh hiện tại...")

    def _on_gen_progress(self, done: int, total: int) -> None:
        self.gen_progress.setValue(done)
        self.lbl_gen_status.setText(f"Đang tạo {done}/{total}...")

    def _on_gen_finished(self, ok: bool, msg: str) -> None:
        self._log(("✅ " if ok else "ℹ ") + msg)
        self.lbl_gen_status.setText(msg)
        self.gen_progress.setValue(self.gen_progress.maximum())
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
