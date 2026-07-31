"""
viewphone_tab.py — Tab ViewPhone: xem và điều khiển nhiều iPhone qua TrollVNC
Layout: 10 màn hình / trang (2 hàng × 5 cột), phân trang, sync input
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import unicodedata
from collections import deque
from typing import Optional

from PyQt6.QtCore import (
    Qt, QSettings, QTimer, pyqtSignal, QSize, QPoint, QRect, QEvent
)
from PyQt6.QtGui import (
    QPixmap, QCursor, QMouseEvent, QKeyEvent, QPainter,
    QKeySequence, QShortcut,
)
from PyQt6.QtCore import QSize
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QLineEdit, QFrame, QScrollArea,
    QDialog, QFormLayout, QSpinBox,
    QMessageBox, QSizePolicy, QGroupBox, QTextEdit,
    QSplitter, QStackedWidget, QRubberBand,
)


class _FrameLabel(QLabel):
    """
    QLabel chuyên dùng hiển thị VNC frame.
    Override sizeHint() → cố định → không bao giờ làm layout thay đổi kích thước
    dù pixmap có kích thước bao nhiêu đi nữa (tránh feedback-loop scroll lớn dần).
    """
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._frame: Optional[QPixmap] = None
        self._click_callback = None

    def set_frame(self, frame: QPixmap) -> None:
        self._frame = frame
        self.update()

    def clear_frame(self) -> None:
        self._frame = None
        self.update()

    def paintEvent(self, event) -> None:
        if not self._frame or self._frame.isNull():
            super().paintEvent(event)
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        target = self._frame.size()
        target.scale(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        x = (self.width() - target.width()) // 2
        y = (self.height() - target.height()) // 2
        painter.drawPixmap(x, y, target.width(), target.height(), self._frame)

    def sizeHint(self) -> QSize:
        return QSize(170, 278)

    def minimumSizeHint(self) -> QSize:
        return QSize(100, 180)

    def hasHeightForWidth(self) -> bool:
        return False

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._click_callback
        ):
            if self._click_callback(event.modifiers()) is not False:
                event.accept()
                return
        super().mousePressEvent(event)


class _ClickableLabel(QLabel):
    """QLabel phát signal khi double-click."""
    clicked = pyqtSignal(object)
    double_clicked = pyqtSignal()

    def mousePressEvent(self, ev: QMouseEvent) -> None:
        if ev.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(ev.modifiers())
        super().mousePressEvent(ev)

    def mouseDoubleClickEvent(self, ev: QMouseEvent) -> None:
        self.double_clicked.emit()
        super().mouseDoubleClickEvent(ev)

from core.vnc_client import VNCClient

logger = logging.getLogger(__name__)

_SETTINGS_KEY = "ViewPhoneTab"
_DEVICES_FILE = os.path.join(os.path.expanduser("~"), ".cache", "tool_ssh_viewphone.json")

_BASE_CARD_W = 170
_BASE_CARD_H = 320

# Quality presets: VNC FPS and noVNC quality/compression (0-9)
_QUALITY_PRESETS = {
    "Độ trễ thấp": dict(fps_vnc=30, novnc_q=4, novnc_c=0),
    "Tiết kiệm":   dict(fps_vnc=6,  novnc_q=2, novnc_c=8),
    "Bình thường": dict(fps_vnc=15, novnc_q=5, novnc_c=3),
    "Mượt":        dict(fps_vnc=30, novnc_q=8, novnc_c=0),
}

_GRID_HTTP_MAX_QUALITY = 2
_FULLSCREEN_HTTP_MAX_QUALITY = 3
_MAX_ACTIVE_PAGE_STREAMS = 12
_FULLSCREEN_MAX_SCREEN_H = 760
_HTTP_CONNECT_PARALLEL = 6
_HTTP_CONNECT_TIMEOUT_MS = 10000
_HTTP_CONNECT_RETRIES = 1


# ══════════════════════════════════════════════════════════════════════
# Device data model
# ══════════════════════════════════════════════════════════════════════

PROTOCOLS = ["VNC (TrollVNC)", "HTTP / noVNC (Browser)"]

class Device:
    def __init__(
        self, name: str, host: str, port: int = 5901,
        password: str = "", protocol: str = "vnc",
        ssh_user: str = "root", ssh_pass: str = "alpine", ssh_port: int = 22,
        vnc_port: int = 5901,
    ) -> None:
        self.name      = name
        self.host      = host
        self.port      = port
        self.password  = password
        self.protocol  = protocol
        self.ssh_user  = ssh_user
        self.ssh_pass  = ssh_pass
        self.ssh_port  = ssh_port
        self.vnc_port  = vnc_port   # port VNC thật (dùng trong URL noVNC)

    def to_dict(self) -> dict:
        return {
            "name": self.name, "host": self.host, "port": self.port,
            "password": self.password, "protocol": self.protocol,
            "ssh_user": self.ssh_user, "ssh_pass": self.ssh_pass,
            "ssh_port": self.ssh_port, "vnc_port": self.vnc_port,
        }

    @staticmethod
    def from_dict(d: dict) -> "Device":
        protocol = d.get("protocol", "vnc")
        if protocol not in ("vnc", "http"):
            protocol = "http"
        return Device(
            d.get("name", ""), d.get("host", ""), d.get("port", 5901),
            d.get("password", ""), protocol,
            d.get("ssh_user", "root"), d.get("ssh_pass", "alpine"),
            d.get("ssh_port", 22), d.get("vnc_port", 5901),
        )


# ══════════════════════════════════════════════════════════════════════
# Screen widget (1 ô trong grid)
# ══════════════════════════════════════════════════════════════════════

class ScreenCard(QFrame):
    """Hiển thị màn hình VNC của 1 thiết bị trong ô grid."""

    tap_signal       = pyqtSignal(object, float, float)        # (card, rx, ry) normalized 0-1
    drag_signal      = pyqtSignal(object, float, float, bool)  # (card, rx, ry, button_held)
    selected_signal  = pyqtSignal(object, bool)
    fullscreen_signal = pyqtSignal(object)                     # double-click tên máy
    web_session_finished = pyqtSignal(object, bool)

    _CARD_W = _BASE_CARD_W
    _CARD_H = _BASE_CARD_H

    def resize_card(self, w: int, h: int) -> None:
        if self.width() == w and self.height() == h:
            return
        self.setFixedSize(w, h)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.device:  Optional[Device]    = None
        self.client:  Optional[VNCClient] = None
        self._selected  = False
        self._dragging  = False
        self._drag_btn  = 0
        self._last_pix: Optional[QPixmap] = None

        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFixedSize(self._CARD_W, self._CARD_H)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(QCursor(Qt.CursorShape.CrossCursor))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # ── Header (tên + trạng thái) ─────────────────────────────────
        header = QWidget()
        header.setFixedHeight(26)
        header.setObjectName("cardHeader")
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(8, 0, 6, 0)
        h_lay.setSpacing(4)

        self.lbl_name = _ClickableLabel("—")
        self.lbl_name.setObjectName("cardName")
        self.lbl_name.setToolTip("Ctrl + click để chọn nhiều máy; double-click để fullscreen")
        self.lbl_name.clicked.connect(
            lambda modifiers: self.selected_signal.emit(
                self, bool(modifiers & Qt.KeyboardModifier.ControlModifier)
            )
        )
        self.lbl_name.double_clicked.connect(lambda: self.fullscreen_signal.emit(self))

        self.lbl_status = QLabel("●")
        self.lbl_status.setObjectName("cardDot")
        self.lbl_status.setFixedWidth(12)

        h_lay.addWidget(self.lbl_name, 1)
        h_lay.addWidget(self.lbl_status)
        lay.addWidget(header)

        # ── Màn hình (stack: FrameLabel / WebView) ────────────────────
        self._stack = QStackedWidget()
        self._stack.setObjectName("cardStack")
        self.lbl_screen = _FrameLabel()
        self.lbl_screen.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_screen.setObjectName("cardScreen")
        self.lbl_screen.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.lbl_screen.setText("Chưa kết nối")
        self.lbl_screen._click_callback = self._select_from_screen
        self._stack.addWidget(self.lbl_screen)
        self._webview = None
        self._webview_url = ""
        self._webview_loading = False
        self._rfb_poll_token = 0
        self._http_quality = 7
        self._http_compression = 0
        self._stream_active: Optional[bool] = None
        self._framebuffer_ratio: Optional[float] = None
        self._wheel_delta = 0
        self._wheel_timer = QTimer(self)
        self._wheel_timer.setSingleShot(True)
        self._wheel_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._wheel_timer.setInterval(8)
        self._wheel_timer.timeout.connect(self._flush_http_wheel)
        lay.addWidget(self._stack, 1)

        # lbl_ip dùng nội bộ (tooltip), không thêm vào layout
        self.lbl_ip = QLabel("")

        for widget in (
            header, self.lbl_name, self.lbl_status,
            self._stack, self.lbl_screen,
        ):
            widget.installEventFilter(self)

        self._set_disconnected_style()

    # ── Public ────────────────────────────────────────────────────────

    def set_device(self, device: Device) -> None:
        self.device = device
        self.lbl_name.setText(device.name or device.host)
        _badge_map = {"http": "[HTTP]"}
        proto_badge = _badge_map.get(device.protocol, "[VNC]")
        ip_text = f"{proto_badge} {device.host}:{device.port}"
        self.lbl_ip.setText(ip_text)
        self.setToolTip(ip_text)
        self._set_disconnected_style()

    def clear_device(self) -> None:
        self._last_pix = None
        self.device = None
        self.client = None
        if self._webview:
            from PyQt6.QtCore import QUrl
            self._webview.load(QUrl("about:blank"))
            self._webview_url = ""
        self._stack.setCurrentIndex(0)
        self.lbl_name.setText("—")
        self.lbl_ip.setText("")
        self.lbl_screen.clear_frame()
        self.lbl_screen.setStyleSheet("background: #1a1a2e;")
        self.lbl_screen.setText("Ô trống")
        self._set_disconnected_style()

    def _apply_card_style(self, border_color: str, dot_color: str) -> None:
        self.setStyleSheet(f"""
            ScreenCard {{
                background: #161b22;
                border: 1px solid {border_color};
                border-radius: 10px;
            }}
            QWidget#cardHeader {{
                background: #1c2128;
                border-bottom: 1px solid {border_color};
                border-top-left-radius: 10px;
                border-top-right-radius: 10px;
            }}
            QLabel#cardName {{
                color: #e6edf3;
                font-weight: bold;
                font-size: 11px;
                background: transparent;
                border: none;
            }}
            QLabel#cardDot {{
                color: {dot_color};
                font-size: 12px;
                background: transparent;
                border: none;
            }}
            QStackedWidget#cardStack {{
                background: #0d1117;
                border: none;
                border-bottom-left-radius: 9px;
                border-bottom-right-radius: 9px;
            }}
            QLabel#cardScreen {{
                background: #0d1117;
                color: #6e7681;
                font-size: 11px;
                border: none;
                border-bottom-left-radius: 9px;
                border-bottom-right-radius: 9px;
            }}
        """)

    def set_connected(self) -> None:
        self.lbl_status.setText("●")
        self._apply_card_style("#238636", "#3fb950")

    def set_disconnected(self) -> None:
        self._last_pix = None
        self.lbl_screen.clear_frame()
        self.lbl_screen.setText("Đã ngắt kết nối")
        self._set_disconnected_style()

    def set_error(self, msg: str) -> None:
        self._last_pix = None
        self.lbl_screen.clear_frame()
        self.lbl_screen.setWordWrap(True)
        self.lbl_screen.setText(f"❌ {msg}")
        self.lbl_status.setText("●")
        self._apply_card_style("#da3633", "#f85149")

    def set_connecting(self) -> None:
        self.lbl_screen.setText("⏳ Đang kết nối...")
        self.lbl_status.setText("●")
        self._apply_card_style("#9e6a03", "#e3b341")

    # Chỉ ẩn các thành phần điều khiển noVNC, không chèn CSS tác động tới
    # kích thước/bố cục canvas vì có thể làm sai vùng render trên một số máy.
    _NOVNC_HIDE_SCRIPT = r"""
