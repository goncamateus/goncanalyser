"""The image label, with Zoom and a rubber band for selecting a region.

Three jobs beyond painting a pixmap:

* **Map a widget click to an image pixel.** At fit the frame is scaled with
  `KeepAspectRatio` and centred, so one axis carries a letterbox offset; zoomed,
  only the visible part is drawn. Getting this wrong puts the Region somewhere
  other than where it was drawn, which is the kind of bug that looks like an
  off-by-a-bit rather than an error — hence `_demo` below and tests/test_zoom.py.
* **Zoom and pan**, view-only: the worker never hears of it.
* **Drag out a rectangle**, using `QRubberBand` rather than custom painting.

Selection is armed, not always-on: a click is otherwise indistinguishable from a
click meant for anything else, and an accidental drag would silently re-crop the
analysis.
"""

import math

from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QLabel, QRubberBand, QSizePolicy

MAX_ZOOM = 32.0  # screen px per frame px
WHEEL_STEP = 1.25  # scale factor per wheel notch, and per Ctrl+= / Ctrl+-


class Viewer(QLabel):
    """Shows frames, and can have a rectangle dragged on it."""

    selected = pyqtSignal(int, int, int, int)  # x, y, w, h in *image* pixels
    picked = pyqtSignal(int, int)  # x, y in *image* pixels, from the eyedropper
    # Double-clicking the empty placeholder is the obvious thing to try when the
    # window opens with nothing in it; only fires while there is no source, so it
    # cannot throw away a loaded frame by accident.
    open_requested = pyqtSignal()
    zoomed = pyqtSignal(float)  # screen px per frame px, after any Zoom change

    def __init__(self):
        super().__init__(
            "Double-click here to open a video or image\nCtrl+O / dataset folder Ctrl+Shift+O"
        )
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(640, 360)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.source_size = QSize(0, 0)  # frame pixels, set by the window
        self._arming = False
        self._picking = False
        self._band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        self._origin = QPoint()
        self._drawing = False  # a rubber band drag is under way
        self._pan_from: QPointF | None = None  # last cursor point of a pan drag

        # Zoom: screen px per frame px, or None for fit (so a resize keeps fitting),
        # and the frame point at the middle of the viewer.
        self._scale: float | None = None
        self._centre = QPointF()
        self._zoomable = True
        self._image: QImage | None = None  # last frame shown, redrawn on Zoom changes

    # --- zoom ---------------------------------------------------------------

    def _fit_scale(self) -> float:
        iw, ih = self.source_size.width(), self.source_size.height()
        if iw <= 0 or ih <= 0:
            return 0.0
        return min(self.width() / iw, self.height() / ih)

    def _geometry(self) -> tuple[float, QRectF]:
        """The scale, and the visible part of the frame in frame pixels.

        On an axis where the zoomed frame is smaller than the viewer it is centred
        (letterbox, as at fit); on one where it is larger, the centre is clamped so
        the view never runs off the frame.
        """
        iw, ih = self.source_size.width(), self.source_size.height()
        fit = self._fit_scale()
        if fit <= 0:
            return 0.0, QRectF()
        # max(): a level kept through a resize may have fallen below the new fit.
        s = fit if self._scale is None else max(self._scale, fit)

        def axis(size: float, extent: int, centre: float) -> tuple[float, float]:
            span = size / s
            if span >= extent:
                return 0.0, float(extent)
            return min(max(centre - span / 2, 0.0), extent - span), span

        x0, vw = axis(self.width(), iw, self._centre.x())
        y0, vh = axis(self.height(), ih, self._centre.y())
        return s, QRectF(x0, y0, vw, vh)

    @property
    def zoomable(self) -> bool:
        return self._zoomable

    @zoomable.setter
    def zoomable(self, on: bool) -> None:
        """Off for anything that is not the frame (the Histogram plot): back to fit."""
        self._zoomable = on
        if not on:
            self.fit()

    @property
    def visible(self) -> QRectF:
        """The part of the frame on screen, in frame pixels."""
        return self._geometry()[1]

    def zoom_at(self, point: QPoint | QPointF, factor: float) -> None:
        """Multiply the scale by `factor`, keeping the frame point under `point` put.

        Bounded below by fit (never smaller than the whole frame) and above by
        MAX_ZOOM screen px per frame px, or fit if a tiny frame already exceeds it.
        """
        fit = self._fit_scale()
        if fit <= 0 or not self._zoomable:
            return
        s, _ = self._geometry()
        anchor = self._to_frame(point)
        new = min(max(s * factor, fit), max(MAX_ZOOM, fit))
        # Solve for the centre that puts `anchor` back under `point` at the new
        # scale; _geometry clamps it if that would run off the frame.
        self._centre = QPointF(
            anchor.x() + (self.width() / 2 - point.x()) / new,
            anchor.y() + (self.height() / 2 - point.y()) / new,
        )
        # Snap: a wheel run in and back out lands a float hair above fit.
        self._scale = None if new <= fit * (1 + 1e-9) else new
        self._zoom_changed()

    def _zoomed_in(self) -> bool:
        return self._scale is not None and self._scale > self._fit_scale() > 0

    def zoom_centre(self, factor: float) -> None:
        self.zoom_at(QPointF(self.width() / 2, self.height() / 2), factor)

    def fit(self) -> None:
        self._scale = None
        self._zoom_changed()

    def one_to_one(self) -> None:
        s, _ = self._geometry()
        if s > 0:
            self.zoom_centre(1 / s)

    # --- painting -----------------------------------------------------------

    def show_image(self, image: QImage) -> None:
        self._image = image
        self._render()

    def _zoom_changed(self) -> None:
        self._render()
        self.zoomed.emit(self._geometry()[0])

    def _render(self) -> None:
        image = self._image
        if image is None:
            return
        s, view = self._geometry()
        # Nearest-neighbour from 1:1 up, fit included, so frame pixels show as
        # crisp blocks — inspecting them is the point.
        if not self._zoomed_in():  # fit, or the Histogram plot
            return self.setPixmap(
                QPixmap.fromImage(image).scaled(
                    self.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation
                    if s < 1
                    else Qt.TransformationMode.FastTransformation,
                )
            )
        # Zoomed: draw only the visible part.
        kx = image.width() / self.source_size.width()
        ky = image.height() / self.source_size.height()
        source = QRectF(view.left() * kx, view.top() * ky, view.width() * kx, view.height() * ky)
        w, h = view.width() * s, view.height() * s
        target = QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

        canvas = QPixmap(self.size())
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, s < 1)
        painter.drawImage(target, image, source)
        painter.end()
        self.setPixmap(canvas)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._zoom_changed()  # a zoomed view keeps its centre and level; fit's level moves

    # --- selecting ----------------------------------------------------------

    def arm(self, on: bool = True) -> None:
        """Next drag draws a rectangle. Disarms itself once one is drawn."""
        self._picking = False  # one mode at a time
        self._arming = on and not self.source_size.isEmpty()
        self.setCursor(
            Qt.CursorShape.CrossCursor if self._arming else Qt.CursorShape.ArrowCursor
        )

    def arm_pick(self, on: bool = True) -> None:
        """Next click picks the point under it. Disarms itself after one click."""
        self._arming = False  # one mode at a time
        self._picking = on and not self.source_size.isEmpty()
        self.setCursor(
            Qt.CursorShape.CrossCursor if self._picking else Qt.CursorShape.ArrowCursor
        )

    @property
    def armed(self) -> bool:
        return self._arming

    def to_image(self, point: QPoint) -> QPoint:
        """Widget coordinates -> image pixel, clamped to the image.

        Clamped rather than rejected: a drag that runs off the edge of the widget
        is a perfectly clear "select out to the border", and refusing it would
        make the corners of the image hard to reach.
        """
        s, view = self._geometry()
        if s <= 0:
            return QPoint(0, 0)
        # Clamped to what is on screen, not the whole frame: with Zoom on, a drag
        # off the edge means "out to the edge I can see".
        f = self._to_frame(point)
        # The tolerance stops float dust (a right edge of 250.0000001) from
        # counting a pixel that is not on screen.
        eps = 1e-6
        x = min(max(math.floor(f.x()), math.floor(view.left() + eps)), math.ceil(view.right() - eps) - 1)
        y = min(max(math.floor(f.y()), math.floor(view.top() + eps)), math.ceil(view.bottom() - eps) - 1)
        return QPoint(x, y)

    def _to_frame(self, point: QPoint | QPointF) -> QPointF:
        """Widget coordinates -> frame coordinates, unclamped and unrounded."""
        s, view = self._geometry()
        ox = (self.width() - view.width() * s) / 2  # letterbox; 0 on a zoomed-in axis
        oy = (self.height() - view.height() * s) / 2
        return QPointF(view.left() + (point.x() - ox) / s, view.top() + (point.y() - oy) / s)

    def mousePressEvent(self, event) -> None:
        if self._picking and event.button() == Qt.MouseButton.LeftButton:
            self.arm_pick(False)
            point = self.to_image(event.pos())
            return self.picked.emit(point.x(), point.y())
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        if self._arming:
            self._drawing = True
            self._origin = event.pos()
            self._band.setGeometry(QRect(self._origin, QSize()))
            return self._band.show()
        if self._zoomed_in():  # an unarmed drag pans
            self._pan_from = event.position()
            return self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def wheelEvent(self, event) -> None:
        notches = event.angleDelta().y() / 120  # trackpads send fractions of one
        if not notches or self._fit_scale() <= 0:
            return super().wheelEvent(event)
        self.zoom_at(event.position(), WHEEL_STEP**notches)

    def mouseDoubleClickEvent(self, event) -> None:
        if self.source_size.isEmpty() and event.button() == Qt.MouseButton.LeftButton:
            return self.open_requested.emit()
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drawing:
            self._band.setGeometry(QRect(self._origin, event.pos()).normalized())
        elif self._pan_from is not None:
            s, view = self._geometry()
            delta = (event.position() - self._pan_from) / s
            self._pan_from = event.position()
            self._centre = view.center() - delta
            self._zoom_changed()

    def mouseReleaseEvent(self, event) -> None:
        if self._pan_from is not None:
            self._pan_from = None
            return self.setCursor(Qt.CursorShape.ArrowCursor)
        if not self._drawing:
            return super().mouseReleaseEvent(event)
        self._drawing = False
        self._band.hide()
        self.arm(False)

        start, end = self.to_image(self._origin), self.to_image(event.pos())
        # Both ends are pixels inside the Region, whichever way the drag went.
        # Not QRect(start, end): it is already inclusive, and its normalized()
        # shifts the origin of an up-left drag.
        x, y = min(start.x(), end.x()), min(start.y(), end.y())
        w, h = abs(end.x() - start.x()) + 1, abs(end.y() - start.y()) + 1
        self.selected.emit(x, y, w, h)


