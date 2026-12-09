"""Colour range and Ignore colour range, seen through the preprocessing chain."""

from dataclasses import replace

import numpy as np
import pytest

from core.settings import Settings
from features.adjust import apply

RED = (0, 0, 255)  # BGR


def frame_of(*pixels):
    """A 1xN BGR frame, one pixel per argument."""
    return np.array([pixels], dtype=np.uint8)


def mask(frame, **settings):
    """The chain's output as one 0/255 value per pixel."""
    out = apply(frame, replace(Settings(), **settings))
    assert out.shape == frame.shape
    assert set(np.unique(out)) <= {0, 255}
    assert (out[..., 0] == out[..., 1]).all() and (out[..., 1] == out[..., 2]).all()
    return out[0, :, 0].tolist()


def test_colour_range_keeps_pixels_within_the_tolerance_of_the_target_colour():
    frame = frame_of((10, 20, 240), (0, 0, 180), (200, 200, 200))
    assert mask(
        frame,
        threshold_kind="Colour range",
        target_b=0, target_g=0, target_r=255,
        colour_tol_1=30, colour_tol_2=30, colour_tol_3=30,
    ) == [255, 0, 0]


def test_ignore_colour_range_keeps_everything_the_colour_range_would_drop():
    frame = frame_of((10, 20, 240), (0, 0, 180), (200, 200, 200))
    assert mask(
        frame,
        threshold_kind="Ignore colour range",
        target_b=0, target_g=0, target_r=255,
        colour_tol_1=30, colour_tol_2=30, colour_tol_3=30,
    ) == [0, 255, 255]


@pytest.mark.parametrize("space", ["BGR", "Grayscale", "HSV", "LAB", "HLS"])
def test_the_target_colour_is_the_same_colour_in_every_colour_space(space):
    teal, orange = (150, 120, 20), (20, 120, 240)
    assert mask(
        frame_of(teal, orange),
        threshold_kind="Colour range",
        color_space=space,
        target_b=150, target_g=120, target_r=20,
        colour_tol_1=3, colour_tol_2=3, colour_tol_3=3,
    ) == [255, 0]


# Hues as OpenCV computes them (0..179): this crimson is H=173, pure red H=0,
# this orange-red H=5 and this magenta H=149.
CRIMSON, ORANGE_RED, MAGENTA = (60, 0, 255), (0, 40, 255), (255, 0, 250)


@pytest.mark.parametrize("space", ["HSV", "HLS"])
def test_hue_wraps_around_from_the_top_of_the_axis_to_the_bottom(space):
    assert mask(
        frame_of(RED, ORANGE_RED, MAGENTA, CRIMSON),
        threshold_kind="Colour range",
        color_space=space,
        target_b=60, target_g=0, target_r=255,
        colour_tol_1=10, colour_tol_2=255, colour_tol_3=255,
    ) == [255, 0, 0, 255]


@pytest.mark.parametrize("space", ["HSV", "HLS"])
def test_hue_wraps_around_from_the_bottom_of_the_axis_to_the_top(space):
    assert mask(
        frame_of(CRIMSON, MAGENTA, RED),
        threshold_kind="Colour range",
        color_space=space,
        target_b=0, target_g=0, target_r=255,
        colour_tol_1=10, colour_tol_2=255, colour_tol_3=255,
    ) == [255, 0, 255]


def test_hue_does_not_wrap_in_spaces_without_a_hue_channel():
    # In BGR the first channel is blue: 250 is far from 5 even though 5 - 10
    # would "wrap" to 251 on a circular axis.
    assert mask(
        frame_of((250, 0, 0)),
        threshold_kind="Colour range",
        target_b=5, target_g=0, target_r=0,
        colour_tol_1=10, colour_tol_2=255, colour_tol_3=255,
    ) == [0]


def test_grayscale_honours_only_the_first_tolerance():
    # Grey levels 100, 115 and 140 against a grey-100 target, ±20 on intensity.
    # The other two tolerances are 0 and must not narrow it down to an exact match.
    assert mask(
        frame_of((100, 100, 100), (115, 115, 115), (140, 140, 140)),
        threshold_kind="Colour range",
        color_space="Grayscale",
        target_b=100, target_g=100, target_r=100,
        colour_tol_1=20, colour_tol_2=0, colour_tol_3=0,
    ) == [255, 255, 0]


def test_colour_range_masks_only_the_region_of_interest():
    frame = np.zeros((40, 40, 3), dtype=np.uint8)
    frame[:, :20] = RED  # left half red, right half black
    out = apply(frame, replace(
        Settings(),
        threshold_kind="Colour range",
        roi_on=True, roi_x=10, roi_y=0, roi_w=20, roi_h=20,
    ))
    assert out.shape == (20, 20, 3)
    assert (out[:, :10] == 255).all() and (out[:, 10:] == 0).all()


@pytest.mark.parametrize("space", ["HSV", "HLS"])
@pytest.mark.parametrize("tolerance", [89, 90, 120, 255])
def test_a_wider_hue_tolerance_never_drops_a_hue_a_narrower_one_kept(space, tolerance):
    # Red target (H=0): crimson (H=173) and magenta (H=149) are both within 89,
    # so every wider tolerance must keep them too. Cyan (H=90) is the hue
    # furthest from red, so it joins exactly at 90, when every hue is kept.
    assert mask(
        frame_of(CRIMSON, MAGENTA, (255, 255, 0)),
        threshold_kind="Colour range",
        color_space=space,
        target_b=0, target_g=0, target_r=255,
        colour_tol_1=tolerance, colour_tol_2=255, colour_tol_3=255,
    ) == [255, 255, 255 if tolerance >= 90 else 0]
