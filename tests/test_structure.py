from dataclasses import replace

import cv2
import numpy as np
import pytest

from core.pipeline import Result
from core.settings import VIEWS, Settings
from features import adjust
from features.structure import CORNERS, EDGES, run


@pytest.fixture
def square():
    frame = np.zeros((200, 200, 3), np.uint8)
    cv2.rectangle(frame, (50, 50), (150, 150), (255, 255, 255), -1)
    base = Settings(threshold_kind="Binary", threshold=127)

    def analyse(s):
        out = Result()
        adjust.run(frame, s, out)
        run(adjust.apply(frame, s), s, out)
        return out

    return frame, base, analyse


def test_edges(square):
    frame, base, analyse = square
    edges = analyse(replace(base, edge_kind="Canny")).metrics["edge_px"]
    assert edges > 300, f"a 100px square has ~400px of outline, got {edges}"
    for kind in EDGES[1:]:
        got = analyse(replace(base, edge_kind=kind))
        assert got.canvases["Edges"].shape == frame.shape, kind


@pytest.mark.parametrize("value", [0, 37, 255])
def test_dog_flat_frame(value):
    out = Result()
    run(np.full((23, 31, 3), value, np.uint8), Settings(view="DoG"), out)
    assert "DoG" in VIEWS
    image = out.canvases["DoG"]
    assert image.dtype == np.uint8
    assert image.shape == (23, 31, 3)
    assert np.all(image == 128)


def test_dog_preserves_signed_contrast_and_leaves_edges_alone(square):
    frame, base, analyse = square
    s = replace(base, edge_kind="Canny")
    before = analyse(s)
    assert "DoG" not in before.canvases
    out = analyse(replace(s, view="DoG", dog_sigma1=1.0, dog_sigma2=4.0, dog_gain=3.0))
    gray = frame[:, :, 0].astype(np.float32)
    delta = cv2.GaussianBlur(gray, (0, 0), 1) - cv2.GaussianBlur(gray, (0, 0), 4)
    expected = np.clip(np.rint(128 + 3 * delta), 0, 255).astype(np.uint8)
    np.testing.assert_array_equal(out.canvases["DoG"][:, :, 0], expected)
    assert expected.min() == 0 and expected.max() == 255
    np.testing.assert_array_equal(out.canvases["Edges"], before.canvases["Edges"])
    assert out.metrics == before.metrics


def test_lines(square):
    _, base, analyse = square
    assert analyse(replace(base, hough_kind="Lines", hough_thresh=50)).metrics["lines"] >= 4


def test_corners(square):
    _, base, analyse = square
    for kind in CORNERS[1:]:
        found = analyse(replace(base, corner_kind=kind)).metrics["corners"]
        assert 4 <= found <= 200, f"{kind} found {found} corners on a square"


def test_contours(square):
    frame, base, analyse = square
    got = analyse(replace(base, contours_on=True))
    assert got.metrics["contours"] == 1, got.metrics
    row = got.rows["contours"][0]
    assert abs(row["area"] - 100 * 100) < 500, row
    assert (row["w"], row["h"]) == (101, 101), row
    assert got.canvases["Contour mask"].shape == frame.shape


def test_dark_blob(square):
    _, base, _ = square
    inverted = np.full((200, 200, 3), 255, np.uint8)
    cv2.circle(inverted, (100, 100), 30, (0, 0, 0), -1)
    out = Result()
    s = replace(base, blobs_on=True, threshold_kind="None", blob_max_area=20000)
    adjust.run(inverted, s, out)
    run(adjust.apply(inverted, s), s, out)
    assert out.metrics["blobs"] == 1, out.metrics


def test_no_circles(square):
    _, _, analyse = square
    empty = analyse(Settings(edge_kind="Canny", hough_kind="Circles", contours_on=True))
    assert empty.metrics["circles"] == 0