def _demo() -> None:
    """The mapping is the whole risk here: check both letterbox orientations."""
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    viewer = Viewer()
    # The layout minimum would silently clamp the resizes below and make every
    # expected number wrong; the mapping itself is what is under test here.
    viewer.setMinimumSize(0, 0)

    # Wide widget, 4:3 image -> bars on the left and right.
    viewer.resize(800, 300)
    viewer.source_size = QSize(400, 300)  # scale 1.0, ox = 200, oy = 0
    assert viewer.to_image(QPoint(200, 0)) == QPoint(0, 0), viewer.to_image(QPoint(200, 0))
    assert viewer.to_image(QPoint(300, 150)) == QPoint(100, 150)
    # Off the edges clamps into the image rather than going negative or over.
    assert viewer.to_image(QPoint(0, 0)) == QPoint(0, 0)
    assert viewer.to_image(QPoint(799, 299)) == QPoint(399, 299)

    # Tall widget, same image -> bars on the top and bottom, and a real scale.
    viewer.resize(400, 600)
    viewer.source_size = QSize(400, 300)  # scale 1.0, ox = 0, oy = 150
    assert viewer.to_image(QPoint(0, 150)) == QPoint(0, 0), viewer.to_image(QPoint(0, 150))
    assert viewer.to_image(QPoint(40, 190)) == QPoint(40, 40)

    # Scaled down by 2, letterboxed horizontally.
    viewer.resize(600, 150)
    viewer.source_size = QSize(400, 300)  # scale 0.5, ox = 200, oy = 0
    assert viewer.to_image(QPoint(200, 0)) == QPoint(0, 0)
    assert viewer.to_image(QPoint(300, 50)) == QPoint(200, 100)

    # Every corner of the widget maps inside the image, at any aspect.
    for w, h in ((800, 300), (400, 600), (600, 150), (137, 991)):
        viewer.resize(w, h)
        for px, py in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, h // 2)):
            got = viewer.to_image(QPoint(px, py))
            assert 0 <= got.x() < 400 and 0 <= got.y() < 300, (w, h, px, py, got)

    # No frame yet: must answer rather than divide by zero.
    viewer.source_size = QSize(0, 0)
    assert viewer.to_image(QPoint(10, 10)) == QPoint(0, 0)
    viewer.arm(True)
    assert not viewer.armed, "arming with no frame loaded should not take"

    # Double-click opens a file only while empty, never over a loaded frame.
    from PyQt6.QtCore import QEvent, QPointF
    from PyQt6.QtGui import QMouseEvent

    asks = []
    viewer.open_requested.connect(lambda: asks.append(1))

    def double_click() -> None:
        viewer.mouseDoubleClickEvent(
            QMouseEvent(
                QEvent.Type.MouseButtonDblClick,
                QPointF(10, 10),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )

    double_click()
    assert asks == [1], "double-click on the empty placeholder should ask to open"
    viewer.source_size = QSize(400, 300)
    double_click()
    assert asks == [1], "double-click over a loaded frame should not open a dialog"

    print("viewer ok")
    del app


if __name__ == "__main__":
    _demo()
