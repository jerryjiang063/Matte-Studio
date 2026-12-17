from localenv import *
from PySide6.QtCore import Qt, Signal, QRectF, QPointF, QRect
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPen,
    QBrush,
    QImage,
    QPixmap,
    QFont,
    QLinearGradient,
    QPainterPath,
)
from PySide6.QtWidgets import QWidget, QSlider
import numpy as np
import cv2 as cv


class Timeline(QSlider):
    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.clip = None
        self.setFixedHeight(27)
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, e):
        self.mouseMoveEvent(e)

    def mouseMoveEvent(self, e):
        self.setValue(
            self.minimum()
            + round(
                (self.maximum() - self.minimum())
                * max(0, min(1, (e.position().x() - 7) / max(1, self.width() - 14)))
            )
        )

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)

        def x(n):
            return 7 + (self.width() - 14) * (n - self.minimum()) / max(
                1, self.maximum() - self.minimum()
            )

        p.setBrush(QColor("#38414f"))
        p.drawRoundedRect(QRectF(7, 11, self.width() - 14, 5), 2, 2)
        if self.clip:
            l, r = x(self.clip.start), x(self.clip.end - 1)
            p.setBrush(QColor("#53c7b4"))
            p.drawRoundedRect(QRectF(l, 11, r - l, 5), 2, 2)
            for a in (l, r):
                p.drawRect(QRectF(a - 1, 6, 2, 15))
            p.setBrush(QColor("#effeff"))
            p.drawRoundedRect(QRectF(x(self.value()) - 3, 2, 6, 23), 3, 3)
        p.end()


class Viewer(QWidget):
    mark = Signal(object)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(390, 260)
        self.image = None
        self.clip = None
        self.bg = 0
        self.offline = False
        self.edit = False
        self.origin = None
        self.cursorpos = None
        self.rectImg = QRectF()
        self.pattern = QPixmap(40, 40)
        self.pattern.fill(QColor("#99a2ad"))
        p = QPainter(self.pattern)
        for i in [0, 20]:
            p.fillRect(i, i, 20, 20, QColor("#c8cfd6"))
        p.end()

    def receive(self, img):
        self.image = img
        self.update()

    def normalized(self, pos):
        r = self.rectImg
        return (
            max(0, min(1, (pos.x() - r.x()) / r.width())),
            max(0, min(1, (pos.y() - r.y()) / r.height())),
        )

    def mousePressEvent(self, e):
        if self.edit and self.rectImg.contains(e.position()) and self.image is not None:
            self.origin = self.cursorpos = e.position()
            self.update()

    def mouseMoveEvent(self, e):
        if self.origin is not None:
            self.cursorpos = e.position()
            self.update()

    def mouseReleaseEvent(self, e):
        if self.origin is None:
            return
        start = self.origin
        self.origin = None
        if not self.edit or not self.rectImg.isValid():
            return
        x, y = self.normalized(start)
        u, v = self.normalized(e.position())
        if e.button() == Qt.RightButton:
            self.mark.emit([0, x, y])
        elif abs(x - u) > 0.012 and abs(y - v) > 0.012:
            self.mark.emit([2, min(x, u), min(y, v), max(x, u), max(y, v)])
        else:
            self.mark.emit([1, x, y])
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#080c11"))
        if self.image is None:
            p.setPen(QPen(QColor("#33404b"), 1))
            for x in range(self.width() // 2 % 36, self.width(), 36):
                for y in range(self.height() // 2 % 36, self.height(), 36):
                    p.drawPoint(x, y)
            p.translate(self.width() / 2, self.height() / 2)
            p.setBrush(QColor("#101f23"))
            p.setPen(QPen(QColor("#407e77"), 2))
            p.drawRoundedRect(QRectF(-34, -74, 68, 55), 9, 9)
            p.setPen(QPen(QColor("#68e1bf"), 3))
            p.drawLine(-10, -47, 10, -47)
            p.drawLine(0, -57, 0, -37)
            p.setFont(QFont("Microsoft YaHei UI", 12, 600))
            p.setPen(QColor("#dfebf4"))
            p.drawText(
                QRectF(-195, 0, 390, 34),
                Qt.AlignCenter,
                "拖入整集或片段，开始抠像"
                if not self.clip
                else ("片源离线" if self.offline else "正在读取画面…"),
            )
            p.setFont(QFont("Segoe UI", 10))
            p.setPen(QColor("#8495a7"))
            if not self.clip:
                p.drawText(
                    QRectF(-180, 35, 360, 25),
                    Qt.AlignCenter,
                    "MP4    /    MOV    /    MKV    /    WEBM",
                )
            elif self.offline:
                p.drawText(QRectF(-195, 35, 390, 26), Qt.AlignCenter, "工程  →  重新关联当前片源")
            p.end()
            return
        z = self.image
        h, w, ch = z.shape
        fac = min(self.width() / w, self.height() / h)
        W, H = round(w * fac), round(h * fac)
        r = QRectF((self.width() - W) // 2, (self.height() - H) // 2, W, H)
        self.rectImg = r
        if ch == 4 and self.bg == 3:
            z = cv.cvtColor(z, cv.COLOR_RGBA2RGB)
        if ch == 4 and self.bg == 4:
            z = cv.cvtColor(z[:, :, 3], cv.COLOR_GRAY2RGB)
        if z.shape[2] == 4:
            if self.bg == 0 or self.bg == 5:
                p.fillRect(r, QBrush(self.pattern))
            else:
                p.fillRect(r, QColor("#ffffff" if self.bg == 2 else "#000000"))

        def draw(a):
            q = QImage(
                a.data,
                w,
                h,
                a.strides[0],
                QImage.Format_RGBA8888 if a.shape[2] == 4 else QImage.Format_RGB888,
            )
            p.drawImage(r, q, QRectF(0, 0, w, h))

        draw(z)
        if ch == 4 and self.bg == 5:
            p.save()
            p.setClipRect(QRectF(r.x(), r.y(), W / 2, H))
            draw(cv.cvtColor(z, cv.COLOR_RGBA2RGB))
            p.restore()
            p.setPen(QPen(QColor("#72edce"), 2))
            p.drawLine(
                r.center().toPoint().x(), int(r.top()), r.center().toPoint().x(), int(r.bottom())
            )
        if self.edit and self.clip:
            p.setPen(QPen(QColor("#60f1c6"), 2, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            if self.origin is not None:
                p.drawRect(QRectF(self.origin, self.cursorpos).normalized())
            elif self.clip.box:
                x, y, u, v = self.clip.box
                p.drawRect(QRectF(r.x() + W * x, r.y() + H * y, W * (u - x), H * (v - y)))
            for lab, x, y in self.clip.points:
                x, y = r.x() + x * W, r.y() + y * H
                p.setPen(QPen(QColor("#121921"), 2))
                p.setBrush(QColor("#60f1c6" if lab else "#ff797d"))
                p.drawEllipse(QPointF(x, y), 8, 8)
                p.drawLine(int(x) - 4, int(y), int(x) + 4, int(y))
                if lab:
                    p.drawLine(int(x), int(y) - 4, int(x), int(y) + 4)
        p.end()