(function(){
var HIDE_IDS=['noVNC_status_bar','noVNC_transition_text','noVNC_control_bar_anchor',
'noVNC_control_bar','noVNC_logo','noVNC_hint_anchor','noVNC_connect_button',
'noVNC_clipboard_button','noVNC_extra_keys','noVNC_keyboard_button','noVNC_fallback_error'];

function hideAll(){
  HIDE_IDS.forEach(function(id){
    var el=document.getElementById(id);
    if(el){
      el.style.setProperty('display','none','important');
      el.style.setProperty('visibility','hidden','important');
      el.style.setProperty('opacity','0','important');
    }
  });
  document.querySelectorAll('.noVNC_button,.noVNC_status').forEach(function(el){
    el.style.setProperty('display','none','important');
    el.style.setProperty('visibility','hidden','important');
  });
}

var hidePending=false;
var obs=new MutationObserver(function(){
  if(hidePending) return;
  hidePending=true;
  requestAnimationFrame(function(){
    hidePending=false;
    hideAll();
  });
});
function startObs(){
  obs.observe(document.documentElement,{
    childList:true,subtree:true
  });
}
function start(){
  hideAll();
  if(document.documentElement) startObs();
}
if(document.documentElement) start();
else document.addEventListener('DOMContentLoaded',start,{once:true});
})();
"""

    def show_webview(self, url: str) -> None:
        """Nhúng QWebEngineView và tải URL noVNC."""
        if self._webview is None:
            try:
                from PyQt6.QtWebEngineWidgets import QWebEngineView
                from PyQt6.QtWebEngineCore import (
                    QWebEnginePage, QWebEngineSettings, QWebEngineScript
                )
                from PyQt6.QtGui import QColor

                class _QuietWebEnginePage(QWebEnginePage):
                    def javaScriptConsoleMessage(
                        page_self, level, message, line_number, source_id
                    ) -> None:
                        if (
                            "was preloaded using link preload" in message
                            and "warning.svg" in message
                        ):
                            return
                        super().javaScriptConsoleMessage(
                            level, message, line_number, source_id
                        )

                class _CursorWebEngineView(QWebEngineView):
                    """Keep Chromium's native render widget from hiding the cursor."""

                    def __init__(self, parent=None) -> None:
                        super().__init__(parent)
                        self._cursor_override_active = False
                        self.selection_callback = None
                        self.wheel_callback = None
                        self.setMouseTracking(True)
                        self.installEventFilter(self)

                    def _watch_widget(self, widget) -> None:
                        if not isinstance(widget, QWidget):
                            return
                        widget.installEventFilter(self)
                        widget.setMouseTracking(True)
                        widget.setCursor(
                            QCursor(Qt.CursorShape.ArrowCursor)
                        )

                    def _is_own_widget(self, widget) -> bool:
                        while widget is not None:
                            if widget is self:
                                return True
                            widget = widget.parentWidget()
                        return False

                    def _begin_cursor_override(self) -> None:
                        if self._cursor_override_active:
                            return
                        from PyQt6.QtWidgets import QApplication
                        QApplication.setOverrideCursor(
                            QCursor(Qt.CursorShape.ArrowCursor)
                        )
                        self._cursor_override_active = True

                    def _end_cursor_override(self) -> None:
                        if not self._cursor_override_active:
                            return
                        from PyQt6.QtWidgets import QApplication
                        QApplication.restoreOverrideCursor()
                        self._cursor_override_active = False

                    def _restore_cursor(self, deep: bool = False) -> None:
                        arrow = QCursor(Qt.CursorShape.ArrowCursor)
                        self.setCursor(arrow)
                        if deep:
                            for child in self.findChildren(
                                QWidget,
                                options=Qt.FindChildOption.FindDirectChildrenOnly,
                            ):
                                self._watch_widget(child)

                    def showEvent(self, event) -> None:
                        super().showEvent(event)
                        QTimer.singleShot(
                            0, lambda: self._restore_cursor(deep=True)
                        )

                    def enterEvent(self, event) -> None:
                        super().enterEvent(event)
                        QTimer.singleShot(0, self._restore_cursor)

                    def mouseMoveEvent(self, event) -> None:
                        super().mouseMoveEvent(event)

                    def wheelEvent(self, event) -> None:
                        if self.wheel_callback:
                            delta = event.angleDelta().y()
                            if not delta:
                                delta = event.pixelDelta().y()
                            if delta:
                                self.wheel_callback(delta)
                                event.accept()
                                return
                        super().wheelEvent(event)

                    def childEvent(self, event) -> None:
                        super().childEvent(event)
                        if event.type() == QEvent.Type.ChildAdded:
                            self._watch_widget(event.child())
                        QTimer.singleShot(
                            0, lambda: self._restore_cursor(deep=True)
                        )

                    def eventFilter(self, watched, event) -> bool:
                        event_type = event.type()
                        if event_type == QEvent.Type.ChildAdded:
                            self._watch_widget(event.child())
                        elif event_type == QEvent.Type.MouseButtonPress:
                            if isinstance(watched, QWidget) and self._is_own_widget(watched):
                                self._begin_cursor_override()
                                self._restore_cursor()
                                if (
                                    event.button() == Qt.MouseButton.LeftButton
                                    and self.selection_callback
                                ):
                                    self.selection_callback(event.modifiers())
                        elif event_type == QEvent.Type.MouseButtonRelease:
                            self._end_cursor_override()
                            self._restore_cursor()
                        elif (
                            event_type == QEvent.Type.Wheel
                            and isinstance(watched, QWidget)
                            and self._is_own_widget(watched)
                            and self.wheel_callback
                        ):
                            delta = event.angleDelta().y()
                            if not delta:
                                delta = event.pixelDelta().y()
                            if delta:
                                self.wheel_callback(delta)
                                event.accept()
                                return True
                        elif event_type in (
                            QEvent.Type.WindowDeactivate,
                            QEvent.Type.ApplicationDeactivate,
                            QEvent.Type.Hide,
                            QEvent.Type.Close,
                        ):
                            self._end_cursor_override()
                        elif event_type in (
                            QEvent.Type.MouseMove,
                            QEvent.Type.Enter,
                            QEvent.Type.HoverMove,
                        ):
                            if isinstance(watched, QWidget) and self._is_own_widget(watched):
                                watched.setCursor(
                                    QCursor(Qt.CursorShape.ArrowCursor)
                                )
                        return super().eventFilter(watched, event)

                    def closeEvent(self, event) -> None:
                        self._end_cursor_override()
                        super().closeEvent(event)

                self._webview = _CursorWebEngineView()
                self._webview.selection_callback = (
                    lambda modifiers: (
                        None if self._selected else self.selected_signal.emit(
                            self,
                            bool(
                                modifiers
                                & Qt.KeyboardModifier.ControlModifier
                            ),
                        )
                    )
                )
                self._webview.wheel_callback = self.send_http_wheel
                self._webview.setPage(_QuietWebEnginePage(self._webview))
                self._webview.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
                self._webview.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
                )
                self._webview.page().setBackgroundColor(QColor(0, 0, 0))
                s = self._webview.settings()
                s.setAttribute(QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, False)
                s.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
                s.setAttribute(
                    QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled, True
                )
                self._webview.page().setLifecycleState(
                    QWebEnginePage.LifecycleState.Active
                )
                self._webview.page().setVisible(True)
                self._stream_active = True

                # Inject sớm để ẩn UI noVNC mà không tác động bố cục canvas.
                hide_script = QWebEngineScript()
                hide_script.setName("novnc_hide_ui")
                hide_script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
                hide_script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
                hide_script.setSourceCode(self._NOVNC_HIDE_SCRIPT)
                self._webview.page().scripts().insert(hide_script)

                self._webview.loadStarted.connect(self._on_web_load_started)
                self._webview.loadFinished.connect(self._on_web_load_finished)
                self._stack.addWidget(self._webview)
            except Exception as e:
                self.set_error(f"Cần PyQt6-WebEngine:\npip install PyQt6-WebEngine\n{e}")
                return
        if self._webview_url != url:
            from PyQt6.QtCore import QUrl
            self._framebuffer_ratio = None
            self._webview_url = url
            self._webview.load(QUrl(url))
        elif self._webview_loading:
            return
        else:
            self._configure_rfb()
        self._stack.setCurrentIndex(1)

    def _on_web_load_started(self) -> None:
        self._webview_loading = True
        self.set_connecting()

    def _on_web_load_finished(self, ok: bool) -> None:
        if not self._webview_url:
            self._webview_loading = False
            return
        if not ok:
            self._webview_loading = False
            self._webview_url = ""
            self.set_error("Không tải được trang noVNC")
            self.web_session_finished.emit(self, False)
            return
        if hasattr(self._webview, "_restore_cursor"):
            self._webview._restore_cursor()
        self._configure_rfb()
        self._rfb_poll_token += 1
        self._poll_rfb_ready(self._rfb_poll_token, 0)

    def _poll_rfb_ready(self, token: int, attempt: int) -> None:
        if token != self._rfb_poll_token or not self._webview:
            return
        js = """
(function(){
    if(document.documentElement.classList.contains('noVNC_connected')) {
        return 'connected';
    }
    if(document.documentElement.classList.contains('noVNC_disconnecting')) {
        return 'disconnecting';
    }
    if(document.documentElement.classList.contains('noVNC_connecting')
       || document.documentElement.classList.contains('noVNC_reconnecting')) {
        return 'connecting';
    }
    return 'connecting';
})();
"""

        def _checked(state) -> None:
            if token != self._rfb_poll_token:
                return
            if state == "connected":
                self._webview_loading = False
                self.set_connected()
                self.web_session_finished.emit(self, True)
                return
            if attempt >= 99:
                self._webview_loading = False
                self._webview_url = ""
                self.set_error("RFB timeout - hãy thử kết nối lại")
                self.web_session_finished.emit(self, False)
                return
            QTimer.singleShot(
                100, lambda: self._poll_rfb_ready(token, attempt + 1)
            )

        self._webview.page().runJavaScript(js, _checked)

    def _configure_rfb(self, ok: bool = True) -> None:
        """Cấu hình noVNC và giữ con trỏ chuột hiển thị trên màn hình phone."""
        if not self._webview:
            return
        js = r"""
(function(){
    var token=(window.__toolSshRfbConfigToken||0)+1;
    window.__toolSshRfbConfigToken=token;
    var attempts=0;
    function setSetting(id,value){
        var el=document.getElementById(id);
        if(!el) return false;
        if(el.value!==String(value)){
            el.value=String(value);
            el.dispatchEvent(new Event('change',{bubbles:true}));
        }
        return true;
    }
    function applyRfb(){
        if(window.__toolSshRfbConfigToken!==token) return;
        var canvas=document.getElementById('noVNC_canvas')
            ||document.querySelector('#noVNC_screen canvas')
            ||document.querySelector('canvas');
        if(canvas){
            window.__toolSshCanvas=function(){
                var cached=window.__toolSshCachedCanvas;
                if(cached && cached.isConnected) return cached;
                cached=document.getElementById('noVNC_canvas')
                    ||document.querySelector('#noVNC_screen canvas')
                    ||document.querySelector('canvas');
                window.__toolSshCachedCanvas=cached;
                return cached;
            };
            window.__toolSshSendMouse=function(button,down,x,y){
                var canvas=window.__toolSshCanvas();
                if(!canvas) return false;
                var r=canvas.getBoundingClientRect();
                var px=x==null ? Math.max(0,r.width/2) : x;
                var py=y==null ? Math.max(0,r.height/2) : y;
                var mask={0:1,1:2,2:4}[button]||0;
                if(window.rfb
                   && window.rfb._rfbConnectionState==='connected'
                   && typeof window.rfb._sendMouse==='function'){
                    window.rfb._sendMouse(px,py,down ? mask : 0);
                    return true;
                }
                canvas.focus({preventScroll:true});
                canvas.dispatchEvent(new MouseEvent(
                    down ? 'mousedown' : 'mouseup',
                    {
                        bubbles:true,
                        cancelable:true,
                        composed:true,
                        view:window,
                        clientX:r.left+px,
                        clientY:r.top+py,
                        button:button,
                        buttons:down ? mask : 0
                    }
                ));
                return true;
            };
            window.__toolSshWheel=function(deltaY){
                var canvas=window.__toolSshCanvas();
                if(!canvas) return false;
                var r=canvas.getBoundingClientRect();
                if(window.rfb
                   && window.rfb._rfbConnectionState==='connected'
                   && typeof window.rfb._sendMouse==='function'){
                    var mask=deltaY>0 ? 16 : 8;
                    var steps=Math.max(
                        1,Math.min(6,Math.round(Math.abs(deltaY)/50))
                    );
                    for(var i=0;i<steps;i++){
                        window.rfb._sendMouse(r.width/2,r.height/2,mask);
                        window.rfb._sendMouse(r.width/2,r.height/2,0);
                    }
                    return true;
                }
                canvas.dispatchEvent(new WheelEvent('wheel',{
                    bubbles:true,
                    cancelable:true,
                    view:window,
                    clientX:r.left+r.width/2,
                    clientY:r.top+r.height/2,
                    deltaY:deltaY,
                    deltaMode:0
                }));
                return true;
            };
            if(window.rfb){
                window.rfb.scaleViewport=true;
                window.rfb.clipViewport=false;
                window.rfb.viewOnly=false;
                window.rfb.showDotCursor=true;
                window.rfb.qualityLevel=__QUALITY__;
                window.rfb.compressionLevel=__COMPRESSION__;
            }
            setSetting('noVNC_setting_resize','scale');
            setSetting('noVNC_setting_view_only','false');
            setSetting('noVNC_setting_show_dot','true');
            setSetting('noVNC_setting_quality',__QUALITY__);
            setSetting('noVNC_setting_compression',__COMPRESSION__);
            window.__toolSshKeepCursor=function(){
                var style=document.getElementById('toolSshCursorStyle');
                if(!style){
                    style=document.createElement('style');
                    style.id='toolSshCursorStyle';
                    style.textContent=
                        'html,body,#noVNC_screen,#noVNC_container,'+
                        '#noVNC_canvas,canvas{cursor:default!important;}';
                    (document.head||document.documentElement).appendChild(style);
                }
                document.querySelectorAll('canvas').forEach(function(el){
                    el.style.setProperty('cursor','default','important');
                });
            };
            window.__toolSshKeepCursor();
            if(!window.__toolSshCursorListener){
                window.__toolSshCursorListener=true;
                new MutationObserver(function(){
                    window.__toolSshKeepCursor();
                }).observe(document.documentElement,{
                    childList:true,
                    subtree:true
                });
            }
        } else if(attempts++<100) {
            setTimeout(applyRfb,20);
        }
    }
    applyRfb();
})();
"""
        js = (
            js.replace("__QUALITY__", str(self._http_quality))
            .replace("__COMPRESSION__", str(self._http_compression))
        )
        self._webview.page().runJavaScript(js)

    def apply_http_quality(self, quality: int, compression: int) -> None:
        if (
            self._http_quality == quality
            and self._http_compression == compression
        ):
            return
        self._http_quality = quality
        self._http_compression = compression
        if not self._webview:
            return
        js = f"""
(function(){{
    if(window.rfb){{
        window.rfb.qualityLevel={quality};
        window.rfb.compressionLevel={compression};
        return;
    }}
    function setSetting(id,value){{
        var el=document.getElementById(id);
        if(!el) return;
        el.value=String(value);
        el.dispatchEvent(new Event('change',{{bubbles:true}}));
    }}
    setSetting('noVNC_setting_quality',{quality});
    setSetting('noVNC_setting_compression',{compression});
}})();
"""
        self._webview.page().runJavaScript(js)

    def set_stream_active(self, active: bool) -> None:
        if not self._webview:
            self._stream_active = active
            if active and self._last_pix and not self._last_pix.isNull():
                self.lbl_screen.update()
            return
        if self._stream_active is active:
            return
        self._stream_active = active
        try:
            from PyQt6.QtWebEngineCore import QWebEnginePage
            page = self._webview.page()
            if active:
                page.setLifecycleState(QWebEnginePage.LifecycleState.Active)
                page.setVisible(True)
                self._webview.setVisible(True)
                if self._webview_url or self._webview_loading:
                    self._stack.setCurrentWidget(self._webview)
                QTimer.singleShot(
                    30,
                    lambda: page.runJavaScript(
                        "window.dispatchEvent(new Event('resize'));"
                    ),
                )
            else:
                # Keep connected RFB/WebSocket sessions alive across pages.
                # Hiding the widget avoids rendering, while an active page
                # prevents Chromium from suspending TrollVNC networking.
                if self._webview_url or self._webview_loading:
                    page.setLifecycleState(
                        QWebEnginePage.LifecycleState.Active
                    )
                    page.setVisible(False)
                    self.lbl_screen.setText("Giữ kết nối\nTạm dừng render")
                    self._stack.setCurrentWidget(self.lbl_screen)
                else:
                    page.setVisible(False)
                    page.setLifecycleState(
                        QWebEnginePage.LifecycleState.Frozen
                    )
                self._webview.setVisible(False)
        except Exception:
            self._webview.setVisible(active)

    def send_http_mouse_button(self, button: int, down: bool) -> None:
        """Send TrollVNC mouse buttons through noVNC's canvas handlers."""
        if not self._webview:
            return
        js = (
            "(function(){"
            f"if(window.__toolSshSendMouse)"
            f"return window.__toolSshSendMouse({button},{str(down).lower()});"
            "return false;"
            "})()"
        )
        self._webview.page().runJavaScript(js)

    def send_http_key(self, keysym: int, code: str = "", down: bool | None = None) -> None:
        if not self._webview:
            return
        key_map = {
            0xFF0D: ("Enter", "Enter"),
            0xFF09: ("Tab", "Tab"),
            0xFF08: ("Backspace", "Backspace"),
        }
        key, mapped_code = key_map.get(
            keysym, (chr(keysym) if 0x20 <= keysym <= 0x7E else "", code)
        )
        if not key:
            return
        event_types = ["keydown", "keyup"] if down is None else [
            "keydown" if down else "keyup"
        ]
        self._webview.page().runJavaScript(
            "(function(){"
            "var target=document.getElementById('noVNC_canvas')||document;"
            f"var types={json.dumps(event_types)};"
            "types.forEach(function(type){target.dispatchEvent(new KeyboardEvent(type,{"
            f"key:{json.dumps(key)},code:{json.dumps(mapped_code or key)},"
            "bubbles:true,cancelable:true,composed:true}));});"
            "})()"
        )

    def type_http_text(self, keysyms: list[int]) -> None:
        """Paste text through noVNC's keyboard handler with proper modifiers."""
        if not self._webview or not self._webview_url or not keysyms:
            return
        keys_json = json.dumps(keysyms)
        js = f"""
(function(){{
    var keys={keys_json};
    var canvas=document.getElementById('noVNC_canvas')
        ||document.querySelector('#noVNC_screen canvas')
        ||document.querySelector('canvas');
    if(!canvas) return false;

    var shifted={{
        '!':'Digit1','@':'Digit2','#':'Digit3','$':'Digit4',
        '%':'Digit5','^':'Digit6','&':'Digit7','*':'Digit8',
        '(':'Digit9',')':'Digit0','_':'Minus','+':'Equal',
        '{{':'BracketLeft','}}':'BracketRight','|':'Backslash',
        ':':'Semicolon','"':'Quote','<':'Comma','>':'Period',
        '?':'Slash','~':'Backquote'
    }};
    var plain={{
        '-':'Minus','=':'Equal','[':'BracketLeft',']':'BracketRight',
        '\\\\':'Backslash',';':'Semicolon',"'":'Quote',
        ',':'Comma','.':'Period','/':'Slash','`':'Backquote',
        ' ':'Space'
    }};

    function describe(keysym){{
        if(keysym===0xFF0D) return {{key:'Enter',code:'Enter',shift:false}};
        if(keysym===0xFF09) return {{key:'Tab',code:'Tab',shift:false}};
        if(keysym===0xFF08) return {{
            key:'Backspace',code:'Backspace',shift:false
        }};
        var ch=String.fromCharCode(keysym);
        if(ch>='a' && ch<='z') return {{
            key:ch,code:'Key'+ch.toUpperCase(),shift:false
        }};
        if(ch>='A' && ch<='Z') return {{
            key:ch,code:'Key'+ch,shift:true
        }};
        if(ch>='0' && ch<='9') return {{
            key:ch,code:'Digit'+ch,shift:false
        }};
        if(shifted[ch]) return {{key:ch,code:shifted[ch],shift:true}};
        if(plain[ch]) return {{key:ch,code:plain[ch],shift:false}};
        return null;
    }}

    function dispatch(type, desc){{
        canvas.dispatchEvent(new KeyboardEvent(type,{{
            key:desc.key,
            code:desc.code,
            shiftKey:desc.shift,
            bubbles:true,
            cancelable:true,
            composed:true
        }}));
    }}

    function dispatchShift(type){{
        canvas.dispatchEvent(new KeyboardEvent(type,{{
            key:'Shift',
            code:'ShiftLeft',
            shiftKey:type==='keydown',
            bubbles:true,
            cancelable:true,
            composed:true
        }}));
    }}

    var index=0;
    function typeNext(){{
        if(index>=keys.length){{
            canvas.focus({{preventScroll:true}});
            return;
        }}
        var keysym=keys[index++];
        var desc=describe(keysym);
        if(desc){{
            if(desc.shift) dispatchShift('keydown');
            dispatch('keydown',desc);
            dispatch('keyup',desc);
            if(desc.shift) dispatchShift('keyup');
        }}
        setTimeout(typeNext,index<4 ? 70 : 35);
    }}
    canvas.focus({{preventScroll:true}});
    canvas.dispatchEvent(new MouseEvent('mouseenter',{{
        bubbles:true,
        cancelable:false,
        composed:true,
        view:window
    }}));
    setTimeout(function(){{
        canvas.focus({{preventScroll:true}});
        typeNext();
    }},180);
    return true;
}})();
"""
        self._webview.page().runJavaScript(js)

    def send_http_wheel(self, delta_y: int) -> None:
        if not self._webview:
            return
        self._wheel_delta = max(
            -720, min(720, self._wheel_delta + int(delta_y))
        )
        if not self._wheel_timer.isActive():
            self._wheel_timer.start()

    def _flush_http_wheel(self) -> None:
        if not self._webview or not self._webview_url:
            self._wheel_delta = 0
            return
        delta_y = self._wheel_delta
        self._wheel_delta = 0
        if not delta_y:
            return
        js = (
            "(function(){"
            "if(window.__toolSshWheel)"
            f"return window.__toolSshWheel({int(delta_y)});"
            "return false;"
            "})()"
        )
        self._webview.page().runJavaScript(js)

    def send_http_keep_awake(self) -> None:
        """Reset TrollVNC's idle timer without pressing or touching the screen."""
        if not self._webview or not self._webview_url:
            return
        self._webview.page().runJavaScript(
            """
(function(){
    if(!window.rfb || window.rfb._rfbConnectionState !== 'connected') {
        return false;
    }
    window.__toolSshKeepAwakeX =
        window.__toolSshKeepAwakeX === 1 ? 2 : 1;
    if(typeof window.rfb._sendMouse === 'function') {
        window.rfb._sendMouse(window.__toolSshKeepAwakeX, 1, 0);
        return true;
    }
    return false;
})();
"""
        )

    def hide_webview(self) -> None:
        """Dừng WebView và quay về FrameLabel."""
        self._wheel_timer.stop()
        self._wheel_delta = 0
        if self._webview:
            self._rfb_poll_token += 1
            from PyQt6.QtCore import QUrl
            self._webview.load(QUrl("about:blank"))
            self._webview_url = ""
            self._webview_loading = False
            self._stream_active = True
        self._stack.setCurrentIndex(0)
        self.set_disconnected()

    def update_frame(self, pix: QPixmap) -> None:
        """Nhận frame mới từ VNC client và hiển thị."""
        was_first = self._last_pix is None or self._last_pix.isNull()
        self._last_pix = pix
        if was_first:
            # Lần đầu có frame: xóa text/style lỗi
            self.lbl_screen.setStyleSheet("background: #1a1a2e;")
            self.lbl_screen.setWordWrap(False)
            self.lbl_screen.setText("")
        self.lbl_screen.set_frame(pix)

    def resizeEvent(self, event) -> None:
        """Khi card bị resize, scale lại frame hiện tại."""
        super().resizeEvent(event)
        self.lbl_screen.update()

    def _repaint_frame(self) -> None:
        """Scale self._last_pix vừa với lbl_screen hiện tại và set pixmap."""
        if not self._last_pix or self._last_pix.isNull():
            return
        self.lbl_screen.set_frame(self._last_pix)

    def set_selected(self, val: bool) -> None:
        if self._selected == val:
            return
        self._selected = val
        if val:
            self._apply_card_style("#8b5cf6", "#a78bfa")
        else:
            self._set_disconnected_style()

    def _select_from_screen(self, modifiers) -> bool:
        if self.client or self._webview_url or self._webview_loading:
            return False
        self.selected_signal.emit(
            self, bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        )
        return True

    def eventFilter(self, watched, event) -> bool:
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and not self.client
            and not self._webview_url
            and not self._webview_loading
        ):
            self.selected_signal.emit(
                self,
                bool(
                    event.modifiers()
                    & Qt.KeyboardModifier.ControlModifier
                ),
            )
            self.setFocus()
            return True
        return super().eventFilter(watched, event)

    # ── Mouse events → VNC input ──────────────────────────────────────

    def mousePressEvent(self, ev: QMouseEvent) -> None:
        self.selected_signal.emit(
            self, bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier)
        )
        self.setFocus()
        pos = self._screen_relative(ev.position())
        if pos and self.client:
            self._dragging = True
            self._drag_btn = 1 if ev.button() == Qt.MouseButton.LeftButton else 2
            self._send_pointer(pos[0], pos[1], self._drag_btn)

    def mouseMoveEvent(self, ev: QMouseEvent) -> None:
        if self._dragging:
            pos = self._screen_relative(ev.position())
            if pos and self.client:
                self._send_pointer(pos[0], pos[1], self._drag_btn)

    def mouseReleaseEvent(self, ev: QMouseEvent) -> None:
        pos = self._screen_relative(ev.position())
        if pos and self.client:
            self._send_pointer(pos[0], pos[1], 0)
        self._dragging = False
        self._drag_btn = 0
        self.tap_signal.emit(self, pos[0] if pos else 0, pos[1] if pos else 0)

    def keyPressEvent(self, ev: QKeyEvent) -> None:
        if self.client:
            ks = _qt_to_keysym(ev.key(), ev.text())
            if ks:
                self.client.send_key(ks, True)

    def keyReleaseEvent(self, ev: QKeyEvent) -> None:
        if self.client:
            ks = _qt_to_keysym(ev.key(), ev.text())
            if ks:
                self.client.send_key(ks, False)

    # ── Helpers ───────────────────────────────────────────────────────

    def _screen_relative(self, qpoint) -> tuple[float, float] | None:
        """Chuyển tọa độ widget → tọa độ VNC (dựa trên kích thước server)."""
        if not self.client:
            return None
        sw, sh = self.client.get_size()
        if sw == 0 or sh == 0:
            return None
        lbl = self.lbl_screen
        lbl_w, lbl_h = lbl.width(), lbl.height()
        # Tính scaled rect (KeepAspectRatio)
        scale = min(lbl_w / sw, lbl_h / sh)
        disp_w, disp_h = sw * scale, sh * scale
        off_x = (lbl_w - disp_w) / 2
        off_y = (lbl_h - disp_h) / 2
        # Position relative to label
        lx = qpoint.x() - lbl.x()
        ly = qpoint.y() - lbl.y()
        rx = (lx - off_x) / disp_w
        ry = (ly - off_y) / disp_h
        rx = max(0.0, min(1.0, rx))
        ry = max(0.0, min(1.0, ry))
        return int(rx * sw), int(ry * sh)

    def _send_pointer(self, x, y, btn_mask: int) -> None:
        if self.client and self.client.isRunning():
            self.client.send_pointer(x, y, btn_mask)

    def _set_disconnected_style(self) -> None:
        self.lbl_status.setText("●")
        self._apply_card_style("#30363d", "#484f58")


