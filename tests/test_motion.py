from dataclasses import replace

import cv2
import numpy as np
import pytest

from core.pipeline import Result
from core.settings import Settings
from features.motion import MOTION_ALGOS, MotionState, run

# A textured object, not a flat white square. Three-frame differencing takes
# the *minimum* of two consecutive differences, and the interior of a uniform
# object is identical in both, so a flat square is invisible to it by
# construction. A smooth ramp rather than noise: the difference across one
# step then stays well clear of the threshold instead of averaging out.
ramp = 40 + 7 * np.arange(20)[None, :] + 3 * np.arange(20)[:, None]
patch = np.repeat(ramp.astype(np.uint8)[:, :, None], 3, axis=2)


def clip(step: int, frames: int = 6) -> list:
    """`frames` frames of a 20px textured square translating `step` px each time."""
    out = []
    for i in range(frames):
        img = np.zeros((120, 160, 3), np.uint8)
        left = 20 + i * step
        img[50:70, left : left + 20] = patch
        out.append(img)
    return out


def play(images, s, state=None, start=0):
    """Run a sequence through `run` the way the worker does. Last Result out."""
    state = state or MotionState()
    result = None
    for i, img in enumerate(images):
        result = Result()
        run(img, s, result, state.at(start + i))
    return result, state


@pytest.fixture
def base():
    base = Settings(motion_algo="MOG2", motion_min_area=20, heat_on=True)
    return base


@pytest.fixture
def diff(base):
    diff = replace(base, motion_algo="Frame difference")
    return diff


@pytest.mark.parametrize("algo", MOTION_ALGOS[1:])
def test_moving_and_stationary_squares(base, algo):
    s = replace(base, motion_algo=algo)
    moving, _ = play(clip(8), s)
    assert moving.metrics["motion_objects"] >= 1, f"{algo} missed a moving square"
    assert moving.metrics["motion_px"] > 0, algo
    assert moving.canvases["Motion mask"].shape == (120, 160, 3), algo

    # The negative, and the one that catches a model being fed noise: the
    # same frame over and over is a still image, and still is not moving.
    still, _ = play([clip(0)[0]] * 6, s)
    assert still.metrics["motion_px"] == 0, f"{algo} found motion in a still clip"

    # Rows describe the boxes that were drawn, and carry the geometry the
    # CSV export joins on.
    assert set(moving.rows["motion"][0]) == {"x", "y", "w", "h", "area", "speed"}


def test_temporal_std_tracks_a_sliding_window():
    s = Settings(motion_algo="Temporal std", std_window=3, std_gain=2.0)
    state = MotionState()
    values = [240, 240, 240, 220, 240, 220, 0, 255]
    for i, value in enumerate(values):
        gray = np.array([[255, value]], np.uint8)
        heat = state.at(i).update(gray, s)
        expected = min(255, 2 * np.std(values[max(0, i - 2):i + 1]))
        np.testing.assert_allclose(heat, [[0, expected]], atol=1e-4)


def test_temporal_std_paused_gain_and_resets():
    s = Settings(motion_algo="Temporal std", heat_window=1)
    state = MotionState()
    a = np.full((4, 5), 210, np.uint8)
    b = a + 10
    assert not state.at(0).update(a, s).any()
    assert np.all(state.at(1).update(b, s) == 75)
    assert np.all(state.at(1).update(b, replace(s, std_gain=1)) == 5)
    assert np.all(state.heat == 5)
    assert len(state.frames) == 2
    assert not state.at(3).update(a, s).any()
    assert np.all(state.at(4).update(b, s) == 75)
    assert not state.at(4).update(b, replace(s, std_window=4)).any()
    assert not state.at(5).update(a[:2], s).any()


def test_disabling_temporal_std_releases_history():
    s = Settings(motion_algo="Temporal std")
    _, state = play(clip(3), s)
    play(clip(0, 1), Settings(), state, start=5)
    assert not state.frames
    assert state.std_sum is state.std_squares is state.previous_heat is None
    _, state = play(clip(0, 1), s, state, start=6)
    assert not state.heat_now.any()


def test_paused_frame_does_not_advance_model(base):
    images = clip(8)
    first, model = play(images, base)
    again = Result()
    run(images[-1], base, again, model.at(len(images) - 1))
    assert again.metrics == first.metrics, "a paused re-render moved the state"


def test_paused_frame_reacts_to_threshold(diff):
    images = clip(8)
    played, state = play(images, diff)
    last = len(images) - 1

    # …and the knobs must stay live while it is frozen, or tuning a paused frame
    # would do nothing. Only the carried state is pinned, not the thresholds.
    loose = Result()
    run(images[-1], replace(diff, motion_threshold=250), loose, state.at(last))
    assert loose.metrics["motion_px"] < played.metrics["motion_px"]


def test_seek_resets_frame_difference(diff):
    images = clip(8)
    _, state = play(images, diff)
    jumped = Result()
    run(images[0], diff, jumped, state.at(0))
    assert jumped.metrics["motion_px"] == 0, "a backwards seek differenced across the jump"


def test_resolution_change_resets_mask(diff):
    images = clip(8)
    _, state = play(images, diff)
    small = Result()
    run(images[0][:60, :80], diff, small, state.at(len(images)))
    assert small.canvases["Motion mask"].shape == (60, 80, 3)


def test_speed_tracks_displacement(diff):
    fast, _ = play(clip(8), diff)
    assert 6 <= fast.metrics["motion_speed"] <= 10, fast.metrics["motion_speed"]
    slow, _ = play(clip(2), diff)
    assert slow.metrics["motion_speed"] < fast.metrics["motion_speed"]


def test_minimum_area_discards_small_objects(diff):
    assert not play(clip(8), replace(diff, motion_min_area=100_000))[0].rows["motion"]


def test_disabled_motion_emits_nothing():
    off, _ = play(clip(8), Settings())
    assert not off.metrics and not off.canvases and not off.ops


def test_heat_overlay_handles_other_canvas_sizes(base):
    images = clip(8)
    first, _ = play(images, base)
    canvas = np.zeros((120, 160, 3), np.uint8)
    for op in first.ops:
        op(canvas)
    assert canvas.any(), "the heat overlay painted nothing"
    plot = np.zeros((256, 512, 3), np.uint8)
    for op in first.ops:
        op(plot)  # a Histogram-shaped canvas must not be a crash


@pytest.mark.parametrize("interval", [1, 2, 3])
def test_farneback_interval_reports_pixels_per_frame(interval):
    # A whole-frame translation of a smooth texture, 2 px each frame. Measured
    # across N frames the displacement is 2N px, but the heat must still read
    # 2 px/frame (64 grey levels at 32 per px) so the threshold keeps its meaning.
    rng = np.random.default_rng(0)
    texture = rng.integers(0, 256, (200, 240)).astype(np.float32)
    texture = cv2.GaussianBlur(texture, (0, 0), 3)
    texture = cv2.normalize(texture, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    s = Settings(motion_algo="Farneback", fb_interval=interval)
    state = MotionState()
    heats = [state.at(i).update(np.roll(texture, 2 * i, axis=1), s) for i in range(6)]

    # Until N frames are behind it there is nothing to compare against.
    for heat in heats[:interval]:
        assert not heat.any()
    inner = heats[-1][40:-40, 40:-40]  # away from the wrap-around seam
    assert np.median(inner) == pytest.approx(64, rel=0.15)
