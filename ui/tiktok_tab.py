"""
tiktok_tab.py - Tab cấu hình TikTok + HTTP API server
"""
from __future__ import annotations

import os
from typing import Optional

from PyQt6.QtCore import Qt, QSettings, QTimer
from PyQt6.QtWidgets import (
    QCheckBox,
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

from core.age_filter import AgeModelWorker, cv2_available, models_cached, load_models, is_ready
from core.device_manager import DeviceManager
from core.http_server import VideoServerWorker, IMAGE_EXTS
from core.image_downloader import ImageDownloadWorker
from core.logger import logger

_SETTINGS_KEY = "IphoneSSHManager/TikTokTab"


class TikTokTab(QWidget):
    """Tab cấu hình nuôi TikTok + API server video."""

    def __init__(self, device_manager: DeviceManager) -> None:
        super().__init__()
        self.dm           = device_manager
        self._srv_worker:   Optional[VideoServerWorker]   = None
        self._img_worker:   Optional[ImageDownloadWorker] = None
        self._age_worker:   Optional[AgeModelWorker]      = None
        self._server_url    = ""
        self._ai_img_folder = ""

        # Timer kiểm tra số lượng ảnh mỗi 30s
        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(30_000)
        self._auto_timer.timeout.connect(self._check_auto_download)

        self._build_ui()
        self._load_settings()

    # ──────────────────────────────────────────────────────────────────
    # Build UI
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
        lay.addWidget(self._build_config_group())
        lay.addWidget(self._build_server_group())
        lay.addWidget(self._build_image_group())
        lay.addWidget(self._build_log_group())

        scroll.setWidget(content)
        root.addWidget(scroll)

    # ── GroupBox: Cấu hình hành động ────────────────────────────────

    def _build_config_group(self) -> QGroupBox:
        grp = QGroupBox("⚙ Cấu hình hành động")
        lay = QVBoxLayout(grp)
        lay.setSpacing(8)

        # Lướt Newfeed
        row = QHBoxLayout()
        self.chk_browse = QCheckBox("Lướt Newfeed")
        self.chk_browse.setChecked(True)
        self.chk_browse.setFixedWidth(140)
        self.spin_browse_min = QSpinBox()
        self.spin_browse_min.setRange(5, 3600)
        self.spin_browse_min.setValue(30)
        self.spin_browse_min.setSuffix(" giây")
        self.spin_browse_min.setFixedWidth(110)
        self.spin_browse_max = QSpinBox()
        self.spin_browse_max.setRange(5, 3600)
        self.spin_browse_max.setValue(120)
        self.spin_browse_max.setSuffix(" giây")
        self.spin_browse_max.setFixedWidth(110)
        row.addWidget(self.chk_browse)
        row.addStretch()
        row.addWidget(QLabel("Min:"))
        row.addWidget(self.spin_browse_min)
        row.addWidget(QLabel("Max:"))
        row.addWidget(self.spin_browse_max)
        lay.addLayout(row)

        # Tym Video
        row2 = QHBoxLayout()
        self.chk_like = QCheckBox("Tym Video")
        self.chk_like.setChecked(True)
        self.chk_like.setFixedWidth(140)
        self.spin_like = QSpinBox()
        self.spin_like.setRange(0, 9999)
        self.spin_like.setValue(10)
        self.spin_like.setFixedWidth(90)
        row2.addWidget(self.chk_like)
        row2.addStretch()
        row2.addWidget(QLabel("Số lượng:"))
        row2.addWidget(self.spin_like)
        lay.addLayout(row2)

        # Follow Newfeed
        row3 = QHBoxLayout()
        self.chk_follow = QCheckBox("Follow Newfeed")
        self.chk_follow.setChecked(True)
        self.chk_follow.setFixedWidth(140)
        self.spin_follow = QSpinBox()
        self.spin_follow.setRange(0, 9999)
        self.spin_follow.setValue(5)
        self.spin_follow.setFixedWidth(90)
        row3.addWidget(self.chk_follow)
        row3.addStretch()
        row3.addWidget(QLabel("Số lượng:"))
        row3.addWidget(self.spin_follow)
        lay.addLayout(row3)

        # Upload Video
        row4 = QHBoxLayout()
        self.chk_upload = QCheckBox("Upload Video")
        self.chk_upload.setChecked(False)
        self.chk_upload.setFixedWidth(140)
        self.spin_upload = QSpinBox()
        self.spin_upload.setRange(0, 9999)
        self.spin_upload.setValue(3)
        self.spin_upload.setFixedWidth(90)
        row4.addWidget(self.chk_upload)
        row4.addStretch()
        row4.addWidget(QLabel("Số lượng:"))
        row4.addWidget(self.spin_upload)
        lay.addLayout(row4)

        for chk in (self.chk_browse, self.chk_like, self.chk_follow, self.chk_upload):
            chk.stateChanged.connect(self._push_config)
        for spn in (self.spin_browse_min, self.spin_browse_max,
                    self.spin_like, self.spin_follow, self.spin_upload):
            spn.valueChanged.connect(self._push_config)

        return grp

    # ── GroupBox: API Server ─────────────────────────────────────────

    def _build_server_group(self) -> QGroupBox:
        grp = QGroupBox("🌐 API Server (HTTP local)")
        lay = QVBoxLayout(grp)
        lay.setSpacing(7)

        # Thư mục video
        folder_row = QHBoxLayout()
        lbl = QLabel("Thư mục video:")
        lbl.setFixedWidth(105)
        self.edit_folder = QLineEdit()
        self.edit_folder.setPlaceholderText("Chọn thư mục chứa file video...")
        self.btn_browse = QPushButton("📂 Chọn")
        self.btn_browse.setProperty("class", "secondary")
        self.btn_browse.setFixedWidth(80)
        folder_row.addWidget(lbl)
        folder_row.addWidget(self.edit_folder, 1)
        folder_row.addWidget(self.btn_browse)
        lay.addLayout(folder_row)

        # Port + Bật/Tắt + trạng thái
        ctrl_row = QHBoxLayout()
        lbl_port = QLabel("Port:")
        lbl_port.setFixedWidth(38)
        self.spin_port = QSpinBox()
        self.spin_port.setRange(1024, 65535)
        self.spin_port.setValue(8765)
        self.spin_port.setFixedWidth(80)
        self.btn_toggle = QPushButton("▶ Bật server")
        self.btn_toggle.setProperty("class", "success")
        self.btn_toggle.setFixedWidth(115)
        self.lbl_status = QLabel("● Chưa bật")
        self.lbl_status.setStyleSheet("color: #6c7086;")
        ctrl_row.addWidget(lbl_port)
        ctrl_row.addWidget(self.spin_port)
        ctrl_row.addWidget(self.btn_toggle)
        ctrl_row.addWidget(self.lbl_status)
        ctrl_row.addStretch()
        lay.addLayout(ctrl_row)

        def _ep_row(tag: str, attr: str):
            r = QHBoxLayout()
            lbl_tag = QLabel(tag)
            lbl_tag.setMinimumWidth(75)
            lbl_tag.setMaximumWidth(90)
            lbl_tag.setProperty("class", "subtitle")
            url_lbl = QLabel("—")
            url_lbl.setStyleSheet("color: #89b4fa; font-family: monospace;")
            url_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            setattr(self, attr, url_lbl)
            r.addWidget(lbl_tag)
            r.addWidget(url_lbl, 1)
            return r

        lay.addLayout(_ep_row("Config :",   "lbl_url_config"))
        lay.addLayout(_ep_row("Videos :",   "lbl_url_videos"))
        lay.addLayout(_ep_row("Random :",   "lbl_url_random"))
        lay.addLayout(_ep_row("History :",  "lbl_url_history"))
        lay.addLayout(_ep_row("File :",     "lbl_url_file"))
        lay.addLayout(_ep_row("Img TPDE:",  "lbl_url_img_tpde"))
        lay.addLayout(_ep_row("Img AI:",    "lbl_url_img_ai"))

        hint = QLabel("💡 Đảm bảo iPhone và máy tính cùng mạng LAN.")
        hint.setProperty("class", "subtitle")
        lay.addWidget(hint)

        self.btn_browse.clicked.connect(self._on_browse_folder)
        self.btn_toggle.clicked.connect(self._on_server_toggle)

        return grp

    # ── GroupBox: Ảnh ───────────────────────────────────────────────

    def _build_image_group(self) -> QGroupBox:
        grp = QGroupBox("🖼 Ảnh Avatar (2 nguồn → /api/images/next)")
        lay = QVBoxLayout(grp)
        lay.setSpacing(6)
        lay.setContentsMargins(10, 10, 10, 10)

        # ── Nguồn 1: thispersondoesnotexist.com ──────────────────────
        lbl_src1 = QLabel("📥 Nguồn 1 — thispersondoesnotexist.com")
        lbl_src1.setStyleSheet("font-weight: bold; color: #89dceb;")
        lay.addWidget(lbl_src1)

        # Thư mục ảnh TPDE
        folder_row = QHBoxLayout()
        lbl = QLabel("Thư mục lưu:")
        lbl.setFixedWidth(105)
        self.edit_img_folder = QLineEdit()
        self.edit_img_folder.setPlaceholderText("Chọn thư mục lưu ảnh tải về...")
        self.edit_img_folder.setReadOnly(True)
        btn_browse_img = QPushButton("📂 Chọn")
        btn_browse_img.setProperty("class", "secondary")
        btn_browse_img.setFixedWidth(80)
        folder_row.addWidget(lbl)
        folder_row.addWidget(self.edit_img_folder, 1)
        folder_row.addWidget(btn_browse_img)
        lay.addLayout(folder_row)

        # Số lượng + nút tải
        dl_row = QHBoxLayout()
        dl_row.setSpacing(6)
        lbl_count = QLabel("Số lượng:")
        lbl_count.setFixedWidth(70)
        self.spin_img_count = QSpinBox()
        self.spin_img_count.setRange(1, 10_000)
        self.spin_img_count.setValue(100)
        self.spin_img_count.setFixedWidth(90)
        lbl_workers = QLabel("Workers:")
        lbl_workers.setFixedWidth(60)
        self.spin_img_workers = QSpinBox()
        self.spin_img_workers.setRange(1, 8)
        self.spin_img_workers.setValue(4)
        self.spin_img_workers.setFixedWidth(55)
        self.spin_img_workers.setToolTip(
            "Số luồng tải song song. Nên để 2–4 để tránh bị giới hạn request."
        )
        self.btn_img_download = QPushButton("⬇ Tải ảnh")
        self.btn_img_download.setProperty("class", "success")
        self.btn_img_download.setFixedWidth(100)
        self.btn_img_stop = QPushButton("⏹ Dừng")
        self.btn_img_stop.setProperty("class", "danger")
        self.btn_img_stop.setFixedWidth(80)
        self.btn_img_stop.setEnabled(False)
        self.lbl_img_status = QLabel("Sẵn sàng")
        self.lbl_img_status.setProperty("class", "subtitle")
        dl_row.addWidget(lbl_count)
        dl_row.addWidget(self.spin_img_count)
        dl_row.addWidget(lbl_workers)
        dl_row.addWidget(self.spin_img_workers)
        dl_row.addWidget(self.btn_img_download)
        dl_row.addWidget(self.btn_img_stop)
        dl_row.addWidget(self.lbl_img_status, 1)
        lay.addLayout(dl_row)

        # Proxy list
        lbl_proxy = QLabel("Proxy list (host:port:user:pass — mỗi dòng 1 proxy):")
        lbl_proxy.setProperty("class", "subtitle")
        lay.addWidget(lbl_proxy)
        self.edit_proxy = QPlainTextEdit()
        self.edit_proxy.setPlaceholderText(
            "192.168.1.1:8080:user:pass\n"
            "10.0.0.2:3128\n"
            "socks5://user:pass@proxy.example.com:1080\n"
            "(để trống nếu không dùng proxy)"
        )
        self.edit_proxy.setFixedHeight(72)
        lay.addWidget(self.edit_proxy)

        # Tự động tải khi gần hết
        auto_row = QHBoxLayout()
        auto_row.setSpacing(6)
        self.chk_auto_dl = QCheckBox("Tự động tải khi còn <")
        self.spin_auto_threshold = QSpinBox()
        self.spin_auto_threshold.setRange(1, 9999)
        self.spin_auto_threshold.setValue(20)
        self.spin_auto_threshold.setFixedWidth(75)
        lbl_unit = QLabel("ảnh  (kiểm tra mỗi 30s)")
        lbl_unit.setProperty("class", "subtitle")
        auto_row.addWidget(self.chk_auto_dl)
        auto_row.addWidget(self.spin_auto_threshold)
        auto_row.addWidget(lbl_unit)
        auto_row.addStretch()
        lay.addLayout(auto_row)

        # Progress bar — ẩn khi không tải, hiện khi đang tải
        self.img_progress = QProgressBar()
        self.img_progress.setRange(0, 100)
        self.img_progress.setValue(0)
        self.img_progress.setFixedHeight(14)
        self.img_progress.setTextVisible(False)
        self.img_progress.setVisible(False)
        lay.addWidget(self.img_progress)

        # ── Lọc độ tuổi ──────────────────────────────────────────────
        age_row = QHBoxLayout()
        age_row.setSpacing(6)
        self.chk_age_filter = QCheckBox("🔞 Lọc độ tuổi")
        self.chk_age_filter.setToolTip(
            "Dùng AI để ước tính tuổi khuôn mặt\n"
            "Chỉ lưu ảnh có độ tuổi trong khoảng đã chọn"
        )
        lbl_age_from = QLabel("từ")
        self.spin_min_age = QSpinBox()
        self.spin_min_age.setRange(1, 100)
        self.spin_min_age.setValue(18)
        self.spin_min_age.setSuffix(" tuổi")
        self.spin_min_age.setFixedWidth(80)
        lbl_age_to = QLabel("đến")
        self.spin_max_age = QSpinBox()
        self.spin_max_age.setRange(1, 100)
        self.spin_max_age.setValue(35)
        self.spin_max_age.setSuffix(" tuổi")
        self.spin_max_age.setFixedWidth(80)
        age_row.addWidget(self.chk_age_filter)
        age_row.addWidget(lbl_age_from)
        age_row.addWidget(self.spin_min_age)
        age_row.addWidget(lbl_age_to)
        age_row.addWidget(self.spin_max_age)
        age_row.addStretch()
        lay.addLayout(age_row)

        # Model status row
        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        self.btn_dl_age_model = QPushButton("⬇ Tải Model Lọc Tuổi (~29MB)")
        self.btn_dl_age_model.setProperty("class", "secondary")
        self.btn_dl_age_model.setFixedHeight(26)
        self.lbl_age_model_status = QLabel("")
        self.lbl_age_model_status.setProperty("class", "subtitle")
        model_row.addWidget(self.btn_dl_age_model)
        model_row.addWidget(self.lbl_age_model_status, 1)
        lay.addLayout(model_row)

        self.chk_age_filter.stateChanged.connect(self._on_age_filter_toggled)
        self.btn_dl_age_model.clicked.connect(self._on_dl_age_model)

        # Cập nhật trạng thái model ngay khi mở tab
        self._refresh_age_model_status()

        # ── Nguồn 2: Ảnh AI gen từ tab AI Image ─────────────────────
        sep = QLabel()
        sep.setFixedHeight(1)
        sep.setStyleSheet("background: #45475a;")
        lay.addWidget(sep)

        lbl_src2 = QLabel("🤖 Nguồn 2 — Ảnh AI (từ tab AI Image)")
        lbl_src2.setStyleSheet("font-weight: bold; color: #a6e3a1;")
        lay.addWidget(lbl_src2)

        ai_folder_row = QHBoxLayout()
        lbl_ai = QLabel("Thư mục AI:")
        lbl_ai.setFixedWidth(105)
        self.edit_ai_img_folder = QLineEdit()
        self.edit_ai_img_folder.setPlaceholderText("Chọn thư mục output của tab AI Image...")
        self.edit_ai_img_folder.setReadOnly(True)
        self.btn_browse_ai = QPushButton("📂 Chọn")
        self.btn_browse_ai.setProperty("class", "secondary")
        self.btn_browse_ai.setFixedWidth(80)
        ai_folder_row.addWidget(lbl_ai)
        ai_folder_row.addWidget(self.edit_ai_img_folder, 1)
        ai_folder_row.addWidget(self.btn_browse_ai)
        lay.addLayout(ai_folder_row)

        ai_info_row = QHBoxLayout()
        self.lbl_ai_count = QLabel("Sẵn sàng nhận ảnh AI")
        self.lbl_ai_count.setProperty("class", "subtitle")
        ai_info_row.addWidget(self.lbl_ai_count)
        ai_info_row.addStretch()
        lay.addLayout(ai_info_row)

        btn_browse_img.clicked.connect(self._on_img_browse_folder)
        self.btn_img_download.clicked.connect(self._on_img_download)
        self.btn_img_stop.clicked.connect(self._on_img_stop)
        self.chk_auto_dl.stateChanged.connect(self._on_auto_dl_toggled)
        self.btn_browse_ai.clicked.connect(self._on_ai_img_browse_folder)

        return grp

    # ── GroupBox: Log ────────────────────────────────────────────────

    def _build_log_group(self) -> QGroupBox:
        grp = QGroupBox("📋 Kết quả")
        lay = QVBoxLayout(grp)
        lay.setContentsMargins(6, 6, 6, 6)
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumBlockCount(600)
        self.log_edit.setMinimumHeight(160)
        self.log_edit.setPlaceholderText(
            "/api/config              → lấy cấu hình TikTok (JSON)\n"
            "/api/videos             → danh sách video\n"
            "/api/videos/random      → POST {\"username\":\"...\"} → tải video chưa gửi\n"
            "/api/videos/history     → lịch sử video theo username\n"
            "/api/videos/<filename>  → tải file video cụ thể\n"
            "/api/images/next        → lấy 1 ảnh và xóa khỏi folder"
        )
        lay.addWidget(self.log_edit)
        return grp

    # ──────────────────────────────────────────────────────────────────
    # Settings (QSettings)
    # ──────────────────────────────────────────────────────────────────

    def _load_settings(self) -> None:
        s = QSettings(_SETTINGS_KEY, "")

        # Thư mục video
        vfolder = s.value("video_folder", "")
        if vfolder and os.path.isdir(vfolder):
            self.edit_folder.setText(vfolder)
            VideoServerWorker.push_folder(vfolder)

        # Thư mục ảnh TPDE — luôn hiển thị path cũ; chỉ push nếu còn tồn tại
        ifolder = s.value("img_folder", "")
        if ifolder:
            self.edit_img_folder.setText(ifolder)
            if os.path.isdir(ifolder):
                VideoServerWorker.push_image_folder(ifolder)

        # Thư mục ảnh AI — tương tự
        ai_folder = s.value("ai_img_folder", "")
        if ai_folder:
            self._ai_img_folder = ai_folder
            self.edit_ai_img_folder.setText(ai_folder)
            if os.path.isdir(ai_folder):
                VideoServerWorker.push_ai_image_folder(ai_folder)
                self._refresh_ai_count(ai_folder)

        # Port
        self.spin_port.setValue(int(s.value("port", 8765)))

        self.spin_img_count.setValue(int(s.value("img_count", 100)))
        self.spin_img_workers.setValue(min(8, int(s.value("img_workers", 4))))
        self.edit_proxy.setPlainText(s.value("img_proxy", ""))
        # Tự động tải
        auto_enabled = s.value("auto_dl_enabled", "false") == "true"
        self.spin_auto_threshold.setValue(int(s.value("auto_threshold", 20)))
        self.chk_auto_dl.setChecked(auto_enabled)
        # Lọc tuổi
        self.chk_age_filter.setChecked(s.value("age_filter", "false") == "true")
        self.spin_min_age.setValue(int(s.value("age_min", 18)))
        self.spin_max_age.setValue(int(s.value("age_max", 35)))
        self.spin_min_age.setEnabled(self.chk_age_filter.isChecked())
        self.spin_max_age.setEnabled(self.chk_age_filter.isChecked())

    def _save_settings(self) -> None:
        s = QSettings(_SETTINGS_KEY, "")
        s.setValue("video_folder",    self.edit_folder.text())
        s.setValue("img_folder",      self.edit_img_folder.text())
        s.setValue("ai_img_folder",   self.edit_ai_img_folder.text())
        s.setValue("port",            self.spin_port.value())
        s.setValue("img_count",       self.spin_img_count.value())
        s.setValue("img_workers",     self.spin_img_workers.value())
        s.setValue("img_proxy",       self.edit_proxy.toPlainText())
        s.setValue("auto_dl_enabled", "true" if self.chk_auto_dl.isChecked() else "false")
        s.setValue("auto_threshold",  self.spin_auto_threshold.value())
        s.setValue("age_filter",      "true" if self.chk_age_filter.isChecked() else "false")
        s.setValue("age_min",         self.spin_min_age.value())
        s.setValue("age_max",         self.spin_max_age.value())

    # ──────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────

    def refresh_devices(self) -> None:
        pass

    def shutdown(self) -> None:
        self._auto_timer.stop()
        self._save_settings()
        if self._srv_worker and self._srv_worker.isRunning():
            self._srv_worker.stop()
            self._srv_worker.wait(2000)
        if self._img_worker and self._img_worker.isRunning():
            self._img_worker.stop()
            self._img_worker.wait(2000)
        if hasattr(self, "_age_worker") and self._age_worker and self._age_worker.isRunning():
            self._age_worker.wait(3000)

    # ──────────────────────────────────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────────────────────────────────

    def _log(self, text: str) -> None:
        self.log_edit.appendPlainText(text)
        logger.info(f"[TikTok] {text}")

    def _build_config(self) -> dict:
        return {
            "browse": {
                "enabled":  self.chk_browse.isChecked(),
                "min_time": self.spin_browse_min.value(),
                "max_time": self.spin_browse_max.value(),
            },
            "like":   {"enabled": self.chk_like.isChecked(),   "count": self.spin_like.value()},
            "follow": {"enabled": self.chk_follow.isChecked(), "count": self.spin_follow.value()},
            "upload": {
                "enabled":    self.chk_upload.isChecked(),
                "count":      self.spin_upload.value(),
                "server_url": self._server_url,
            },
        }

    def _push_config(self, *_) -> None:
        VideoServerWorker.push_config(self._build_config())

    def _set_btn_style(self, btn: QPushButton, cls: str) -> None:
        btn.setProperty("class", cls)
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _count_images(self) -> int:
        folder = self.edit_img_folder.text().strip()
        if not folder or not os.path.isdir(folder):
            return 0
        return sum(
            1 for f in os.listdir(folder)
            if os.path.isfile(os.path.join(folder, f))
            and os.path.splitext(f)[1].lower() in IMAGE_EXTS
            and not f.endswith(".serving")
        )

    # ──────────────────────────────────────────────────────────────────
    # Server slots
    # ──────────────────────────────────────────────────────────────────

    def _on_browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa video")
        if folder:
            self.edit_folder.setText(folder)
            VideoServerWorker.push_folder(folder)
            self._save_settings()

    def _on_server_toggle(self) -> None:
        if self._srv_worker and self._srv_worker.isRunning():
            self._srv_worker.stop()
        else:
            self._start_server()

    def _start_server(self) -> None:
        folder = self.edit_folder.text().strip()
        if not folder or not os.path.isdir(folder):
            self._log("⚠ Chọn thư mục video hợp lệ trước khi bật server!")
            return

        # Đồng bộ image folder vào server mỗi lần bật
        img_folder = self.edit_img_folder.text().strip()
        ai_folder  = self.edit_ai_img_folder.text().strip()
        VideoServerWorker.push_image_folder(img_folder)
        VideoServerWorker.push_ai_image_folder(ai_folder)
        self._log(f"📂 Nguồn 1 (TPDE): {img_folder or '(chưa chọn)'}")
        self._log(f"📂 Nguồn 2 (AI):   {ai_folder  or '(chưa chọn)'}")

        VideoServerWorker.push_config(self._build_config())
        VideoServerWorker.push_folder(folder)

        self._srv_worker = VideoServerWorker(folder, self.spin_port.value())
        self._srv_worker.started_signal.connect(self._on_started)
        self._srv_worker.stopped_signal.connect(self._on_stopped)
        self._srv_worker.error_signal.connect(self._on_error)
        self._srv_worker.start()

        self.btn_toggle.setEnabled(False)
        self.lbl_status.setText("⏳ Đang khởi động...")
        self.lbl_status.setStyleSheet("color: #fab387;")
        self._save_settings()

    def _on_started(self, host: str, port: int) -> None:
        base = f"http://{host}:{port}"
        self._server_url = base + "/"

        self.lbl_url_config.setText(f"GET   {base}/api/config")
        self.lbl_url_videos.setText(f"GET   {base}/api/videos")
        self.lbl_url_random.setText(f"POST  {base}/api/videos/random")
        self.lbl_url_history.setText(f"GET   {base}/api/videos/history")
        self.lbl_url_file.setText(f"GET   {base}/api/videos/<tên_file>")
        self.lbl_url_img_tpde.setText(f"GET   {base}/api/images/next/tpde")
        self.lbl_url_img_ai.setText(f"GET   {base}/api/images/next/ai")

        self.lbl_status.setText("● Đang chạy")
        self.lbl_status.setStyleSheet("color: #a6e3a1; font-weight: bold;")
        self._set_btn_style(self.btn_toggle, "danger")
        self.btn_toggle.setText("⏹ Tắt server")
        self.btn_toggle.setEnabled(True)
        self.spin_port.setEnabled(False)

        self._log(f"✅ Server đang chạy tại {base}")
        self._log(f"   GET   /api/config            → cấu hình TikTok")
        self._log(f"   GET   /api/videos            → danh sách video")
        self._log(f"   POST  /api/videos/random     → video chưa gửi cho username")
        self._log(f"   GET   /api/videos/history    → lịch sử theo username")
        self._log(f"   GET   /api/videos/<filename> → tải file cụ thể")
        self._log(f"   GET   /api/images/next/tpde  → lấy ảnh từ thispersondoesnotexist")
        self._log(f"   GET   /api/images/next/ai    → lấy ảnh từ nguồn AI gen")

    def _on_stopped(self) -> None:
        self._server_url = ""
        for lbl in (self.lbl_url_config, self.lbl_url_videos, self.lbl_url_random,
                    self.lbl_url_history, self.lbl_url_file,
                    self.lbl_url_img_tpde, self.lbl_url_img_ai):
            lbl.setText("—")
        self.lbl_status.setText("● Chưa bật")
        self.lbl_status.setStyleSheet("color: #6c7086;")
        self._set_btn_style(self.btn_toggle, "success")
        self.btn_toggle.setText("▶ Bật server")
        self.btn_toggle.setEnabled(True)
        self.spin_port.setEnabled(True)
        self._log("⏹ Server đã tắt.")

    def _on_error(self, msg: str) -> None:
        self._log(f"❌ {msg}")
        self.lbl_status.setText("❌ Lỗi")
        self.lbl_status.setStyleSheet("color: #f38ba8;")
        self.btn_toggle.setEnabled(True)
        self.spin_port.setEnabled(True)

    # ──────────────────────────────────────────────────────────────────
    # Image slots
    # ──────────────────────────────────────────────────────────────────

    def _on_img_browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu ảnh")
        if folder:
            self.edit_img_folder.setText(folder)
            VideoServerWorker.push_image_folder(folder)
            self._save_settings()
            self._log(f"📂 Nguồn 1 đã cập nhật: {folder}")

    def _on_ai_img_browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục ảnh AI (output của tab AI Image)")
        if folder:
            self._ai_img_folder = folder
            self.edit_ai_img_folder.setText(folder)
            VideoServerWorker.push_ai_image_folder(folder)
            self._refresh_ai_count(folder)
            self._save_settings()
            self._log(f"📂 Nguồn 2 đã cập nhật: {folder}")

    def _refresh_ai_count(self, folder: str) -> None:
        if not folder or not os.path.isdir(folder):
            self.lbl_ai_count.setText("Thư mục không tồn tại")
            return
        count = sum(
            1 for f in os.listdir(folder)
            if os.path.isfile(os.path.join(folder, f))
            and os.path.splitext(f)[1].lower() in IMAGE_EXTS
            and not f.endswith(".serving")
        )
        self.lbl_ai_count.setText(f"{count} ảnh AI sẵn sàng trong folder")

    def _on_img_download(self) -> None:
        folder = self.edit_img_folder.text().strip()
        if not folder:
            self._log("⚠ Chọn thư mục lưu ảnh trước!")
            return

        os.makedirs(folder, exist_ok=True)
        VideoServerWorker.push_image_folder(folder)

        count      = self.spin_img_count.value()
        use_filter = self.chk_age_filter.isChecked()
        self._img_worker = ImageDownloadWorker(
            folder      = folder,
            count       = count,
            max_workers = self.spin_img_workers.value(),
            filter_age  = use_filter,
            min_age     = self.spin_min_age.value(),
            max_age     = self.spin_max_age.value(),
            proxy_list  = self.edit_proxy.toPlainText().splitlines(),
        )
        if use_filter:
            self._log(
                f"🔞 Lọc tuổi bật: chỉ giữ ảnh {self.spin_min_age.value()}–{self.spin_max_age.value()} tuổi"
            )
        self._img_worker.progress_signal.connect(self._on_img_progress)
        self._img_worker.log_signal.connect(self._log)
        self._img_worker.finished_signal.connect(self._on_img_finished)
        self._img_worker.start()

        self.btn_img_download.setEnabled(False)
        self.btn_img_stop.setEnabled(True)
        self.img_progress.setValue(0)
        self.img_progress.setRange(0, count)
        self.img_progress.setVisible(True)
        self.lbl_img_status.setText(f"Đang tải 0/{count}...")

    def _on_img_stop(self) -> None:
        if self._img_worker and self._img_worker.isRunning():
            self._img_worker.stop()

    def _on_img_progress(self, done: int, total: int) -> None:
        self.img_progress.setValue(done)
        self.lbl_img_status.setText(f"Đang tải {done}/{total}...")

    def _on_img_finished(self, ok: bool, msg: str) -> None:
        self._log(("✅ " if ok else "⚠ ") + msg)
        self.lbl_img_status.setText(msg)
        self.img_progress.setVisible(False)
        self.btn_img_download.setEnabled(True)
        self.btn_img_stop.setEnabled(False)

    # ──────────────────────────────────────────────────────────────────
    # Age filter slots
    # ──────────────────────────────────────────────────────────────────

    def _refresh_age_model_status(self) -> None:
        if not cv2_available():
            self.lbl_age_model_status.setText("⚠ Chưa có opencv — nhấn để cài tự động")
            self.lbl_age_model_status.setStyleSheet("color: #fab387; font-size: 11px;")
            self.btn_dl_age_model.setEnabled(True)   # cho phép bấm để auto-install
        elif is_ready():
            self.lbl_age_model_status.setText("✅ Model sẵn sàng")
            self.lbl_age_model_status.setStyleSheet("color: #a6e3a1; font-size: 11px;")
            self.btn_dl_age_model.setEnabled(False)
        elif models_cached():
            self.lbl_age_model_status.setText("Model đã tải — nhấn để load vào RAM")
            self.lbl_age_model_status.setStyleSheet("color: #fab387; font-size: 11px;")
        else:
            self.lbl_age_model_status.setText("Chưa có model (~29MB, tải 1 lần)")
            self.lbl_age_model_status.setStyleSheet("color: #6c7086; font-size: 11px;")

    def _on_age_filter_toggled(self, state: int) -> None:
        enabled = bool(state)
        self.spin_min_age.setEnabled(enabled)
        self.spin_max_age.setEnabled(enabled)
        if enabled and not is_ready():
            # Tự động tải/load model khi bật lọc
            self._on_dl_age_model()

    def _on_dl_age_model(self) -> None:
        if is_ready():
            self._log("✅ Model lọc tuổi đã sẵn sàng rồi")
            return

        self.btn_dl_age_model.setEnabled(False)
        if not cv2_available():
            self.lbl_age_model_status.setText("⏳ Đang cài opencv + tải model...")
        else:
            self.lbl_age_model_status.setText("⏳ Đang tải model...")
        self.lbl_age_model_status.setStyleSheet("color: #fab387; font-size: 11px;")

        self._age_worker = AgeModelWorker()
        self._age_worker.log_signal.connect(self._log)
        self._age_worker.finished_signal.connect(self._on_age_model_done)
        self._age_worker.start()

    def _on_age_model_done(self, ok: bool, msg: str) -> None:
        self._log(msg)
        self._refresh_age_model_status()

    # ──────────────────────────────────────────────────────────────────
    # Auto-download
    # ──────────────────────────────────────────────────────────────────

    def _on_auto_dl_toggled(self, state: int) -> None:
        checked = bool(state)
        if checked:
            self._auto_timer.start()
            count = self._count_images()
            self._log(f"🔄 Tự động tải bật — hiện có {count} ảnh trong folder")
        else:
            self._auto_timer.stop()
        self._save_settings()

    def _check_auto_download(self) -> None:
        """Gọi mỗi 30s. Nếu số ảnh < ngưỡng → tự động tải thêm."""
        if not self.chk_auto_dl.isChecked():
            return
        if self._img_worker and self._img_worker.isRunning():
            return   # đang tải rồi, chờ

        count     = self._count_images()
        threshold = self.spin_auto_threshold.value()

        if count < threshold:
            dl_count = self.spin_img_count.value()
            self._log(
                f"🔄 Tự động tải: còn {count} ảnh (< {threshold}) "
                f"→ bắt đầu tải thêm {dl_count} ảnh..."
            )
            self._on_img_download()