# ══════════════════════════════════════════════════════════════════════
# Add/Edit Device Dialog
# ══════════════════════════════════════════════════════════════════════

class DeviceDialog(QDialog):
    def __init__(self, device: Optional[Device] = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._device = device
        self.setWindowTitle("Thêm / Sửa thiết bị")
        self.setModal(True)
        self.setMinimumWidth(360)

        from PyQt6.QtWidgets import QComboBox
        lay = QFormLayout(self)
        lay.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)

        self.edit_name = QLineEdit(device.name if device else "")

        self.edit_host = QLineEdit(device.host if device else "")
        self.edit_host.setPlaceholderText("192.168.1.x")

        self.combo_proto = QComboBox()
        self.combo_proto.addItems(PROTOCOLS)
        _proto_idx = {"http": 1}
        proto_idx = _proto_idx.get(device.protocol if device else "", 0)
        self.combo_proto.setCurrentIndex(proto_idx)
        self.combo_proto.currentIndexChanged.connect(self._on_proto_changed)

        self.spin_port = QSpinBox()
        self.spin_port.setRange(1, 65535)
        self.spin_port.setValue(device.port if device else 5901)

        # VNC Port — chỉ hiện khi protocol = HTTP/noVNC
        self.lbl_vnc_port = QLabel("VNC Port (noVNC):")
        self.spin_vnc_port = QSpinBox()
        self.spin_vnc_port.setRange(1, 65535)
        self.spin_vnc_port.setValue(device.vnc_port if device else 5901)
        self.spin_vnc_port.setToolTip("Port của TrollVNC VNC server (noVNC sẽ kết nối vào đây)")

        self.edit_pass = QLineEdit(device.password if device else "")
        self.edit_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit_pass.setPlaceholderText("Để trống nếu không dùng password (VNC)")

        lay.addRow("Tên máy:", self.edit_name)
        lay.addRow("IP / Host:", self.edit_host)
        lay.addRow("Giao thức:", self.combo_proto)
        lay.addRow("Port:", self.spin_port)
        lay.addRow(self.lbl_vnc_port, self.spin_vnc_port)
        lay.addRow("Password VNC:", self.edit_pass)

        btn_row = QHBoxLayout()
        btn_ok     = QPushButton("✅ Lưu")
        btn_cancel = QPushButton("Hủy")
        btn_ok.clicked.connect(self.accept)
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_ok)
        btn_row.addWidget(btn_cancel)
        lay.addRow(btn_row)

        self._on_proto_changed(proto_idx)

    def _on_proto_changed(self, idx: int) -> None:
        cur = self.spin_port.value()
        if idx == 1:   # HTTP / noVNC
            if cur in (5901, 5900, 7788):
                self.spin_port.setValue(8000)
            self.lbl_vnc_port.setVisible(True)
            self.spin_vnc_port.setVisible(True)
        else:          # VNC
            if cur in (7788, 8000, 8080):
                self.spin_port.setValue(5901)
            self.lbl_vnc_port.setVisible(False)
            self.spin_vnc_port.setVisible(False)

    def get_device(self) -> Device:
        _protos = {0: "vnc", 1: "http"}
        proto = _protos.get(self.combo_proto.currentIndex(), "vnc")
        old = self._device
        return Device(
            name      = self.edit_name.text().strip(),
            host      = self.edit_host.text().strip(),
            port      = self.spin_port.value(),
            password  = self.edit_pass.text(),
            protocol  = proto,
            ssh_user  = old.ssh_user if old else "root",
            ssh_pass  = old.ssh_pass if old else "alpine",
            ssh_port  = old.ssh_port if old else 22,
            vnc_port  = self.spin_vnc_port.value(),
        )


