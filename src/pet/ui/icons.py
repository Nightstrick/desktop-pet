"""极简线性矢量图标集（Lucide / SF Symbols 风格，QPainter 绘制，零杂乱 Emoji）。"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def draw_icon(p: QPainter, name: str, size: float, color: QColor):
    """在 [0, size] x [0, size] 坐标系里绘制 1.5px 极简线性矢量图标。"""
    s = size / 16.0
    pen = QPen(color, 1.5 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    def pt(x: float, y: float) -> QPointF:
        return QPointF(x * s, y * s)

    def ln(x1: float, y1: float, x2: float, y2: float):
        p.drawLine(pt(x1, y1), pt(x2, y2))

    if name == "sliders":
        ln(2.5, 4, 13.5, 4)
        ln(2.5, 8, 13.5, 8)
        ln(2.5, 12, 13.5, 12)
        p.setBrush(color)
        p.drawEllipse(pt(6, 4), 1.4 * s, 1.4 * s)
        p.drawEllipse(pt(10.5, 8), 1.4 * s, 1.4 * s)
        p.drawEllipse(pt(5, 12), 1.4 * s, 1.4 * s)

    elif name == "sparkles":
        path = QPainterPath()
        path.moveTo(8 * s, 2 * s)
        path.quadTo(8 * s, 8 * s, 14 * s, 8 * s)
        path.quadTo(8 * s, 8 * s, 8 * s, 14 * s)
        path.quadTo(8 * s, 8 * s, 2 * s, 8 * s)
        path.quadTo(8 * s, 8 * s, 8 * s, 2 * s)
        p.drawPath(path)

    elif name == "cpu":
        p.drawRoundedRect(QRectF(4.2 * s, 4.2 * s, 7.6 * s, 7.6 * s), 1.5 * s, 1.5 * s)
        p.drawRect(QRectF(6.5 * s, 6.5 * s, 3 * s, 3 * s))
        for k in (6.0, 10.0):
            ln(k, 2.2, k, 4.2)
            ln(k, 11.8, k, 13.8)
            ln(2.2, k, 4.2, k)
            ln(11.8, k, 13.8, k)

    elif name == "grid":
        for x in (2.5, 9.0):
            for y in (2.5, 9.0):
                p.drawRoundedRect(QRectF(x * s, y * s, 4.5 * s, 4.5 * s), 1.1 * s, 1.1 * s)

    elif name == "bookmark":
        path = QPainterPath()
        path.moveTo(4 * s, 2.5 * s)
        path.lineTo(12 * s, 2.5 * s)
        path.lineTo(12 * s, 13.5 * s)
        path.lineTo(8 * s, 10.5 * s)
        path.lineTo(4 * s, 13.5 * s)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "shuffle":
        ln(2.5, 11.5, 5.5, 11.5)
        ln(5.5, 11.5, 10.5, 4.5)
        ln(10.5, 4.5, 13.5, 4.5)
        ln(11.5, 2.8, 13.5, 4.5)
        ln(11.5, 6.2, 13.5, 4.5)
        ln(2.5, 4.5, 5.5, 4.5)
        ln(5.5, 4.5, 7.0, 6.6)
        ln(9.0, 9.4, 10.5, 11.5)
        ln(10.5, 11.5, 13.5, 11.5)
        ln(11.5, 9.8, 13.5, 11.5)
        ln(11.5, 13.2, 13.5, 11.5)

    elif name == "home":
        path = QPainterPath()
        path.moveTo(2.5 * s, 7.5 * s)
        path.lineTo(8 * s, 2.8 * s)
        path.lineTo(13.5 * s, 7.5 * s)
        p.drawPath(path)
        ln(4, 6.8, 4, 13.2)
        ln(12, 6.8, 12, 13.2)
        ln(4, 13.2, 12, 13.2)

    elif name == "search":
        p.drawEllipse(QRectF(2.5 * s, 2.5 * s, 8.2 * s, 8.2 * s))
        ln(9.6, 9.6, 13.5, 13.5)

    elif name == "copy":
        p.drawRoundedRect(QRectF(5.5 * s, 5.5 * s, 8 * s, 8 * s), 1.4 * s, 1.4 * s)
        path = QPainterPath()
        path.moveTo(3.5 * s, 10.5 * s)
        path.lineTo(2.5 * s, 10.5 * s)
        path.lineTo(2.5 * s, 2.5 * s)
        path.lineTo(10.5 * s, 2.5 * s)
        path.lineTo(10.5 * s, 3.5 * s)
        p.drawPath(path)

    elif name == "close":
        ln(4, 4, 12, 12)
        ln(12, 4, 4, 12)

    elif name == "eye":
        path = QPainterPath()
        path.moveTo(2 * s, 8 * s)
        path.quadTo(8 * s, 2.8 * s, 14 * s, 8 * s)
        path.quadTo(8 * s, 13.2 * s, 2 * s, 8 * s)
        p.drawPath(path)
        p.drawEllipse(pt(8, 8), 1.8 * s, 1.8 * s)

    elif name == "history":
        p.drawArc(QRectF(3 * s, 3 * s, 10 * s, 10 * s), 30 * 16, 300 * 16)
        ln(8, 5, 8, 8.2)
        ln(8, 8.2, 10.4, 9.6)

    elif name == "send":
        path = QPainterPath()
        path.moveTo(13.5 * s, 2.5 * s)
        path.lineTo(7.5 * s, 13.5 * s)
        path.lineTo(5.8 * s, 9.2 * s)
        path.lineTo(2.5 * s, 7.5 * s)
        path.closeSubpath()
        p.drawPath(path)
        ln(5.8, 9.2, 13.5, 2.5)

    elif name == "plus":
        ln(8, 3.2, 8, 12.8)
        ln(3.2, 8, 12.8, 8)

    elif name == "trash":
        ln(3, 4.5, 13, 4.5)
        ln(6, 4.5, 6, 2.8)
        ln(6, 2.8, 10, 2.8)
        ln(10, 2.8, 10, 4.5)
        ln(4.2, 4.5, 4.8, 13.2)
        ln(4.8, 13.2, 11.2, 13.2)
        ln(11.2, 13.2, 11.8, 4.5)

    elif name == "folder":
        path = QPainterPath()
        path.moveTo(2.5 * s, 4 * s)
        path.lineTo(6.5 * s, 4 * s)
        path.lineTo(8 * s, 5.5 * s)
        path.lineTo(13.5 * s, 5.5 * s)
        path.lineTo(13.5 * s, 12.5 * s)
        path.lineTo(2.5 * s, 12.5 * s)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "check":
        p.drawEllipse(QRectF(2.5 * s, 2.5 * s, 11 * s, 11 * s))
        ln(5.2, 8.2, 7.2, 10.2)
        ln(7.2, 10.2, 10.8, 6.2)

    elif name == "circle":
        p.drawEllipse(QRectF(2.5 * s, 2.5 * s, 11 * s, 11 * s))

    elif name == "clock":
        p.drawEllipse(QRectF(2.5 * s, 2.5 * s, 11 * s, 11 * s))
        ln(8, 4.8, 8, 8.2)
        ln(8, 8.2, 10.5, 9.6)

    elif name == "chat":
        path = QPainterPath()
        path.moveTo(3 * s, 3.5 * s)
        path.lineTo(13 * s, 3.5 * s)
        path.lineTo(13 * s, 11 * s)
        path.lineTo(7 * s, 11 * s)
        path.lineTo(4 * s, 13.5 * s)
        path.lineTo(4 * s, 11 * s)
        path.lineTo(3 * s, 11 * s)
        path.closeSubpath()
        p.drawPath(path)
        ln(5.5, 6.5, 10.5, 6.5)
        ln(5.5, 8.8, 8.8, 8.8)

    elif name == "expand":
        ln(9.2, 2.8, 13.2, 2.8)
        ln(13.2, 2.8, 13.2, 6.8)
        ln(8.4, 7.6, 13.2, 2.8)
        ln(6.8, 13.2, 2.8, 13.2)
        ln(2.8, 13.2, 2.8, 9.2)
        ln(7.6, 8.4, 2.8, 13.2)

    elif name == "minimize":
        ln(3.2, 8, 12.8, 8)
        ln(6.2, 5, 8, 6.8)
        ln(9.8, 5, 8, 6.8)

    elif name == "pin":
        ln(5.2, 3.0, 10.8, 3.0)
        ln(6.0, 3.0, 5.2, 8.2)
        ln(10.0, 3.0, 10.8, 8.2)
        ln(3.8, 8.2, 12.2, 8.2)
        ln(8.0, 8.2, 8.0, 13.5)

    elif name == "calendar":
        p.drawRoundedRect(QRectF(2.5 * s, 3.8 * s, 11 * s, 9.8 * s), 1.4 * s, 1.4 * s)
        ln(5.5, 2.2, 5.5, 4.8)
        ln(10.5, 2.2, 10.5, 4.8)
        ln(2.5, 7.0, 13.5, 7.0)
        p.setBrush(color)
        p.drawEllipse(pt(5.5, 10.0), 0.7 * s, 0.7 * s)
        p.drawEllipse(pt(8.0, 10.0), 0.7 * s, 0.7 * s)
        p.drawEllipse(pt(10.5, 10.0), 0.7 * s, 0.7 * s)

    elif name == "edit":
        path = QPainterPath()
        path.moveTo(10.8 * s, 2.6 * s)
        path.lineTo(13.4 * s, 5.2 * s)
        path.lineTo(5.6 * s, 13.0 * s)
        path.lineTo(2.6 * s, 13.4 * s)
        path.lineTo(3.0 * s, 10.4 * s)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "bell":
        path = QPainterPath()
        path.moveTo(4.2 * s, 10.8 * s)
        path.lineTo(4.2 * s, 7.2 * s)
        path.quadTo(4.2 * s, 3.4 * s, 8.0 * s, 3.4 * s)
        path.quadTo(11.8 * s, 3.4 * s, 11.8 * s, 7.2 * s)
        path.lineTo(11.8 * s, 10.8 * s)
        p.drawPath(path)
        ln(3.0, 10.8, 13.0, 10.8)
        ln(6.8, 12.8, 9.2, 12.8)

    elif name == "star":
        path = QPainterPath()
        pts = [
            (8.0, 2.3), (9.6, 5.8), (13.4, 6.2), (10.5, 8.8), (11.3, 12.6),
            (8.0, 10.7), (4.7, 12.6), (5.5, 8.8), (2.6, 6.2), (6.4, 5.8),
        ]
        path.moveTo(pts[0][0] * s, pts[0][1] * s)
        for px, py in pts[1:]:
            path.lineTo(px * s, py * s)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "camera":
        p.drawRoundedRect(QRectF(2.2 * s, 4.6 * s, 11.6 * s, 8.6 * s), 1.8 * s, 1.8 * s)
        path = QPainterPath()
        path.moveTo(5.6 * s, 4.6 * s)
        path.lineTo(6.5 * s, 2.8 * s)
        path.lineTo(9.5 * s, 2.8 * s)
        path.lineTo(10.4 * s, 4.6 * s)
        p.drawPath(path)
        p.drawEllipse(pt(8.0, 9.0), 2.3 * s, 2.3 * s)

    elif name == "play":
        path = QPainterPath()
        path.moveTo(5.2 * s, 3.2 * s)
        path.lineTo(12.6 * s, 8.0 * s)
        path.lineTo(5.2 * s, 12.8 * s)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "pause":
        p.drawRoundedRect(QRectF(4.2 * s, 3.4 * s, 2.4 * s, 9.2 * s), 0.7 * s, 0.7 * s)
        p.drawRoundedRect(QRectF(9.4 * s, 3.4 * s, 2.4 * s, 9.2 * s), 0.7 * s, 0.7 * s)

    elif name == "reset":
        p.drawArc(QRectF(3 * s, 3 * s, 10 * s, 10 * s), 45 * 16, 270 * 16)
        ln(11.4, 3.2, 12.6, 5.4)
        ln(12.6, 5.4, 10.2, 5.8)

    elif name == "lock":
        p.drawRoundedRect(QRectF(3.5 * s, 7.2 * s, 9.0 * s, 6.2 * s), 1.4 * s, 1.4 * s)
        path = QPainterPath()
        path.moveTo(5.4 * s, 7.2 * s)
        path.lineTo(5.4 * s, 5.2 * s)
        path.quadTo(5.4 * s, 2.6 * s, 8.0 * s, 2.6 * s)
        path.quadTo(10.6 * s, 2.6 * s, 10.6 * s, 5.2 * s)
        path.lineTo(10.6 * s, 7.2 * s)
        p.drawPath(path)

    elif name == "power":
        ln(8.0, 2.5, 8.0, 7.6)
        p.drawArc(QRectF(3.2 * s, 4.0 * s, 9.6 * s, 9.6 * s), -60 * 16, 300 * 16)

    elif name == "wifi":
        p.drawArc(QRectF(2.2 * s, 4.0 * s, 11.6 * s, 9.0 * s), 35 * 16, 110 * 16)
        p.drawArc(QRectF(4.5 * s, 6.6 * s, 7.0 * s, 5.6 * s), 35 * 16, 110 * 16)
        p.setBrush(color)
        p.drawEllipse(pt(8.0, 12.2), 1.0 * s, 1.0 * s)

    elif name == "volume":
        path = QPainterPath()
        path.moveTo(2.4 * s, 6.2 * s)
        path.lineTo(5.2 * s, 6.2 * s)
        path.lineTo(8.6 * s, 3.2 * s)
        path.lineTo(8.6 * s, 12.8 * s)
        path.lineTo(5.2 * s, 9.8 * s)
        path.lineTo(2.4 * s, 9.8 * s)
        path.closeSubpath()
        p.drawPath(path)
        p.drawArc(QRectF(8.6 * s, 5.4 * s, 3.0 * s, 5.2 * s), -55 * 16, 110 * 16)
        p.drawArc(QRectF(9.6 * s, 3.6 * s, 4.4 * s, 8.8 * s), -55 * 16, 110 * 16)

    elif name == "volume_off":
        path = QPainterPath()
        path.moveTo(2.4 * s, 6.2 * s)
        path.lineTo(5.2 * s, 6.2 * s)
        path.lineTo(8.6 * s, 3.2 * s)
        path.lineTo(8.6 * s, 12.8 * s)
        path.lineTo(5.2 * s, 9.8 * s)
        path.lineTo(2.4 * s, 9.8 * s)
        path.closeSubpath()
        p.drawPath(path)
        ln(10.6, 5.8, 13.8, 10.2)
        ln(13.8, 5.8, 10.6, 10.2)


def make_icon_pixmap(name: str, color: str, size: int = 16, dpr: float = 2.0) -> QPixmap:
    phys = max(16, int(round(size * dpr)))
    pm = QPixmap(phys, phys)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    draw_icon(p, name, float(phys), QColor(color))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def make_icon(name: str, color: str, size: int = 16) -> QIcon:
    ic = QIcon()
    ic.addPixmap(make_icon_pixmap(name, color, size, dpr=2.0))
    return ic
