"""Histogram equalisation, seen through the preprocessing chain."""

from dataclasses import replace

import cv2
import numpy as np
import pytest

from core.pipeline import analyse
from core.settings import Settings
from features.adjust import EQUALISATION_CHANNELS, apply, sample_target_colour


def low_contrast_frame():
    """A colourful frame squeezed into a narrow band of intensities."""
    rng = np.random.default_rng(0)
    return rng.integers(90, 150, (48, 64, 3), dtype=np.uint8)


def test_global_luminance_equalisation_in_grayscale_matches_equalising_the_grey_frame():
    frame = low_contrast_frame()
    out = apply(frame, replace(
        Settings(), equalisation="Global", equalisation_channels="Luminance",
        color_space="Grayscale",
    ))
    expected = cv2.equalizeHist(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
    diff = np.abs(out[..., 0].astype(int) - expected.astype(int))
    # Y of YCrCb is the same luma COLOR_BGR2GRAY uses; only the round trip
    # through BGR rounds and clips, so a level or two is all that may differ.
    assert diff.mean() < 1 and diff.max() <= 10, (diff.mean(), diff.max())


def hue(bgr):
    return int(cv2.cvtColor(np.array([[bgr]], np.uint8), cv2.COLOR_BGR2HSV)[0, 0, 0])


def scene(*colours):
    """Flat colour patches on a low-contrast grey ramp.

    The ramp is most of the frame, so it decides the equalisation curve and
    the patches land mid-range. Patches alone would be mapped to 0 and 255,
    where any colour clips to black or white and no hue survives.
    """
    ramp = np.repeat(np.linspace(80, 180, 64).astype(np.uint8)[None, :], 40, axis=0)
    frame = cv2.cvtColor(ramp, cv2.COLOR_GRAY2BGR)
    for i, colour in enumerate(colours):
        frame[:8, i * 8 : (i + 1) * 8] = colour
    return frame


def test_luminance_equalisation_keeps_each_colour_s_hue():
    colours = [(60, 110, 170), (80, 150, 70), (170, 120, 90)]  # orange, green, blue
    out = apply(scene(*colours), replace(Settings(), equalisation="Global"))
    for i, colour in enumerate(colours):
        got = out[0, i * 8]
        assert not (got == colour).all(), "equalisation did nothing"
        assert abs(hue(got) - hue(colour)) <= 3, (colour, got)


def test_per_channel_equalisation_stretches_every_channel_to_the_full_range():
    out = apply(low_contrast_frame(), replace(
        Settings(), equalisation="Global", equalisation_channels="Per channel",
    ))
    for c in range(3):
        assert out[..., c].min() <= 5 and out[..., c].max() == 255, c


def test_per_channel_equalisation_shifts_colours_under_a_colour_cast():
    # Beige soil on a green field. The channels' histograms differ (the field
    # is green), so each gets its own curve and the beige changes hue.
    ramp = np.linspace(0, 1, 64)[None, :, None]
    lo, hi = np.array([40, 100, 50]), np.array([90, 170, 100])  # BGR
    frame = np.repeat((lo + ramp * (hi - lo)).astype(np.uint8), 40, axis=0)
    frame[:8, :8] = (120, 160, 180)
    per = apply(frame, replace(Settings(), equalisation="Global", equalisation_channels="Per channel"))
    assert abs(hue(per[0, 0]) - hue(frame[0, 0])) > 10, per[0, 0]


def test_adaptive_equalisation_raises_contrast_less_than_global_where_the_clip_limit_bites():
    frame = low_contrast_frame()
    base = replace(Settings(), color_space="Grayscale")
    global_ = apply(frame, replace(base, equalisation="Global"))[..., 0]
    adaptive = apply(frame, replace(base, equalisation="Adaptive", clip_limit=1.0))[..., 0]
    original = apply(frame, base)[..., 0]
    assert original.std() < adaptive.std() < global_.std()


def test_a_bigger_clip_limit_boosts_contrast_more():
    frame = low_contrast_frame()
    base = replace(Settings(), color_space="Grayscale", equalisation="Adaptive", tile_grid=4)
    weak = apply(frame, replace(base, clip_limit=1.0))[..., 0].std()
    strong = apply(frame, replace(base, clip_limit=8.0))[..., 0].std()
    assert weak < strong


def test_equalisation_off_is_an_exact_passthrough():
    frame = low_contrast_frame()
    assert (apply(frame, Settings()) == frame).all()
    # The Adaptive knobs mean nothing while the kind is None.
    assert (apply(frame, replace(Settings(), clip_limit=9.0, tile_grid=2)) == frame).all()


@pytest.mark.parametrize("kind", ["Global", "Adaptive"])
@pytest.mark.parametrize("channels", EQUALISATION_CHANNELS)
def test_every_kind_and_channel_combination_keeps_the_frame_s_shape_and_changes_it(kind, channels):
    frame = low_contrast_frame()
    out = apply(frame, replace(Settings(), equalisation=kind, equalisation_channels=channels))
    assert out.shape == frame.shape and out.dtype == np.uint8
    assert not (out == frame).all()


def test_with_a_region_only_the_region_s_pixels_shape_the_equalisation():
    rng = np.random.default_rng(1)
    frame = rng.integers(60, 120, (80, 100, 3), dtype=np.uint8)
    x, y, w, h = 20, 10, 50, 40
    s = replace(
        Settings(), equalisation="Global", roi_on=True, roi_x=x, roi_y=y, roi_w=w, roi_h=h,
    )
    scribbled = np.zeros_like(frame)
    scribbled[y : y + h, x : x + w] = frame[y : y + h, x : x + w]
    assert (analyse(frame, s).canvases["Source"] == analyse(scribbled, s).canvases["Source"]).all()
    # The negative: with no region the surround does change the curve.
    whole = replace(s, roi_on=False)
    a = analyse(frame, whole).canvases["Source"][y : y + h, x : x + w]
    b = analyse(scribbled, whole).canvases["Source"][y : y + h, x : x + w]
    assert not (a == b).all()


def test_the_eyedropper_picks_the_colour_as_equalisation_leaves_it():
    colours = [(60, 110, 170), (80, 150, 70)]
    frame = scene(*colours)
    s = replace(Settings(), equalisation="Adaptive", equalisation_channels="Per channel")
    # The eyedropper averages 5x5 around the click, all inside the first patch.
    expected = apply(frame, s)[1:6, 1:6].reshape(-1, 3).mean(axis=0).round().astype(int)
    assert sample_target_colour(frame, 3, 3, s) == tuple(int(v) for v in expected)


def test_inside_a_region_the_eyedropper_uses_the_region_s_equalisation():
    frame = scene((60, 110, 170))
    frame[30:, :] = 255  # bright surround below the region: changes a full-frame curve
    frame[:2, :] = 0  # and a dark strip above it
    # The region starts off the origin, so the click must be shifted into it.
    s = replace(Settings(), equalisation="Global", roi_on=True, roi_x=2, roi_y=2, roi_w=60, roi_h=28)
    expected = apply(frame, s)[3, 3]  # region (3, 3) is frame (5, 5), inside the flat patch
    assert sample_target_colour(frame, 5, 5, s) == tuple(int(v) for v in expected)
