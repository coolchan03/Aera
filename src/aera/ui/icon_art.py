"""QIcon from aera.icons, coloured to read on light and dark palettes."""
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from aera import icons

COLOR = "#2b6cb0"  # the primary blue, legible on both the light and dark surfaces


def icon(name, size=32):
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(icons.svg(name, COLOR).encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)
