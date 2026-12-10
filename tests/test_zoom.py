"""Zoom in the main viewer: what is on screen, and where a click lands in the frame."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QMouseEvent, QWheelEvent
from PyQt6.QtWidgets import QApplication

from ui.viewer import Viewer

APP = QApplication.instance() or QApplication([])


@pytest.fixture
def viewer():
    """An 800x400 viewer showing a 400x200 frame: fit is exactly 2 screen px per frame px."""
    v = Viewer()
    v.setMinimumSize(0, 0)
    v.resize(800, 400)
    v.source_size = QSize(400, 200)
    return v


def test_at_fit_the_whole_frame_is_visible(viewer):
    assert viewer.visible == QRectF(0, 0, 400, 200)


def test_zooming_keeps_the_frame_pixel_under_the_cursor_where_it_was(viewer):
    cursor = QPoint(600, 100)  # frame pixel (300, 50) at fit
    assert viewer.to_image(cursor) == QPoint(300, 50)
    viewer.zoom_at(cursor, 4)  # 2 -> 8 screen px per frame px
    assert viewer.to_image(cursor) == QPoint(300, 50)
    assert viewer.visible == QRectF(225, 37.5, 100, 50)


def test_zooming_out_stops_at_fit(viewer):
    viewer.zoom_at(QPoint(600, 100), 4)
    viewer.zoom_at(QPoint(100, 300), 0.001)
    assert viewer.visible == QRectF(0, 0, 400, 200)


def test_zooming_in_stops_at_32_screen_pixels_per_frame_pixel(viewer):
    viewer.zoom_at(QPoint(400, 200), 1000)
    assert viewer.visible.size() == QRectF(0, 0, 800 / 32, 400 / 32).size()


def test_zooming_out_near_an_edge_never_shows_past_the_frame(viewer):
    viewer.zoom_at(QPoint(2, 2), 4)  # top-left corner of the frame on screen
    # Anchored zoom-out at the far corner would put the view left of and above
    # the frame; it is pushed back inside instead.
    viewer.zoom_at(QPoint(798, 398), 0.5)
    assert viewer.visible == QRectF(0, 0, 200, 100)


def test_an_axis_that_still_fits_stays_letterboxed_and_centred(viewer):
    viewer.resize(800, 200)  # fit = 1, bars of 200 on each side
    viewer.zoom_at(QPoint(400, 100), 1.5)  # frame is 600 wide on screen: still fits
    assert viewer.visible.left() == 0 and viewer.visible.width() == 400
    assert viewer.to_image(QPoint(100, 100)).x() == 0  # left bar starts at 100 now
    assert viewer.to_image(QPoint(250, 100)).x() == 100


def test_fit_shows_the_whole_frame_again(viewer):
    viewer.zoom_at(QPoint(600, 100), 4)
    viewer.fit()
    assert viewer.visible == QRectF(0, 0, 400, 200)


def test_one_to_one_shows_one_frame_pixel_per_screen_pixel_around_the_same_centre(viewer):
    viewer.resize(200, 100)  # fit = 0.5
    viewer.one_to_one()
    assert viewer.visible == QRectF(100, 50, 200, 100)


def test_one_to_one_on_a_frame_already_shown_larger_stays_at_fit(viewer):
    viewer.one_to_one()  # fit = 2: 1:1 would be smaller than the frame at fit
    assert viewer.visible == QRectF(0, 0, 400, 200)


def wheel(viewer, at: QPoint, notches: int) -> None:
    viewer.wheelEvent(QWheelEvent(
        QPointF(at), QPointF(at), QPoint(), QPoint(0, 120 * notches),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    ))


def test_the_wheel_zooms_in_around_the_cursor(viewer):
    wheel(viewer, QPoint(601, 101), 3)  # middle of frame pixel (300, 50) at fit
    assert viewer.visible.width() < 400
    assert viewer.to_image(QPoint(601, 101)) == QPoint(300, 50)


def test_the_wheel_back_the_same_amount_returns_to_fit(viewer):
    wheel(viewer, QPoint(600, 100), 3)
    wheel(viewer, QPoint(600, 100), -3)
    assert viewer.visible == QRectF(0, 0, 400, 200)


def mouse(viewer, kind: str, at: QPoint) -> None:
    event_type, handler = {
        "press": (QEvent.Type.MouseButtonPress, viewer.mousePressEvent),
        "move": (QEvent.Type.MouseMove, viewer.mouseMoveEvent),
        "release": (QEvent.Type.MouseButtonRelease, viewer.mouseReleaseEvent),
    }[kind]
    held = Qt.MouseButton.NoButton if kind == "release" else Qt.MouseButton.LeftButton
    handler(QMouseEvent(
        event_type, QPointF(at), Qt.MouseButton.LeftButton, held,
        Qt.KeyboardModifier.NoModifier,
    ))


def drag(viewer, start: QPoint, end: QPoint) -> None:
    mouse(viewer, "press", start)
    mouse(viewer, "move", end)
    mouse(viewer, "release", end)


def test_dragging_a_zoomed_frame_pans_it(viewer):
    viewer.zoom_centre(4)  # visible (150, 75) 100x50, 8 screen px per frame px
    drag(viewer, QPoint(400, 200), QPoint(320, 200))  # 80 px left = 10 frame px right
    assert viewer.visible == QRectF(160, 75, 100, 50)


def test_panning_stops_at_the_frame_edge(viewer):
    viewer.zoom_centre(4)
    drag(viewer, QPoint(0, 0), QPoint(4000, 2000))  # 500x250 frame px: far past the edge
    assert viewer.visible == QRectF(0, 0, 100, 50)


def test_an_armed_draw_selects_instead_of_panning_clamped_to_what_is_visible(viewer):
    viewer.zoom_centre(4)  # visible (150, 75) 100x50
    got = []
    viewer.selected.connect(lambda *rect: got.append(rect))
    viewer.arm(True)
    drag(viewer, QPoint(401, 201), QPoint(2000, 2000))  # runs off the bottom-right
    assert got == [(200, 100, 50, 25)]  # out to the visible edge, not the frame's
    assert viewer.visible == QRectF(150, 75, 100, 50)


def test_an_armed_pick_picks_the_zoomed_pixel_under_the_click(viewer):
    viewer.zoom_centre(4)
    got = []
    viewer.picked.connect(lambda *point: got.append(point))
    viewer.arm_pick(True)
    mouse(viewer, "press", QPoint(9, 9))  # second frame pixel of the visible 8x8 blocks
    assert got == [(151, 76)]


def test_a_viewer_that_cannot_zoom_goes_back_to_fit_and_ignores_the_wheel(viewer):
    viewer.zoom_centre(4)
    viewer.zoomable = False
    assert viewer.visible == QRectF(0, 0, 400, 200)
    wheel(viewer, QPoint(400, 200), 3)
    viewer.zoom_centre(4)
    assert viewer.visible == QRectF(0, 0, 400, 200)


@pytest.mark.parametrize("start, end", [
    (QPoint(401, 201), QPoint(2000, 2000)),  # down-right, off the edge
    (QPoint(799, 399), QPoint(401, 201)),  # up-left, from the far corner
])
def test_a_drawn_region_covers_exactly_the_pixels_between_its_ends(viewer, start, end):
    viewer.zoom_centre(4)  # visible (150, 75) 100x50
    got = []
    viewer.selected.connect(lambda *rect: got.append(rect))
    viewer.arm(True)
    drag(viewer, start, end)
    assert got == [(200, 100, 50, 25)]


def test_growing_the_window_past_the_zoomed_level_goes_back_to_fit(viewer):
    viewer.zoom_centre(1.1)  # 2.2 screen px per frame px, just above fit
    viewer.resize(1600, 800)  # fit is now 4: the old level would be smaller than fit
    assert viewer.visible == QRectF(0, 0, 400, 200)


def test_resizing_a_zoomed_window_keeps_its_centre_and_level(viewer):
    viewer.zoom_centre(4)  # 8 px per frame px, visible (150, 75) 100x50
    viewer.resize(400, 200)
    assert viewer.visible == QRectF(175, 87.5, 50, 25)
