"""桌面悬浮气泡 —— 克制磨砂卡片质感、可点击路径跳转、线性悬停按钮与高危确认弹窗。"""
import math

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QTextDocument
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from pet.core.logging import log_swallowed
from pet.ui.icons import make_icon
from pet.ui.path_links import (
    format_bilingual_plain,
    open_path_in_explorer,
    render_bilingual_html,
)
from pet.ui.theme import (
    get_theme,
    make_ui_font,
    normalize_ui_font_key,
    normalize_ui_font_scale,
    resolve_ui_font_family,
    ui_font_scale_factor,
)

DEFAULT_MS = 4000


def _create_bubble_path(w: int, h: int, radius: int = 11) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(2, 2, w - 4, h - 4, radius, radius)
    return path


class Bubble(QWidget):
    """极简磨砂文字气泡卡片：支持富文本路径跳转、悬停暂停倒计时与纯文本复制。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self._text = ""
        self._spoken_text = ""
        self._spoken_lang = ""
        self._zh_text = ""
        self._plain_text = ""
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self._font = make_ui_font(10.6, bold=False, ls=0.35, font_key=self._font_key, scale_key=self._scale_key)
        self._theme = get_theme("snow_blue")
        self._last_ms = DEFAULT_MS
        self._pinned_for_speech = False
        self.setFont(self._font)

        self._label = QLabel(self)
        self._label.setFont(self._font)
        self._label.setTextFormat(Qt.TextFormat.RichText)
        self._label.setWordWrap(True)
        self._label.setOpenExternalLinks(False)
        self._label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self._label.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._label.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._label.setStyleSheet("background: transparent; border: none;")
        self._label.linkActivated.connect(self._on_link_activated)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._on_hide_timeout)

        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(140)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutQuad)

        self.btn_copy = QPushButton("", self)
        self.btn_close = QPushButton("", self)
        self.btn_copy.setToolTip("复制内容")
        self.btn_close.setToolTip("关闭")
        for btn in (self.btn_copy, self.btn_close):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedSize(20, 20)
            btn.hide()
        self.btn_copy.clicked.connect(self._copy_text)
        self.btn_close.clicked.connect(self.hide)
        self._apply_theme_styles()

    def set_theme(self, theme_name: str):
        self._theme = get_theme(theme_name)
        self._apply_theme_styles()
        if self._text:
            self._render_label_html()
        self.update()

    def set_typography(self, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        self._font = make_ui_font(10.6, bold=False, ls=0.35, font_key=self._font_key, scale_key=self._scale_key)
        self.setFont(self._font)
        self._label.setFont(self._font)
        if self._text and self.isVisible():
            self._render_label_html()
        self.update()

    def _apply_theme_styles(self):
        t = self._theme
        self._label.setStyleSheet(
            f"QLabel {{ background: transparent; border: none;"
            f" selection-background-color: {t['accent']}; selection-color: #FFFFFF; }}"
        )
        self.btn_copy.setIcon(make_icon("copy", t["text_muted"], 12))
        self.btn_close.setIcon(make_icon("close", t["text_muted"], 12))
        btn_qss = (
            f"QPushButton {{ background: {t['card_alt']}; border: 1px solid {t['border']}; border-radius: 6px; }}"
            f"QPushButton:hover {{ border-color: {t['accent']}; background: {t['accent_soft']}; }}"
        )
        self.btn_copy.setStyleSheet(btn_qss)
        self.btn_close.setStyleSheet(btn_qss)

    def _on_link_activated(self, link: str):
        open_path_in_explorer(link)

    def _render_label_html(self) -> str:
        t = self._theme
        html_str = render_bilingual_html(
            self._text,
            t["accent"],
            t["text"],
            muted_color=t["text_muted"],
            spoken_text=self._spoken_text,
            spoken_lang=self._spoken_lang,
            zh_text=self._zh_text,
        )
        self._label.setText(html_str)
        return html_str

    def _copy_text(self):
        cb = QApplication.clipboard()
        if cb is not None:
            selected = self._label.selectedText().strip() if self._label.hasSelectedText() else ""
            cb.setText(selected or self._plain_text or self._text)
        self.btn_copy.setIcon(make_icon("check", self._theme["success"], 12))
        QTimer.singleShot(1100, lambda: self.btn_copy.setIcon(make_icon("copy", self._theme["text_muted"], 12)))

    def show_text(
        self,
        text: str,
        ms: int = DEFAULT_MS,
        *,
        spoken_text: str = "",
        spoken_lang: str = "",
        zh_text: str = "",
    ):
        text = str(text or "").strip()
        if not text:
            return
        self._text = text
        self._spoken_text = str(spoken_text or "").strip()
        self._spoken_lang = str(spoken_lang or "").strip()
        self._zh_text = str(zh_text or "").strip()
        self._plain_text = format_bilingual_plain(text, self._spoken_text, self._zh_text)
        html_str = self._render_label_html()

        has_links = "petpath://" in html_str
        is_bilingual = bool(self._spoken_text and self._zh_text and self._spoken_text != self._zh_text)
        pin_mode = int(ms) <= 0
        self._pinned_for_speech = pin_mode
        if not pin_mode:
            base_ms = max(1200, int(ms))
            self._last_ms = max(base_ms, 9500) if has_links else base_ms
        self.btn_copy.setIcon(make_icon("copy", self._theme["text_muted"], 12))

        doc = QTextDocument()
        doc.setDefaultFont(self._font)
        doc.setDocumentMargin(0)
        doc.setHtml(html_str)
        max_text_w = 372 if is_bilingual else 340
        doc.setTextWidth(max_text_w)
        text_w = min(max_text_w, max(64, int(math.ceil(doc.idealWidth()))))
        doc.setTextWidth(text_w)
        text_h = max(22, int(math.ceil(doc.size().height())))

        calculated_w = max(150, text_w + 88)
        calculated_h = max(46, text_h + 26)
        self.resize(calculated_w, calculated_h)

        self._label.setGeometry(16, 11, calculated_w - 76, calculated_h - 22)
        self.btn_close.move(calculated_w - 28, 7)
        self.btn_copy.move(calculated_w - 52, 7)
        self.btn_copy.raise_()
        self.btn_close.raise_()

        if pin_mode:
            self._hide_timer.stop()
        else:
            self._hide_timer.start(self._last_ms)
        if self.isVisible():
            self._fade_anim.stop()
            self.setWindowOpacity(1.0)
            self.raise_()
            self.update()
        else:
            self.setWindowOpacity(0.25)
            self.show()
            self.raise_()
            self._fade_anim.stop()
            self._fade_anim.setStartValue(0.25)
            self._fade_anim.setEndValue(1.0)
            self._fade_anim.start()
            self.update()

    def _should_stay_visible(self) -> bool:
        if self._pinned_for_speech or self.underMouse() or self._label.hasSelectedText():
            return True
        return QApplication.activePopupWidget() is not None

    def _on_hide_timeout(self):
        if self._should_stay_visible():
            self._hide_timer.start(1800)
            return
        self.hide()

    def release_speech_pin(self, grace_ms: int = 1800):
        """语音播报结束后解除驻留锁定，优雅延时关闭气泡。"""
        self._pinned_for_speech = False
        if self.isVisible() and not self._should_stay_visible():
            has_links = "petpath://" in (self._label.text() or "")
            delay = max(int(grace_ms), 6500) if has_links else max(600, int(grace_ms))
            self._hide_timer.start(delay)

    def hideEvent(self, event):
        self._pinned_for_speech = False
        if self._hide_timer.isActive():
            self._hide_timer.stop()
        super().hideEvent(event)

    def enterEvent(self, event):
        if self._hide_timer.isActive():
            self._hide_timer.stop()
        self.btn_copy.show()
        self.btn_close.show()
        self.btn_copy.raise_()
        self.btn_close.raise_()
        super().enterEvent(event)

    def leaveEvent(self, event):
        # 右键打开文本复制菜单时会短暂触发 leaveEvent，此时保持气泡与按钮不被误隐藏
        if QApplication.activePopupWidget() is not None:
            super().leaveEvent(event)
            return
        self.btn_copy.hide()
        self.btn_close.hide()
        if not self._pinned_for_speech and not self._label.hasSelectedText():
            self._hide_timer.start(2200)
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        t = self._theme
        p.setPen(QPen(QColor(*t["bubble_border_rgba"]), 1.1))
        p.setBrush(QColor(*t["bubble_rgba"]))
        p.drawPath(_create_bubble_path(self.width(), self.height()))


class ConfirmBubble(QWidget):
    """高危操作二次确认气泡 —— 克制琥珀细框与清晰确认按钮。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._title = "敏感操作确认"
        self._text = ""
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self._font = make_ui_font(10.2, bold=False, ls=0.3, font_key=self._font_key, scale_key=self._scale_key)
        self._title_font = make_ui_font(10.8, bold=True, ls=0.4, font_key=self._font_key, scale_key=self._scale_key)
        self._theme = get_theme("snow_blue")
        self.setFont(self._font)
        self._callback = None

        self.btn_ok = QPushButton("确认执行", self)
        self.btn_cancel = QPushButton("取消", self)
        for b in (self.btn_ok, self.btn_cancel):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(28)

        self.btn_ok.clicked.connect(lambda: self._handle_click(True))
        self.btn_cancel.clicked.connect(lambda: self._handle_click(False))
        self._apply_theme_styles()

    def set_theme(self, theme_name: str):
        self._theme = get_theme(theme_name)
        self._apply_theme_styles()
        self.update()

    def set_typography(self, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        self._font = make_ui_font(10.2, bold=False, ls=0.3, font_key=self._font_key, scale_key=self._scale_key)
        self._title_font = make_ui_font(10.8, bold=True, ls=0.4, font_key=self._font_key, scale_key=self._scale_key)
        self.setFont(self._font)
        self._apply_theme_styles()
        self.update()

    def _apply_theme_styles(self):
        t = self._theme
        fam = resolve_ui_font_family(self._font_key)
        pt = round(9.6 * ui_font_scale_factor(self._scale_key), 2)
        self.btn_ok.setStyleSheet(
            f"QPushButton {{ background: {t['warn_border']}; color: #FFFFFF; border: none;"
            f" border-radius: 7px; font-family: '{fam}'; font-size: {pt}pt; font-weight: 700; }}"
            f"QPushButton:hover {{ background: #B45309; }}"
        )
        self.btn_cancel.setStyleSheet(
            f"QPushButton {{ background: {t['card']}; color: {t['text']}; border: 1px solid {t['border']};"
            f" border-radius: 7px; font-family: '{fam}'; font-size: {pt}pt; }}"
            f"QPushButton:hover {{ border-color: {t['accent']}; }}"
        )

    def ask(
        self,
        text: str,
        on_answer: callable,
        title: str = "敏感操作确认",
        ok_text: str = "确认执行",
        cancel_text: str = "取消",
    ):
        self._title = (title or "敏感操作确认").replace("⚠️", "").strip()
        self._text = str(text or "").strip()
        self._callback = on_answer
        self.btn_ok.setText(ok_text or "确认执行")
        self.btn_cancel.setText(cancel_text or "取消")

        fm = QFontMetrics(self._font)
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
        text_rect = fm.boundingRect(QRect(0, 0, 310, 10000), flags, self._text)

        w = max(290, text_rect.width() + 38)
        h = max(124, text_rect.height() + 90)
        self.resize(w, h)

        ok_w = max(78, self.btn_ok.fontMetrics().horizontalAdvance(self.btn_ok.text()) + 22)
        cancel_w = max(62, self.btn_cancel.fontMetrics().horizontalAdvance(self.btn_cancel.text()) + 20)
        y = h - 40
        self.btn_cancel.setGeometry(w - cancel_w - 14, y, cancel_w, 28)
        self.btn_ok.setGeometry(w - cancel_w - 22 - ok_w, y, ok_w, 28)

        self.show()
        self.raise_()
        self.update()

    def _handle_click(self, user_confirmed: bool):
        cb, self._callback = self._callback, None
        self.hide()
        if callable(cb):
            try:
                cb(user_confirmed)
            except Exception as exc:
                log_swallowed("confirm_bubble.callback_dispatch", exc)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        t = self._theme
        p.setPen(QPen(QColor(t["warn_border"]), 1.2))
        p.setBrush(QColor(*t["confirm_rgba"]))
        p.drawPath(_create_bubble_path(self.width(), self.height()))

        p.setPen(QColor(t["warn_text"]))
        p.setFont(self._title_font)
        p.drawText(16, 12, self.width() - 32, 22, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._title)

        p.setPen(QColor(t["text"]))
        p.setFont(self._font)
        p.drawText(
            self.rect().adjusted(16, 38, -16, -48),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            self._text,
        )
