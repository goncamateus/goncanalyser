"""Picking the Target colour from a point on the raw frame."""

from dataclasses import replace

import numpy as np
import pytest

from core.settings import Settings
from features.adjust import apply, sample_target_colour


def test_a_uniform_patch_gives_its_own_colour():
    frame = np.full((30, 30, 3), (40, 160, 90), dtype=np.uint8)
    assert sample_target_colour(frame, 15, 15, Settings()) == (40, 160, 90)


@pytest.mark.parametrize("space", ["BGR", "HSV", "LAB"])
def test_a_picked_colour_matches_itself_with_tone_adjustments_on(space):
    frame = np.zeros((30, 60, 3), dtype=np.uint8)
    frame[:, :30] = (40, 160, 90)  # left: the colour we click on
    frame[:, 30:] = (200, 60, 30)  # right: something else
    toned = replace(
        Settings(), brightness=30, contrast=1.2, saturation=1.4, gamma=0.8, color_space=space
    )
    b, g, r = sample_target_colour(frame, 15, 15, toned)

    out = apply(frame, replace(
        toned,
        threshold_kind="Colour range",
        target_b=b, target_g=g, target_r=r,
        colour_tol_1=3, colour_tol_2=3, colour_tol_3=3,
    ))
    assert (out[:, :30] == 255).all() and (out[:, 30:] == 0).all()


@pytest.mark.parametrize("x, y", [(0, 0), (29, 0), (0, 19), (29, 19), (15, 0), (0, 10)])
def test_points_at_the_edges_of_the_frame_still_give_a_colour(x, y):
    frame = np.full((20, 30, 3), (10, 20, 30), dtype=np.uint8)
    assert sample_target_colour(frame, x, y, Settings()) == (10, 20, 30)