# ══════════════════════════════════════════════════════════════════════
# Fullscreen Device View
# ══════════════════════════════════════════════════════════════════════

_BTN_CTRL_STYLE = """
    QPushButton {
        background: #313244; color: #cdd6f4;
        border: 1px solid #45475a; border-radius: 10px;
        font-size: 11px; font-weight: bold;
    }
    QPushButton:hover  { background: #45475a; border-color: #89b4fa; }
    QPushButton:pressed { background: #585b70; }
"""


class FullscreenDeviceDialog(QDialog):
    """Dialog toàn màn hình 1 thiết bị + sidebar điều khiển."""

    def __init__(self, card: "ScreenCard", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Widget)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dev = card.device
        self.setWindowTitle(f"📱  {dev.name or dev.host}  —  {dev.host}:{dev.port}")
        from PyQt6.QtWidgets import QApplication
        available = QApplication.primaryScreen().availableGeometry()
        host_w = parent.width() if parent else available.width()
        host_h = parent.height() if parent else available.height()
        dialog_w = max(360, min(540, host_w - 40))
        dialog_h = max(500, min(820, host_h - 40))
        self.setFixedSize(dialog_w, dialog_h)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── WebView (chiếm hầu hết diện tích) ─────────────────────────
        self._card = card
        self._webview = card._webview
        self._view_wrap = QWidget()
        self._view_wrap.setStyleSheet("background: #000;")
        view_wrap = self._view_wrap
        v_lay = QVBoxLayout(view_wrap)
        v_lay.setContentsMargins(12, 12, 12, 12)

        if dev.protocol == "http" and self._webview:
            card._stack.removeWidget(self._webview)
            v_lay.addWidget(self._webview)

            card._stack.setCurrentWidget(card.lbl_screen)
            card.lbl_screen.setText("Đang xem fullscreen...")
        else:
            msg = QLabel("Hãy kết nối HTTP / noVNC trước khi mở fullscreen")
            msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
            msg.setStyleSheet("color: #a6adc8; font-size: 14px;")
            v_lay.addWidget(msg)

        root.addWidget(view_wrap, 1)

        # ── Sidebar phải ───────────────────────────────────────────────
        sidebar = QWidget()
        sidebar.setFixedWidth(88)
        sidebar.setStyleSheet(
            "background: #1e1e2e; border-left: 1px solid #313244;"
        )
        s_lay = QVBoxLayout(sidebar)
        s_lay.setContentsMargins(8, 16, 8, 16)
        s_lay.setSpacing(10)

        def _btn(icon: str, label: str) -> QPushButton:
            b = QPushButton(f"{icon}\n{label}")
            b.setFixedHeight(68)
            b.setStyleSheet(_BTN_CTRL_STYLE)
            return b

        btn_home   = _btn("🏠", "Home")
        btn_power  = _btn("⏻",  "Power")
        btn_vol_up = _btn("🔊", "Vol +")
        btn_vol_dn = _btn("🔉", "Vol −")

        # TrollVNC key mapping (docs chính thức):
        # Right click (mask=4) → Home/Menu | Middle click (mask=2) → Power
        # XF86AudioRaiseVolume (0x1008FF13) | XF86AudioLowerVolume (0x1008FF11)
        btn_home.clicked.connect(lambda: self._send_pointer_btn(2))    # right-click → Home
        btn_power.clicked.connect(lambda: self._send_pointer_btn(1))   # middle-click → Power
        btn_vol_up.clicked.connect(lambda: self._send_key(0x1008FF13, "AudioVolumeUp"))
        btn_vol_dn.clicked.connect(lambda: self._send_key(0x1008FF11, "AudioVolumeDown"))

        s_lay.addWidget(btn_home)
        s_lay.addWidget(btn_power)
        s_lay.addWidget(btn_vol_up)
        s_lay.addWidget(btn_vol_dn)
        s_lay.addStretch(1)

        lbl_info = QLabel(f"{dev.name or dev.host}\n{dev.host}")
        lbl_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_info.setStyleSheet("color: #585b70; font-size: 9px;")
        lbl_info.setWordWrap(True)
        s_lay.addWidget(lbl_info)

        btn_close = QPushButton("✕  Đóng")
        btn_close.setFixedHeight(36)
        btn_close.setStyleSheet(
            "QPushButton { background:#f38ba8; color:#1e1e2e; border-radius:8px;"
            " font-size:12px; font-weight:bold; }"
            "QPushButton:hover { background:#eba0ac; }"
        )
        btn_close.clicked.connect(self.close)
        s_lay.addWidget(btn_close)

        root.addWidget(sidebar)
        if parent:
            self.move(
                max(0, (parent.width() - dialog_w) // 2),
                max(0, (parent.height() - dialog_h) // 2),
            )
        else:
            self.move(available.center() - self.rect().center())

    def done(self, result: int) -> None:
        if self._webview and self._card:
            self._view_wrap.layout().removeWidget(self._webview)
            self._card._stack.addWidget(self._webview)
            self._card._stack.setCurrentWidget(self._webview)
            self._card.lbl_screen.setText("")
            self._card.set_connected()
            QTimer.singleShot(0, self._card._configure_rfb)
            self._webview = None
        super().done(result)

    # ── Helpers ────────────────────────────────────────────────────────

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._refresh_viewport)
        QTimer.singleShot(120, self._refresh_viewport)

    def _refresh_viewport(self) -> None:
        if not self._webview:
            return
        js = r"""
(function(){
    if(window.rfb){
        window.rfb.clipViewport=false;
        window.rfb.scaleViewport=true;
    }
    window.dispatchEvent(new Event('resize'));
})();
"""
        self._webview.page().runJavaScript(js)

    def _send_pointer_btn(self, btn_code: int) -> None:
        """
        Gửi mouse button event tới TrollVNC qua noVNC.
        btn_code: 0=left, 1=middle(Power), 2=right(Home)
        VNC mask: right=4, middle=2
        """
        if not self._webview:
            return
        # VNC button mask: left=1, middle=2, right=4
        vnc_mask = {0: 1, 1: 2, 2: 4}.get(btn_code, 4)
        js = f"""
(function(){{
    var btnCode = {btn_code};
    var vncMask = {vnc_mask};

    // Method 1: rfb private _sendPointerEvent (most reliable)
    if (window.rfb && typeof window.rfb._sendPointerEvent === 'function') {{
        window.rfb._sendPointerEvent(1, 1, vncMask);
        setTimeout(function(){{ window.rfb._sendPointerEvent(1, 1, 0); }}, 120);
        return;
    }}
    // Method 2: rfb public sendPointerEvent
    if (window.rfb && typeof window.rfb.sendPointerEvent === 'function') {{
        window.rfb.sendPointerEvent(1, 1, vncMask);
        setTimeout(function(){{ window.rfb.sendPointerEvent(1, 1, 0); }}, 120);
        return;
    }}
    // Method 3: synthetic DOM MouseEvent – thử nhiều selector
    var canvas = document.getElementById('noVNC_canvas')
              || document.querySelector('#noVNC_screen canvas')
              || document.querySelector('#noVNC_container canvas')
              || document.querySelector('canvas');
    if (!canvas) {{
        console.warn('noVNC: no canvas found; rfb methods:', window.rfb ? Object.getOwnPropertyNames(Object.getPrototypeOf(window.rfb)).filter(function(k){{return k.toLowerCase().includes('point')||k.toLowerCase().includes('send');}}).join(',') : 'rfb null');
        return;
    }}
    var r = canvas.getBoundingClientRect();
    var cx = r.left + Math.floor(r.width / 2);
    var cy = r.top  + Math.floor(r.height / 2);
    var opt = {{ bubbles:true, cancelable:true, view:window, clientX:cx, clientY:cy, button:btnCode }};
    canvas.dispatchEvent(new MouseEvent('mousedown', opt));
    setTimeout(function(){{ canvas.dispatchEvent(new MouseEvent('mouseup', opt)); }}, 120);
}})();
"""
        self._webview.page().runJavaScript(js)

    def _send_key(self, keysym: int, code: str = "") -> None:
        """
        Gửi key qua rfb.sendKey.
        Volume: rfb.sendKey(0x1008FF13, 'AudioVolumeUp', true)
        """
        if not self._webview:
            return
        code_js = f"'{code}'" if code else "null"
        js = f"""
(function(){{
    if (!window.rfb) {{ console.warn('rfb not ready'); return; }}
    try {{
        window.rfb.sendKey({keysym}, {code_js}, true);
        setTimeout(function(){{ window.rfb.sendKey({keysym}, {code_js}, false); }}, 100);
    }} catch(e) {{ console.error('sendKey:', e); }}
}})();
"""
        self._webview.page().runJavaScript(js)


# ══════════════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════════════
# Helper: widget phát callback khi resize (để tính lại số cột)
# ══════════════════════════════════════════════════════════════════════

class _ResizableWidget(QWidget):
    def __init__(self, on_resize_cb, on_selection_cb=None, parent=None):
        super().__init__(parent)
        self._on_resize_cb = on_resize_cb
        self._on_selection_cb = on_selection_cb
        self._selection_origin: Optional[QPoint] = None
        self._rubber_band = QRubberBand(QRubberBand.Shape.Rectangle, self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._on_resize_cb()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._selection_origin = event.position().toPoint()
            self._rubber_band.setGeometry(QRect(self._selection_origin, QSize()))
            self._rubber_band.show()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._selection_origin is not None:
            rect = QRect(
                self._selection_origin, event.position().toPoint()
            ).normalized()
            self._rubber_band.setGeometry(rect)
            if self._on_selection_cb:
                self._on_selection_cb(rect, False)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._selection_origin is not None:
            rect = self._rubber_band.geometry()
            self._rubber_band.hide()
            self._selection_origin = None
            if self._on_selection_cb:
                self._on_selection_cb(rect, True)
            event.accept()
            return
        super().mouseReleaseEvent(event)


# ══════════════════════════════════════════════════════════════════════
# Main Tab
# ══════════════════════════════════════════════════════════════════════

class ViewPhoneTab(QWidget):

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._devices:  list[Device]     = []
        self._clients:  dict[str, VNCClient] = {}
        self._cards:    list[ScreenCard] = []
        self._card_by_key: dict[str, ScreenCard] = {}
        self._sync_mode = False
        self._selected_card: Optional[ScreenCard] = None
        self._checked_cards: set[ScreenCard] = set()
        self._fullscreen_card: Optional[ScreenCard] = None
        self._preset_name   = "Độ trễ thấp"
        self._card_zoom     = 100   # percent, 40..250
        self._page_size     = 1
        self._current_page  = 0
        self._connect_queue: deque[Device] = deque()
        self._connect_inflight: set[str] = set()
        self._connect_attempts: dict[str, int] = {}
        self._manual_connect_only = True
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._layout_timer.setInterval(35)
        self._layout_timer.timeout.connect(self._run_pending_layout)
        self._pending_fullscreen_layout = False
        self._zoom_timer = QTimer(self)
        self._zoom_timer.setSingleShot(True)
        self._zoom_timer.setInterval(70)
        self._zoom_timer.timeout.connect(self._apply_zoom)
        self._viewport_refresh_timer = QTimer(self)
        self._viewport_refresh_timer.setSingleShot(True)
        self._viewport_refresh_timer.setInterval(90)
        self._viewport_refresh_timer.timeout.connect(
            self._refresh_http_viewport
        )
        self._farm_maintenance_timer = QTimer(self)
        self._farm_maintenance_timer.setTimerType(Qt.TimerType.CoarseTimer)
        self._farm_maintenance_timer.setInterval(30000)
        self._farm_maintenance_timer.timeout.connect(
            self._maintain_view_performance
        )
        self._farm_maintenance_timer.start()
        self._keep_awake_cards: set[ScreenCard] = set()
        self._keep_awake_timer = QTimer(self)
        self._keep_awake_timer.setTimerType(Qt.TimerType.CoarseTimer)
        self._keep_awake_timer.setInterval(60000)
        self._keep_awake_timer.timeout.connect(self._send_keep_awake)
        self._paste_queue: deque[int] = deque()
        self._paste_clients: list[VNCClient] = []
        self._paste_timer = QTimer(self)
        self._paste_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._paste_timer.setInterval(35)
        self._paste_timer.timeout.connect(self._send_next_paste_key)
        self._phone_clipboard_timer = QTimer(self)
        self._phone_clipboard_timer.setTimerType(Qt.TimerType.CoarseTimer)
        self._phone_clipboard_timer.setInterval(1000)
        self._phone_clipboard_timer.timeout.connect(
            self._poll_fullscreen_phone_clipboard
        )
        self._last_phone_clipboard: Optional[str] = None

        self._build_ui()
        self._paste_shortcut = QShortcut(
            QKeySequence.StandardKey.Paste, self
        )
        self._paste_shortcut.setContext(
            Qt.ShortcutContext.ApplicationShortcut
        )
        self._paste_shortcut.activated.connect(
            self._paste_from_keyboard_shortcut
        )
        self._load_devices()
        self._refresh_cards()

    def _log(self, tag: str, msg: str) -> None:
        from PyQt6.QtCore import QDateTime
        ts = QDateTime.currentDateTime().toString("hh:mm:ss")
        self.log_view.append(f"[{ts}] [{tag}] {msg}")
        # giữ cuộn xuống cuối
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    # ── UI Build ──────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # log_view vẫn tạo nhưng ẩn (dùng nội bộ, không hiển thị)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.hide()

        # ── Toolbar ────────────────────────────────────────────────
        tb = QHBoxLayout()
        tb.setSpacing(4)

        def _vsep():
            separator = QFrame()
            separator.setFrameShape(QFrame.Shape.VLine)
            separator.setStyleSheet("color: #30363d;")
            return separator

        self.btn_add = QPushButton("➕ Thêm máy")
        self.btn_add.setProperty("class", "secondary")
        self.btn_add.clicked.connect(self._on_add_device)

        btn_edit = QPushButton("✏ Sửa")
        btn_edit.setProperty("class", "secondary")
        btn_edit.clicked.connect(self._on_edit_selected)

        btn_delete = QPushButton("🗑 Xóa")
        btn_delete.setStyleSheet(
            "QPushButton { background:#dc2626; color:white; border:none;"
            " border-radius:6px; padding:7px 16px; font-weight:bold; }"
            "QPushButton:hover { background:#ef4444; }"
            "QPushButton:pressed { background:#991b1b; }"
        )
        btn_delete.clicked.connect(self._on_delete_selected)

        self.btn_connect_all = QPushButton("🔗 Kết nối trang")
        self.btn_connect_all.clicked.connect(self._on_connect_all)

        self.btn_disconnect_all = QPushButton("⛔ Ngắt tất cả")
        self.btn_disconnect_all.setProperty("class", "danger")
        self.btn_disconnect_all.clicked.connect(self._on_disconnect_all)

        btn_connect_selected = QPushButton("🔌 Kết nối")
        btn_connect_selected.setProperty("class", "secondary")
        btn_connect_selected.setToolTip("Kết nối máy đang được chọn")
        btn_connect_selected.clicked.connect(self._on_connect_selected)

        btn_disconnect_selected = QPushButton("⛔ Ngắt kết nối")
        btn_disconnect_selected.setProperty("class", "danger")
        btn_disconnect_selected.setToolTip(
            "Ngắt kết nối máy hoặc nhóm máy đang được chọn"
        )
        btn_disconnect_selected.clicked.connect(
            self._on_disconnect_selected
        )

        btn_home = QPushButton("🏠 Home")
        btn_power = QPushButton("⏻ Power")
        btn_app = QPushButton("⧉ App Switch")
        self.btn_keep_awake = QPushButton("☀ Giữ sáng: TẮT")
        self.btn_keep_awake.setCheckable(True)
        for button in (
            btn_home,
            btn_power,
            btn_app,
            self.btn_keep_awake,
        ):
            button.setProperty("class", "secondary")
        btn_home.clicked.connect(self._send_home_control)
        btn_power.clicked.connect(self._send_power_control)
        btn_app.clicked.connect(self._send_app_switcher_control)
        self.btn_keep_awake.toggled.connect(self._on_keep_awake_toggled)

        self.btn_sync = QPushButton("🔄 Sync: TẮT")
        self.btn_sync.setCheckable(True)
        self.btn_sync.setProperty("class", "secondary")
        self.btn_sync.toggled.connect(self._on_sync_toggled)

        self.lbl_device_count = QLabel("0 máy")
        self.lbl_device_count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_device_count.setStyleSheet("color: #a6adc8; font-size: 11px;")

        from PyQt6.QtWidgets import QComboBox
        self.combo_quality = QComboBox()
        self.combo_quality.addItems(list(_QUALITY_PRESETS.keys()))
        self.combo_quality.setCurrentText(self._preset_name)
        self.combo_quality.setFixedWidth(110)
        self.combo_quality.setToolTip("Chất lượng stream: ảnh hưởng FPS, bandwidth, CPU")
        self.combo_quality.currentTextChanged.connect(self._on_quality_changed)

        tb.addWidget(self.btn_add)
        tb.addWidget(btn_edit)
        tb.addWidget(btn_delete)
        tb.addWidget(_vsep())
        tb.addWidget(self.btn_connect_all)
        tb.addWidget(self.btn_disconnect_all)
        tb.addWidget(_vsep())
        tb.addWidget(btn_home)
        tb.addWidget(btn_power)
        tb.addWidget(btn_app)
        tb.addWidget(self.btn_keep_awake)
        tb.addStretch(1)
        tb.addWidget(self.lbl_device_count)
        tb.addStretch(1)
        tb.addWidget(QLabel("📶"))
        tb.addWidget(self.combo_quality)
        tb.addWidget(self.btn_sync)
        root.addLayout(tb)

        # ── Grid (scrollable, dynamic columns) ──────────────────────
        self._scroll_area = QScrollArea()
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self._grid_widget = _ResizableWidget(
            self._on_viewport_resized, self._on_rubber_selection
        )
        self._grid_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._grid = QGridLayout(self._grid_widget)
        self._grid.setSpacing(10)
        self._grid.setContentsMargins(8, 8, 8, 8)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

        self._scroll_area.setWidget(self._grid_widget)
        root.addWidget(self._scroll_area, 1)

        self._page_bar_widget = QWidget()
        page_bar = QHBoxLayout(self._page_bar_widget)
        page_bar.setContentsMargins(0, 0, 0, 0)
        page_bar.setSpacing(6)
        self.btn_page_prev = QPushButton("◀ Trước")
        self.btn_page_next = QPushButton("Sau ▶")
        self.lbl_page = QLabel("Trang 1 / 1")
        self.lbl_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_page.setStyleSheet("color:#a6adc8; font-size:11px;")
        self.btn_page_prev.setProperty("class", "secondary")
        self.btn_page_next.setProperty("class", "secondary")
        self.btn_page_prev.clicked.connect(lambda: self._change_page(-1))
        self.btn_page_next.clicked.connect(lambda: self._change_page(1))
        page_bar.addStretch(1)
        page_bar.addWidget(self.btn_page_prev)
        page_bar.addWidget(self.lbl_page)
        page_bar.addWidget(self.btn_page_next)
        page_bar.addStretch(1)
        root.addWidget(self._page_bar_widget)
        self._page_bar_widget.hide()

        self._fullscreen_controls = QWidget(self._scroll_area.viewport())
        self._fullscreen_controls.setObjectName("fullscreenControls")
        self._fullscreen_controls.setFixedWidth(92)
        self._fullscreen_controls.setStyleSheet(
            "QWidget#fullscreenControls {"
            " background:#181825; border:1px solid #313244;"
            " border-radius:12px;"
            "}"
        )
        fullscreen_controls_layout = QVBoxLayout(self._fullscreen_controls)
        fullscreen_controls_layout.setContentsMargins(8, 8, 8, 8)
        fullscreen_controls_layout.setSpacing(7)

        self.btn_fullscreen_home = QPushButton("🏠 Home")
        self.btn_fullscreen_power = QPushButton("⏻ Power")
        self.btn_fullscreen_paste = QPushButton("📋 Dán")
        self.btn_fullscreen_capture = QPushButton("📸 Chụp")
        self.btn_close_fullscreen = QPushButton("✕ Đóng")

        for button in (
            self.btn_fullscreen_home,
            self.btn_fullscreen_power,
            self.btn_fullscreen_paste,
            self.btn_fullscreen_capture,
            self.btn_close_fullscreen,
        ):
            button.setFixedHeight(36)
            button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            button.setStyleSheet(
                "QPushButton { background:#313244; color:#cdd6f4;"
                " border:1px solid #45475a; border-radius:8px;"
                " padding:0 12px; font-size:11px; font-weight:bold; }"
                "QPushButton:hover { background:#45475a; border-color:#89b4fa; }"
            )

        self.btn_close_fullscreen.setStyleSheet(
            "QPushButton { background:#f38ba8; color:#1e1e2e; border-radius:8px;"
            " padding:0 12px; font-size:11px; font-weight:bold; }"
            "QPushButton:hover { background:#eba0ac; }"
        )
        self.btn_fullscreen_home.pressed.connect(
            lambda: self._send_http_button(2, True)
        )
        self.btn_fullscreen_home.released.connect(
            lambda: self._send_http_button(2, False)
        )
        self.btn_fullscreen_power.pressed.connect(
            lambda: self._send_http_button(1, True)
        )
        self.btn_fullscreen_power.released.connect(
            lambda: self._send_http_button(1, False)
        )
        self.btn_fullscreen_paste.clicked.connect(
            self._paste_clipboard_to_selected
        )
        self.btn_fullscreen_capture.clicked.connect(
            self._capture_fullscreen_to_clipboard
        )
        self.btn_close_fullscreen.clicked.connect(self._exit_fullscreen)

        fullscreen_controls_layout.addWidget(self.btn_fullscreen_home)
        fullscreen_controls_layout.addWidget(self.btn_fullscreen_power)
        fullscreen_controls_layout.addWidget(self.btn_fullscreen_paste)
        fullscreen_controls_layout.addWidget(self.btn_fullscreen_capture)
        fullscreen_controls_layout.addWidget(self.btn_close_fullscreen)
        self._fullscreen_controls.adjustSize()
        self._fullscreen_controls.hide()

        # ── Zoom bar ──────────────────────────────────────────────
        ctrl = QHBoxLayout()
        ctrl.setSpacing(4)

        # Zoom controls
        from PyQt6.QtWidgets import QSlider
        btn_zoom_out = QPushButton("−")
        btn_zoom_out.setFixedWidth(26)
        btn_zoom_out.setProperty("class", "secondary")
        btn_zoom_out.setToolTip("Thu nhỏ")

        btn_zoom_in = QPushButton("+")
        btn_zoom_in.setFixedWidth(26)
        btn_zoom_in.setProperty("class", "secondary")
        btn_zoom_in.setToolTip("Phóng to")

        self.slider_zoom = QSlider(Qt.Orientation.Horizontal)
        self.slider_zoom.setRange(40, 250)
        self.slider_zoom.setValue(self._card_zoom)
        self.slider_zoom.setFixedWidth(110)
        self.slider_zoom.setToolTip("Kéo để thay đổi kích thước card")

        self.lbl_zoom = QLabel(f"{self._card_zoom}%")
        self.lbl_zoom.setFixedWidth(36)
        self.lbl_zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_zoom.setStyleSheet("color: #a6adc8; font-size: 11px;")

        def _zoom_out():
            self.slider_zoom.setValue(max(40, self.slider_zoom.value() - 10))
        def _zoom_in():
            self.slider_zoom.setValue(min(250, self.slider_zoom.value() + 10))

        btn_zoom_out.clicked.connect(_zoom_out)
        btn_zoom_in.clicked.connect(_zoom_in)
        self.slider_zoom.valueChanged.connect(self._on_zoom_changed)

        ctrl.addWidget(btn_connect_selected)
        ctrl.addWidget(btn_disconnect_selected)
        ctrl.addStretch(1)
        ctrl.addWidget(QLabel("🔍"))
        ctrl.addWidget(btn_zoom_out)
        ctrl.addWidget(self.slider_zoom)
        ctrl.addWidget(btn_zoom_in)
        ctrl.addWidget(self.lbl_zoom)
        root.addLayout(ctrl)

    # ── Card management ───────────────────────────────────────────────

    def _card_size(self) -> tuple[int, int]:
        w = max(80, int(_BASE_CARD_W * self._card_zoom / 100))
        h = max(140, int(_BASE_CARD_H * self._card_zoom / 100))
        return w, h

    def _refresh_cards(self) -> None:
        """Đồng bộ danh sách _cards với _devices (tạo/xóa card động)."""
        card_w, card_h = self._card_size()
        selected_keys = {
            f"{card.device.host}:{card.device.port}"
            for card in self._checked_cards
            if card.device
        }
        selected_key = (
            f"{self._selected_card.device.host}:"
            f"{self._selected_card.device.port}"
            if self._selected_card and self._selected_card.device
            else None
        )

        # Xóa card thừa
        while len(self._cards) > len(self._devices):
            card = self._cards.pop()
            self._checked_cards.discard(card)
            self._grid.removeWidget(card)
            card.setParent(None)
            card.deleteLater()

        # Tạo thêm card nếu thiếu
        while len(self._cards) < len(self._devices):
            card = ScreenCard()
            card.resize_card(card_w, card_h)
            card.tap_signal.connect(self._on_card_tap)
            card.selected_signal.connect(self._on_card_selected)
            card.fullscreen_signal.connect(self._on_fullscreen)
            card.web_session_finished.connect(self._on_web_session_finished)
            self._cards.append(card)

        # Cập nhật dữ liệu từng card
        queued_keys = {
            f"{dev.host}:{dev.port}" for dev in self._connect_queue
        }
        queued_keys.update(self._connect_inflight)
        for card, dev in zip(self._cards, self._devices):
            card.resize_card(card_w, card_h)
            card.set_device(dev)
            key = f"{dev.host}:{dev.port}"
            cli = self._clients.get(key)
            if dev.protocol == "http" and card._webview_loading:
                card.client = None
                card._stack.setCurrentWidget(card._webview)
                card.set_connecting()
            elif dev.protocol == "http" and card._webview_url:
                card.client = None
                card._stack.setCurrentWidget(card._webview)
                card.set_connected()
            elif f"{dev.host}:{dev.port}" in queued_keys:
                card.client = None
                card._stack.setCurrentWidget(card.lbl_screen)
                card.set_connecting()
            elif cli and cli.isRunning():
                card.client = cli
                card.set_connected()
            else:
                card.client = None
                card.set_disconnected()
                card.lbl_screen.setText("Chưa kết nối")
        self._sort_devices_and_cards()
        self._card_by_key = {
            f"{card.device.host}:{card.device.port}": card
            for card in self._cards
            if card.device
        }
        self._checked_cards = {
            card for card in self._cards
            if card.device
            and f"{card.device.host}:{card.device.port}" in selected_keys
        }
        self._selected_card = next(
            (
                card for card in self._cards
                if card.device
                and f"{card.device.host}:{card.device.port}" == selected_key
            ),
            None,
        )
        for card in self._cards:
            card._selected = False
        self._apply_group_selection()
        self._current_page = min(self._current_page, self._page_count() - 1)
        self._apply_page_state(connect_missing=False)
        self._relayout_grid()

    @staticmethod
    def _device_sort_key(device: Device) -> tuple:
        """Natural sort: A-Z, then numeric chunks (Phone 2 before Phone 10)."""
        label = (device.name or device.host).strip().casefold()
        chunks = re.split(r"(\d+)", label)
        natural = tuple(
            (0, int(chunk)) if chunk.isdigit() else (1, chunk)
            for chunk in chunks
            if chunk
        )
        leading_group = 0 if label[:1].isalpha() else 1
        return leading_group, natural, device.host.casefold(), device.port

    def _sort_devices_and_cards(self) -> None:
        if len(self._devices) < 2:
            return
        pairs = list(zip(self._devices, self._cards))
        pairs.sort(key=lambda pair: self._device_sort_key(pair[0]))
        self._devices[:] = [device for device, _ in pairs]
        self._cards[:] = [card for _, card in pairs]

    def _page_count(self) -> int:
        return max(1, (len(self._cards) + self._page_size - 1) // self._page_size)

    def _calculate_page_capacity(self) -> int:
        viewport = self._scroll_area.viewport()
        card_w, card_h = self._card_size()
        spacing = self._grid.spacing()
        margins = self._grid.contentsMargins()
        avail_w = max(
            card_w,
            viewport.width() - margins.left() - margins.right(),
        )
        avail_h = max(
            card_h,
            viewport.height() - margins.top() - margins.bottom(),
        )
        columns = max(1, (avail_w + spacing) // (card_w + spacing))
        rows = max(1, (avail_h + spacing) // (card_h + spacing))
        return max(1, columns * rows)

    def _update_page_capacity(self) -> bool:
        new_size = self._calculate_page_capacity()
        if new_size == self._page_size:
            return False

        first_visible_index = self._current_page * self._page_size
        self._page_size = new_size
        self._current_page = min(
            first_visible_index // self._page_size,
            self._page_count() - 1,
        )
        return True

    def _page_cards(self) -> list[ScreenCard]:
        start = self._current_page * self._page_size
        return self._cards[start:start + self._page_size]

    def _page_devices(self) -> list[Device]:
        start = self._current_page * self._page_size
        return self._devices[start:start + self._page_size]

    def _active_stream_cards(self, page_cards: list[ScreenCard]) -> set[ScreenCard]:
        prioritized: list[ScreenCard] = []
        page_set = set(page_cards)

        def add(card: ScreenCard | None) -> None:
            if card and card in page_set and card not in prioritized:
                prioritized.append(card)

        add(self._fullscreen_card)
        add(self._selected_card)
        for card in page_cards:
            if card in self._checked_cards:
                add(card)

        budget = _MAX_ACTIVE_PAGE_STREAMS
        for card in page_cards:
            if len(prioritized) >= budget:
                break
            add(card)
        return set(prioritized[:budget])

    def _apply_page_state(self, connect_missing: bool = False) -> None:
        page_cards = self._page_cards()
        visible_cards = set(page_cards)
        active_cards = self._active_stream_cards(page_cards)
        for card in self._cards:
            visible = card in visible_cards
            if card.isHidden() == visible:
                card.setVisible(visible)
            card.set_stream_active(card in active_cards)

        total_pages = self._page_count()
        self._page_bar_widget.setVisible(total_pages > 1)
        visible_count = len(visible_cards)
        render_note = ""
        if visible_count > len(active_cards):
            render_note = f"  •  render {len(active_cards)}"
        self.lbl_page.setText(
            f"Trang {self._current_page + 1} / {total_pages}"
            f"  •  {visible_count} máy"
            f"{render_note}"
        )
        self.btn_page_prev.setEnabled(self._current_page > 0)
        self.btn_page_next.setEnabled(self._current_page + 1 < total_pages)

        if connect_missing and not self._manual_connect_only:
            self._queue_page_connections()

    def _change_page(self, delta: int) -> None:
        if self._fullscreen_card:
            self._exit_fullscreen()
        new_page = max(
            0, min(self._page_count() - 1, self._current_page + delta)
        )
        if new_page == self._current_page:
            return
        self._checked_cards.clear()
        self._selected_card = None
        self._apply_group_selection()
        self._current_page = new_page
        self._apply_page_state(connect_missing=False)
        self._relayout_grid()

    def _queue_page_connections(self) -> None:
        queued_keys = {
            f"{dev.host}:{dev.port}" for dev in self._connect_queue
        }
        for dev in self._page_devices():
            if dev.protocol == "http":
                card = self._find_card(dev)
                if card and (card._webview_loading or card._webview_url):
                    continue
                key = f"{dev.host}:{dev.port}"
                if key not in self._connect_inflight and key not in queued_keys:
                    self._connect_queue.append(dev)
                    queued_keys.add(key)
                    if card:
                        card._stack.setCurrentWidget(card.lbl_screen)
                        card.set_connecting()
            else:
                self._connect_device(dev)
        self._connect_next_queued()

    def _update_device_count(self) -> None:
        total = len(self._devices)
        checked = len(self._checked_cards)
        text = f"{total} máy"
        if checked:
            text += f"  •  đã chọn {checked}"
        self.lbl_device_count.setText(text)

    def _relayout_grid(self) -> None:
        """Tính lại số cột dựa trên chiều rộng viewport, sắp xếp lại card."""
        if self._update_page_capacity():
            self._apply_page_state(connect_missing=False)
        page_cards = self._page_cards()
        if not page_cards:
            return
        if self._fullscreen_card:
            self._layout_fullscreen_card()
            return
        card_w, card_h = self._card_size()
        spacing    = self._grid.spacing()
        margins    = self._grid.contentsMargins()
        avail_w    = self._scroll_area.viewport().width() - margins.left() - margins.right()
        n_cols     = max(1, (avail_w + spacing) // (card_w + spacing))

        # Xóa tất cả khỏi grid (không xóa widget, chỉ xóa khỏi layout)
        for card in self._cards:
            self._grid.removeWidget(card)

        # Reset stretch cũ
        for c in range(self._grid.columnCount() + 1):
            self._grid.setColumnStretch(c, 0)
        for r in range(self._grid.rowCount() + 1):
            self._grid.setRowStretch(r, 0)

        # Thêm lại theo số cột mới
        for i, card in enumerate(page_cards):
            card.resize_card(card_w, card_h)
            row = i // n_cols
            col = i % n_cols
            self._grid.addWidget(
                card, row, col,
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
            )

        # Cột cuối + hàng cuối stretch để card không bị kéo dài
        self._grid.setColumnStretch(n_cols, 1)
        n_rows = (len(page_cards) + n_cols - 1) // n_cols
        self._grid.setRowStretch(n_rows, 1)

    def _on_viewport_resized(self) -> None:
        self._pending_fullscreen_layout = self._fullscreen_card is not None
        self._layout_timer.start()

    def _run_pending_layout(self) -> None:
        if self._pending_fullscreen_layout and self._fullscreen_card:
            self._layout_fullscreen_card()
        else:
            self._repage_and_relayout()

    def _repage_and_relayout(self) -> None:
        self._update_page_capacity()
        self._apply_page_state(connect_missing=False)
        self._relayout_grid()

    def _on_zoom_changed(self, val: int) -> None:
        self._card_zoom = val
        self.lbl_zoom.setText(f"{val}%")
        if self._fullscreen_card:
            return
        self._zoom_timer.start()

    def _apply_zoom(self) -> None:
        if self._fullscreen_card:
            return
        card_w, card_h = self._card_size()
        for card in self._page_cards():
            card.resize_card(card_w, card_h)
        self._repage_and_relayout()

    # ── Device management ─────────────────────────────────────────────

    def _on_add_device(self) -> None:
        dlg = DeviceDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            dev = dlg.get_device()
            if dev.host:
                self._devices.append(dev)
                self._refresh_cards()
                self._save_devices()

    def _on_edit_selected(self) -> None:
        card = self._selected_card
        if not card or not card.device:
            return
        dlg = DeviceDialog(device=card.device, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_dev = dlg.get_device()
            try:
                idx = self._devices.index(card.device)
                self._devices[idx] = new_dev
                self._refresh_cards()
                self._save_devices()
            except ValueError:
                pass

    def _on_delete_selected(self) -> None:
        card = self._selected_card
        if not card or not card.device:
            return
        if QMessageBox.question(
            self, "Xóa máy", f"Xóa {card.device.name or card.device.host}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        ) == QMessageBox.StandardButton.Yes:
            dev = card.device
            key = f"{dev.host}:{dev.port}"
            was_inflight = key in self._connect_inflight
            try:
                if self._fullscreen_card is card:
                    self._exit_fullscreen()

                self._connect_queue = deque(
                    queued_dev
                    for queued_dev in self._connect_queue
                    if f"{queued_dev.host}:{queued_dev.port}" != key
                )
                if was_inflight:
                    self._connect_inflight.discard(key)
                    self._connect_attempts.pop(key, None)

                if dev.protocol == "http":
                    card.hide_webview()
                else:
                    self._disconnect_key(key)

                self._keep_awake_cards.discard(card)
                self._checked_cards.discard(card)
                self._grid.removeWidget(card)
                self._cards.remove(card)
                self._devices.remove(dev)
                self._selected_card = None

                card.setParent(None)
                card.deleteLater()
                self._save_devices()
                self._refresh_cards()

                if was_inflight:
                    QTimer.singleShot(0, self._connect_next_queued)
            except ValueError:
                pass

    def _on_card_selected(self, card: ScreenCard, ctrl_pressed: bool = False) -> None:
        if ctrl_pressed:
            if card in self._checked_cards:
                self._checked_cards.discard(card)
            else:
                self._checked_cards.add(card)
            self._selected_card = card
            self._apply_group_selection()
            return

        self._checked_cards = {card}
        self._selected_card = card
        self._apply_group_selection()

    def _apply_group_selection(self) -> None:
        for item in self._cards:
            item.set_selected(item in self._checked_cards)
        self._update_device_count()
        if not self._fullscreen_card:
            self._apply_page_state(connect_missing=False)

    def _maintain_view_performance(self) -> None:
        if self._fullscreen_card:
            for card in self._cards:
                card.set_stream_active(card is self._fullscreen_card)
            return
        self._apply_page_state(connect_missing=False)

    def _on_rubber_selection(self, rect: QRect, final: bool) -> None:
        if self._fullscreen_card:
            return
        selected = {
            card for card in self._cards
            if card.isVisible() and rect.intersects(card.geometry())
        }
        self._checked_cards = selected
        self._selected_card = next(iter(selected), None)
        self._apply_group_selection()

    def _on_fullscreen(self, card: ScreenCard) -> None:
        if not card.device or not card._webview:
            return
        if self._fullscreen_card is card:
            self._exit_fullscreen()
            return
        self._fullscreen_card = card
        preset = self._preset()
        card.apply_http_quality(
            min(preset["novnc_q"], _FULLSCREEN_HTTP_MAX_QUALITY),
            preset["novnc_c"],
        )
        for item in self._cards:
            active = item is card
            item.setVisible(active)
            item.set_stream_active(active)
        self._fullscreen_controls.show()
        self._fullscreen_controls.raise_()
        self._layout_fullscreen_card()
        self._last_phone_clipboard = None
        self._phone_clipboard_timer.start()
        QTimer.singleShot(60, self._refresh_http_viewport)
        QTimer.singleShot(240, self._refresh_http_viewport)

    def _layout_fullscreen_card(self) -> None:
        card = self._fullscreen_card
        if not card:
            return

        viewport = self._scroll_area.viewport()
        side_gap = 10
        outer_margin = 14
        self._fullscreen_controls.adjustSize()
        controls_w = self._fullscreen_controls.width()

        available_w = max(
            220,
            viewport.width() - controls_w - side_gap - (outer_margin * 2),
        )
        available_h = max(280, viewport.height() - (outer_margin * 2))
        phone_ratio = card._framebuffer_ratio or 0.50

        screen_h = min(
            _FULLSCREEN_MAX_SCREEN_H,
            max(1, available_h - 26),
            max(1, available_w - 2) / phone_ratio,
        )
        screen_w = screen_h * phone_ratio
        card_w = max(1, round(screen_w) + 2)
        card_h = max(27, round(screen_h) + 26)
        card.resize_card(card_w, card_h)

        self._grid.setContentsMargins(
            outer_margin,
            outer_margin,
            outer_margin,
            outer_margin,
        )
        for item in self._cards:
            self._grid.removeWidget(item)
        self._grid.addWidget(card, 0, 0, Qt.AlignmentFlag.AlignCenter)
        self._grid.setColumnStretch(0, 1)
        self._grid.setRowStretch(0, 1)
        card.show()
        self._grid.activate()

        QTimer.singleShot(0, self._position_fullscreen_controls)
        self._viewport_refresh_timer.start()

    def _position_fullscreen_controls(self) -> None:
        card = self._fullscreen_card
        if not card:
            return
        viewport = self._scroll_area.viewport()
        side_gap = 10
        outer_margin = 14
        self._fullscreen_controls.adjustSize()

        card_top_left = card.mapTo(viewport, QPoint(0, 0))
        controls_x = card_top_left.x() + card.width() + side_gap
        max_x = viewport.width() - self._fullscreen_controls.width() - outer_margin
        controls_y = (
            card_top_left.y()
            + (card.height() - self._fullscreen_controls.height()) // 2
        )
        max_y = viewport.height() - self._fullscreen_controls.height() - outer_margin
        self._fullscreen_controls.move(
            max(outer_margin, min(controls_x, max_x)),
            max(outer_margin, min(controls_y, max_y)),
        )
        self._fullscreen_controls.raise_()

    def _refresh_http_viewport(self) -> None:
        card = self._fullscreen_card
        if not card or not card._webview:
            return
        script = (
            "(function(){"
            "var resize=document.getElementById('noVNC_setting_resize');"
            "if(resize&&resize.value!=='scale'){resize.value='scale';"
            "resize.dispatchEvent(new Event('change',{bubbles:true}));}"
            "window.dispatchEvent(new Event('resize'));"
            "var canvas=document.getElementById('noVNC_canvas')||"
            "document.querySelector('#noVNC_screen canvas')||"
            "document.querySelector('canvas');"
            "if(!canvas||!canvas.width||!canvas.height)return null;"
            "return [canvas.width,canvas.height];"
            "})()"
        )

        def _updated(size) -> None:
            if card is not self._fullscreen_card:
                return
            if (
                not isinstance(size, list)
                or len(size) != 2
                or not size[0]
                or not size[1]
            ):
                return
            ratio = float(size[0]) / float(size[1])
            if ratio <= 0 or ratio > 4:
                return
            if (
                card._framebuffer_ratio is None
                or abs(card._framebuffer_ratio - ratio) > 0.002
            ):
                card._framebuffer_ratio = ratio
                self._layout_fullscreen_card()

        card._webview.page().runJavaScript(script, _updated)

    def _send_http_button(self, button: int, down: bool) -> None:
        card = self._fullscreen_card
        if not card:
            return
        card.send_http_mouse_button(button, down)

    def _capture_fullscreen_to_clipboard(self) -> None:
        card = self._fullscreen_card
        if not card or not card._webview or not card._webview_url:
            self._log("Chụp màn hình", "Chỉ chụp khi máy đang mở fullscreen")
            return

        self.btn_fullscreen_capture.setEnabled(False)
        self.btn_fullscreen_capture.setText("Đang chụp...")
        script = """
(function(){
    var canvas=document.getElementById('noVNC_canvas')
        ||document.querySelector('#noVNC_screen canvas')
        ||document.querySelector('#noVNC_container canvas')
        ||document.querySelector('canvas');
    if(!canvas || !canvas.width || !canvas.height) return null;
    try {
        return canvas.toDataURL('image/png');
    } catch(error) {
        return null;
    }
})();
"""

        def _restore_button() -> None:
            self.btn_fullscreen_capture.setEnabled(True)
            self.btn_fullscreen_capture.setText("📸 Chụp")

        def _copy_webview_fallback() -> None:
            if card is not self._fullscreen_card or not card._webview:
                _restore_button()
                return
            pixmap = card._webview.grab()
            if pixmap.isNull():
                self._log("Chụp màn hình", "Không lấy được hình ảnh")
            else:
                from PyQt6.QtWidgets import QApplication
                QApplication.clipboard().setPixmap(pixmap)
                self._log(
                    "Chụp màn hình",
                    f"Đã lưu ảnh {pixmap.width()}x{pixmap.height()} "
                    "vào clipboard PC",
                )
            _restore_button()

        def _received(data_url) -> None:
            if card is not self._fullscreen_card:
                _restore_button()
                return
            if not isinstance(data_url, str) or "," not in data_url:
                _copy_webview_fallback()
                return
            try:
                image_data = base64.b64decode(
                    data_url.split(",", 1)[1], validate=True
                )
                pixmap = QPixmap()
                if not pixmap.loadFromData(image_data, "PNG"):
                    raise ValueError("Dữ liệu PNG không hợp lệ")
                from PyQt6.QtWidgets import QApplication
                QApplication.clipboard().setPixmap(pixmap)
                self._log(
                    "Chụp màn hình",
                    f"Đã lưu ảnh {pixmap.width()}x{pixmap.height()} "
                    "vào clipboard PC",
                )
                _restore_button()
            except Exception:
                _copy_webview_fallback()

        card._webview.page().runJavaScript(script, _received)

    def _poll_fullscreen_phone_clipboard(self) -> None:
        card = self._fullscreen_card
        if (
            not card
            or not card._webview
            or not card._webview_url
            or not card.device
            or card.device.protocol != "http"
        ):
            return

        script = """
(function(){
    var field=document.getElementById('noVNC_clipboard_text');
    return field ? field.value : null;
})();
"""

        def _received(text) -> None:
            if card is not self._fullscreen_card or not isinstance(text, str):
                return
            if self._last_phone_clipboard is None:
                self._last_phone_clipboard = text
                return
            if text == self._last_phone_clipboard:
                return

            self._last_phone_clipboard = text
            if not text:
                return

            from PyQt6.QtWidgets import QApplication
            clipboard = QApplication.clipboard()
            if clipboard.text() != text:
                clipboard.setText(text)
                self._log(
                    "Clipboard",
                    f"Đã nhận {len(text)} ký tự từ "
                    f"{card.device.name or card.device.host}",
                )

        card._webview.page().runJavaScript(script, _received)

    def _exit_fullscreen(self) -> None:
        card = self._fullscreen_card
        if not card:
            return
        self._phone_clipboard_timer.stop()
        self._last_phone_clipboard = None
        self._fullscreen_card = None
        self._viewport_refresh_timer.stop()
        self._fullscreen_controls.hide()
        self._grid.setContentsMargins(8, 8, 8, 8)
        preset = self._preset()
        card.apply_http_quality(
            min(preset["novnc_q"], _GRID_HTTP_MAX_QUALITY),
            preset["novnc_c"],
        )
        card_w, card_h = self._card_size()
        for item in self._page_cards():
            item.resize_card(card_w, card_h)
        self._apply_page_state(connect_missing=False)
        self._relayout_grid()
        QTimer.singleShot(40, lambda: self._refresh_card_viewport(card))

    @staticmethod
    def _refresh_card_viewport(card: ScreenCard) -> None:
        if not card._webview:
            return
        card._webview.page().runJavaScript(
            "window.dispatchEvent(new Event('resize'));"
        )

    # ── Connection ────────────────────────────────────────────────────

    def _on_connect_selected(self) -> None:
        targets = self._selected_target_cards(include_sync=False)
        queued_keys = {
            f"{dev.host}:{dev.port}" for dev in self._connect_queue
        }
        for card in targets:
            if card and card.device:
                dev = card.device
                if dev.protocol != "http":
                    self._connect_device(dev)
                    continue
                key = f"{dev.host}:{dev.port}"
                if (
                    key not in self._connect_inflight
                    and key not in queued_keys
                    and not card._webview_loading
                    and not card._webview_url
                ):
                    self._connect_queue.append(dev)
                    queued_keys.add(key)
                    card._stack.setCurrentWidget(card.lbl_screen)
                    card.set_connecting()
        self._connect_next_queued()

    def _on_disconnect_selected(self) -> None:
        targets = self._selected_target_cards(include_sync=False)
        if self._fullscreen_card in targets:
            self._exit_fullscreen()

        for card in targets:
            if not card or not card.device:
                continue
            dev = card.device
            key = f"{dev.host}:{dev.port}"
            if dev.protocol == "http":
                card.hide_webview()
            else:
                self._disconnect_key(key)
                card.client = None
                card.set_disconnected()
        self._refresh_cards()

    def _on_connect_all(self) -> None:
        self._queue_page_connections()

    def _connect_next_queued(self) -> None:
        while (
            self._connect_queue
            and len(self._connect_inflight) < _HTTP_CONNECT_PARALLEL
        ):
            dev = self._connect_queue.popleft()
            key = f"{dev.host}:{dev.port}"
            if key in self._connect_inflight:
                continue
            card = self._find_card(dev)
            if not card or card._webview_url or card._webview_loading:
                self._connect_attempts.pop(key, None)
                continue
            self._connect_inflight.add(key)
            attempt = self._connect_attempts.get(key, 0)
            QTimer.singleShot(
                _HTTP_CONNECT_TIMEOUT_MS,
                lambda current_key=key, current_attempt=attempt:
                    self._on_connect_timeout(current_key, current_attempt),
            )
            self._connect_device(dev)

    def _on_web_session_finished(self, card: ScreenCard, ok: bool) -> None:
        if not card.device:
            return
        key = f"{card.device.host}:{card.device.port}"
        if key not in self._connect_inflight:
            return
        self._connect_inflight.discard(key)
        if ok:
            self._connect_attempts.pop(key, None)
        else:
            self._retry_or_fail_http_connect(card, key)
        QTimer.singleShot(20, self._connect_next_queued)

    def _retry_or_fail_http_connect(self, card: ScreenCard, key: str) -> None:
        dev = card.device
        if not dev:
            return
        attempt = self._connect_attempts.get(key, 0)
        if attempt < _HTTP_CONNECT_RETRIES:
            self._connect_attempts[key] = attempt + 1
            card._rfb_poll_token += 1
            card._webview_loading = False
            card._webview_url = ""
            card._stack.setCurrentWidget(card.lbl_screen)
            card.set_connecting()
            self._connect_queue.append(dev)
            return
        self._connect_attempts.pop(key, None)

    def _on_connect_timeout(self, key: str, attempt: int) -> None:
        if key not in self._connect_inflight:
            return
        if self._connect_attempts.get(key, 0) != attempt:
            return
        self._connect_inflight.discard(key)
        for card in self._cards:
            if (
                card.device
                and f"{card.device.host}:{card.device.port}" == key
                and card._webview_loading
            ):
                self._retry_or_fail_http_connect(card, key)
                if key not in self._connect_attempts:
                    card._rfb_poll_token += 1
                    card._webview_loading = False
                    card._webview_url = ""
                    card.set_error("Kết nối timeout")
                break
        QTimer.singleShot(0, self._connect_next_queued)
        return
        if key:
            for card in self._cards:
                if (
                    card.device
                    and f"{card.device.host}:{card.device.port}" == key
                    and card._webview_loading
                ):
                    card._rfb_poll_token += 1
                    card._webview_loading = False
                    card._webview_url = ""
                    card.set_error("Kết nối timeout - có thể thử lại riêng máy này")
                    break
        QTimer.singleShot(0, self._connect_next_queued)

    def _on_disconnect_all(self) -> None:
        self._paste_timer.stop()
        self._paste_queue.clear()
        self._paste_clients = []
        self._connect_inflight.clear()
        self._connect_attempts.clear()
        self._connect_queue.clear()
        self._exit_fullscreen()
        for key in list(self._clients.keys()):
            self._disconnect_key(key)
        # Ngắt HTTP/noVNC cards (không có trong _clients)
        for card in self._cards:
            if card.device and card.device.protocol == "http":
                card.hide_webview()
        self._refresh_cards()

    def _connect_device(self, dev: Device) -> None:
        key = f"{dev.host}:{dev.port}"
        if key in self._clients and self._clients[key].isRunning():
            return   # đã kết nối
        tag = dev.name or dev.host

        p = self._preset()
        if dev.protocol == "http":
            # noVNC / Browser: nhúng QWebEngineView, không cần client TCP
            initial_quality = min(
                p["novnc_q"], _GRID_HTTP_MAX_QUALITY
            )
            noVNC_url = (
                f"http://{dev.host}:{dev.port}/novnc/vnc.html"
                f"?autoconnect=true&host={dev.host}&port={dev.vnc_port}&encrypt=0"
                f"&resize=scale&quality={initial_quality}"
                f"&compression={p['novnc_c']}"
            )
            self._log(tag, f"[HTTP] Mở noVNC: {noVNC_url}")
            card = self._find_card(dev)
            if card:
                if card._webview_loading or card._webview_url == noVNC_url:
                    return
                quality = (
                    min(p["novnc_q"], _FULLSCREEN_HTTP_MAX_QUALITY)
                    if card is self._fullscreen_card
                    else min(p["novnc_q"], _GRID_HTTP_MAX_QUALITY)
                )
                card.apply_http_quality(quality, p["novnc_c"])
                card.set_connecting()
                card.show_webview(noVNC_url)
            return   # không cần client thread
        else:
            client = VNCClient(host=dev.host, port=dev.port, password=dev.password,
                               fps_cap=p["fps_vnc"])
            proto_label = "VNC"

        client.connected_signal.connect(lambda w, h, n, d=dev, c=client: self._on_client_connected(d, c))
        client.disconnected_signal.connect(lambda d=dev: self._on_client_disconnected(d))
        client.error_signal.connect(lambda msg, d=dev: self._on_client_error(d, msg))
        client.frame_signal.connect(lambda pix, d=dev: self._on_frame(d, pix))
        client.log_signal.connect(lambda msg, t=tag: self._log(t, msg))
        self._clients[key] = client
        self._set_card_state(dev, "connecting")
        self._log(tag, f"[{proto_label}] Đang kết nối {dev.host}:{dev.port}…")
        client.start()

    def _disconnect_key(self, key: str) -> None:
        cli = self._clients.pop(key, None)
        if cli:
            cli.stop()
            cli.wait(2000)

    def _on_client_connected(self, dev: Device, client: VNCClient) -> None:
        card = self._find_card(dev)
        if card:
            card.client = client
            card.set_connected()
        self._log(dev.name or dev.host, "✅ Đã kết nối")

    def _on_client_disconnected(self, dev: Device) -> None:
        key = f"{dev.host}:{dev.port}"
        self._clients.pop(key, None)
        card = self._find_card(dev)
        if card:
            card.client = None
            card.set_disconnected()
        self._log(dev.name or dev.host, "🔌 Đã ngắt kết nối")

    def _on_client_error(self, dev: Device, msg: str) -> None:
        key = f"{dev.host}:{dev.port}"
        self._clients.pop(key, None)
        tag = dev.name or dev.host

        card = self._find_card(dev)
        if card:
            card.client = None
            card.set_error(msg)
        self._log(tag, f"❌ Lỗi: {msg}")

    def _on_frame(self, dev: Device, pix: QPixmap) -> None:
        card = self._find_card(dev)
        if card:
            if card.isVisible() and card._stream_active:
                card.update_frame(pix)
            else:
                card._last_pix = pix

    def _set_card_state(self, dev: Device, state: str) -> None:
        card = self._find_card(dev)
        if card:
            if state == "connecting":
                card.set_connecting()

    def _find_card(self, dev: Device) -> Optional[ScreenCard]:
        return self._card_by_key.get(f"{dev.host}:{dev.port}")

    # ── Sync & Controls ───────────────────────────────────────────────

    def _on_quality_changed(self, name: str) -> None:
        self._preset_name = name
        p = _QUALITY_PRESETS[name]
        for card in self._cards:
            if card.device and card.device.protocol == "http":
                quality = (
                    min(p["novnc_q"], _FULLSCREEN_HTTP_MAX_QUALITY)
                    if card is self._fullscreen_card
                    else min(p["novnc_q"], _GRID_HTTP_MAX_QUALITY)
                )
                card.apply_http_quality(quality, p["novnc_c"])
        self._log("Quality", f"Chuyển sang [{name}] — FPS VNC:{p['fps_vnc']} noVNC q:{p['novnc_q']}/c:{p['novnc_c']}")

    def _preset(self) -> dict:
        return _QUALITY_PRESETS[self._preset_name]

    def _on_sync_toggled(self, checked: bool) -> None:
        self._sync_mode = checked
        self.btn_sync.setText("🔄 Sync: BẬT" if checked else "🔄 Sync: TẮT")

    def _send_all_or_selected(self, fn) -> None:
        """Gửi lệnh đến tất cả, nhóm đã chọn, hoặc máy đang click."""
        if self._sync_mode:
            for cli in self._clients.values():
                if cli.isRunning():
                    fn(cli)
            return

        for card in self._selected_target_cards():
            if card.client and card.client.isRunning():
                fn(card.client)

    def _selected_target_cards(
        self, include_sync: bool = True
    ) -> list[ScreenCard]:
        if include_sync and self._sync_mode:
            return list(self._cards)
        selected = set(self._checked_cards)
        if not selected and self._selected_card:
            selected.add(self._selected_card)
        return [card for card in self._cards if card in selected]

    def _http_target_cards(self) -> list[ScreenCard]:
        return [
            card for card in self._selected_target_cards()
            if card.device
            and card.device.protocol == "http"
            and card._webview_url
        ]

    def _send_http_click(
        self,
        button: int,
        hold_ms: int = 90,
        cards: Optional[list[ScreenCard]] = None,
    ) -> None:
        cards = list(cards) if cards is not None else self._http_target_cards()
        for index, card in enumerate(cards):
            delay_ms = (index // 8) * 12

            def _press_and_release(target=card) -> None:
                target.send_http_mouse_button(button, True)
                QTimer.singleShot(
                    hold_ms,
                    lambda current=target: current.send_http_mouse_button(
                        button, False
                    ),
                )

            QTimer.singleShot(delay_ms, _press_and_release)

    def _send_home_control(self) -> None:
        self._send_all_or_selected(lambda client: client.send_home())
        self._send_http_click(2)

    def _send_power_control(self) -> None:
        self._send_all_or_selected(lambda client: client.send_power())
        self._send_http_click(1)

    def _send_app_switcher_control(self) -> None:
        self._send_all_or_selected(lambda client: client.send_app_switcher())
        cards = self._http_target_cards()
        self._send_http_click(2, cards=cards)
        QTimer.singleShot(
            260, lambda targets=cards: self._send_http_click(2, cards=targets)
        )

    @staticmethod
    def _clipboard_keysyms(text: str) -> tuple[list[int], int]:
        """Convert clipboard text to TrollVNC's supported keyboard keysyms."""
        keysyms: list[int] = []
        unsupported = 0
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        for char in normalized:
            if char == "\n":
                keysyms.append(0xFF0D)
            elif char == "\t":
                keysyms.append(0xFF09)
            elif 0x20 <= ord(char) <= 0x7E:
                keysyms.append(ord(char))
            else:
                ascii_text = unicodedata.normalize(
                    "NFKD", char.replace("đ", "d").replace("Đ", "D")
                ).encode("ascii", "ignore").decode("ascii")
                printable = [
                    ord(item) for item in ascii_text
                    if 0x20 <= ord(item) <= 0x7E
                ]
                if printable:
                    keysyms.extend(printable)
                else:
                    unsupported += 1
        return keysyms, unsupported

    def _paste_clipboard_to_selected(self) -> None:
        from PyQt6.QtWidgets import QApplication

        card = self._fullscreen_card
        if (
            not card
            or not card.device
            or card.device.protocol != "http"
            or not card._webview_url
        ):
            self._log("Dán", "Chỉ dán khi một máy HTTP đang mở fullscreen")
            return

        text = QApplication.clipboard().text()
        if not text:
            self._log("Dán", "Clipboard không có văn bản")
            return

        max_chars = 4000
        truncated = len(text) > max_chars
        keysyms, unsupported = self._clipboard_keysyms(text[:max_chars])
        if not keysyms:
            self._log(
                "Dán",
                "Clipboard không có ký tự bàn phím TrollVNC hỗ trợ",
            )
            return

        card.type_http_text(keysyms)
        self._paste_timer.stop()
        self._paste_queue.clear()
        self._paste_clients = []

        details = (
            f"Đang dán {len(keysyms)} ký tự vào "
            f"{card.device.name or card.device.host}"
        )
        if unsupported:
            details += f"; bỏ qua {unsupported} ký tự không hỗ trợ"
        if truncated:
            details += f"; giới hạn {max_chars} ký tự"
        self._log("Dán", details)

    def _paste_from_keyboard_shortcut(self) -> None:
        from PyQt6.QtWidgets import QApplication

        if (
            not self.isVisible()
            or not self._fullscreen_card
            or QApplication.activeModalWidget()
        ):
            return
        self._paste_clipboard_to_selected()

    def _send_next_paste_key(self) -> None:
        if not self._paste_queue:
            self._paste_timer.stop()
            self._paste_clients = []
            return

        keysym = self._paste_queue.popleft()
        active_clients = [
            client for client in self._paste_clients if client.isRunning()
        ]
        self._paste_clients = active_clients
        for client in active_clients:
            client.send_key(keysym, True)
            client.send_key(keysym, False)

        if not self._paste_queue or not self._paste_clients:
            self._paste_timer.stop()
            self._paste_queue.clear()
            self._paste_clients = []

    def _send_scroll_control(self, delta_y: int) -> None:
        if delta_y < 0:
            self._send_all_or_selected(
                lambda c: c.send_swipe(
                    c._width // 2, c._height // 3,
                    c._width // 2, c._height * 2 // 3,
                )
            )
        else:
            self._send_all_or_selected(
                lambda c: c.send_swipe(
                    c._width // 2, c._height * 2 // 3,
                    c._width // 2, c._height // 3,
                )
            )
        for index, card in enumerate(self._http_target_cards()):
            QTimer.singleShot(
                (index // 8) * 12,
                lambda target=card: target.send_http_wheel(delta_y),
            )

    def _on_keep_awake_toggled(self, enabled: bool) -> None:
        if enabled:
            targets = set(self._http_target_cards())
            if not targets:
                self.btn_keep_awake.blockSignals(True)
                self.btn_keep_awake.setChecked(False)
                self.btn_keep_awake.blockSignals(False)
                self.btn_keep_awake.setText("☀ Giữ sáng: TẮT")
                self._log("Giữ sáng", "Hãy chọn máy HTTP/noVNC đã kết nối")
                return
            self._keep_awake_cards = targets
            self.btn_keep_awake.setText(
                f"☀ Giữ sáng: BẬT ({len(targets)})"
            )
            self._send_keep_awake()
            self._keep_awake_timer.start()
            self._log(
                "Giữ sáng",
                f"Đã bật cho {len(targets)} máy; gửi keep-awake mỗi 60 giây",
            )
        else:
            self._keep_awake_timer.stop()
            self._keep_awake_cards.clear()
            self.btn_keep_awake.setText("☀ Giữ sáng: TẮT")
            self._log("Giữ sáng", "Đã tắt")

    def _send_keep_awake(self) -> None:
        active_cards = {
            card for card in self._keep_awake_cards
            if card in self._cards and card._webview_url
        }
        self._keep_awake_cards = active_cards
        if not active_cards:
            self.btn_keep_awake.setChecked(False)
            return
        for card in active_cards:
            card.send_http_keep_awake()

    def _on_card_tap(self, card: ScreenCard, x: float, y: float) -> None:
        """Khi sync ON, tap trên 1 card → broadcast đến tất cả."""
        if not self._sync_mode or not card.client:
            return
        w, h = card.client.get_size()
        for cli in self._clients.values():
            if cli is not card.client and cli.isRunning():
                cw, ch = cli.get_size()
                if cw and ch:
                    cli.send_tap(int(x * cw / w), int(y * ch / h))

    # ── Persist devices ───────────────────────────────────────────────

    def _save_devices(self) -> None:
        try:
            with open(_DEVICES_FILE, "w", encoding="utf-8") as f:
                json.dump([d.to_dict() for d in self._devices], f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"[ViewPhone] Không lưu được devices: {e}")

    def _load_devices(self) -> None:
        try:
            if os.path.exists(_DEVICES_FILE):
                with open(_DEVICES_FILE, "r", encoding="utf-8") as f:
                    self._devices = [Device.from_dict(d) for d in json.load(f)]
        except Exception as e:
            logger.warning(f"[ViewPhone] Không tải được devices: {e}")

    # ── Lifecycle ─────────────────────────────────────────────────────

    def shutdown(self) -> None:
        self._paste_timer.stop()
        self._paste_queue.clear()
        self._paste_clients = []
        self._phone_clipboard_timer.stop()
        self._last_phone_clipboard = None
        self._keep_awake_timer.stop()
        self._on_disconnect_all()

    def refresh_devices(self) -> None:
        pass

    def add_lan_http_device(
        self, host: str, port: int = 8000, name: str = ""
    ) -> bool:
        """Add a discovered noVNC host without duplicating an existing IP."""
        host = host.strip()
        if not host or any(device.host == host for device in self._devices):
            return False
        name = name.strip() or f"iPhone ({host})"

        self._devices.append(
            Device(
                name=name,
                host=host,
                port=port,
                protocol="http",
                vnc_port=5901,
            )
        )
        self._refresh_cards()
        self._save_devices()
        self._log(host, f"[LAN] Đã thêm HTTP/noVNC {host}:{port}")
        return True


# ── Helpers ────────────────────────────────────────────────────────────

def _qt_to_keysym(qt_key: int, text: str) -> int | None:
    """Chuyển Qt key → X11 KeySym cho RFB."""
    from PyQt6.QtCore import Qt
    _map = {
        Qt.Key.Key_Return:    0xFF0D,
        Qt.Key.Key_Enter:     0xFF8D,
        Qt.Key.Key_Backspace: 0xFF08,
        Qt.Key.Key_Tab:       0xFF09,
        Qt.Key.Key_Escape:    0xFF1B,
        Qt.Key.Key_Home:      0xFF50,
        Qt.Key.Key_End:       0xFF57,
        Qt.Key.Key_Left:      0xFF51,
        Qt.Key.Key_Up:        0xFF52,
        Qt.Key.Key_Right:     0xFF53,
        Qt.Key.Key_Down:      0xFF54,
        Qt.Key.Key_Delete:    0xFFFF,
    }
    if qt_key in _map:
        return _map[qt_key]
    if text:
        return ord(text[0])
    return None
