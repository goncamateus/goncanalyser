"""Motion: what changed between frames — heatmap, foreground, moving objects.

The one feature that reads more than one frame, which makes it the one feature
with state behind it. Everything else in `features/` is a pure function of the
frame it is handed; this module needs the previous frame, a live OpenCV
background model, and a running heat accumulator. All three live in
`MotionState`, which the *caller* owns — the worker has one, the report exporter
has its own — so two analyses can run at once without sharing a model.

**Six algorithms, one set of knobs.** Each one measures motion differently, but
every one of them reports it as a single-channel 0..255 "heat" image, and
everything after that — threshold, morphology, contours, speed, the heatmap — is
shared. So `motion_threshold` means the same thing whichever algorithm is
selected, and switching algorithms does not mean re-learning the panel.

    MOG2 / KNN                statistical background model, per pixel
    Farneback                 dense optical flow, magnitude per pixel
    Lucas-Kanade              sparse flow at corners, splatted into an image
    Frame / three-frame diff  plain absolute difference

The region of interest is not handled here and does not need to be: `adjust`
crops before any feature runs, so the frame this module sees *is* the region, and
the heatmap is localised to it for free.
"""


from collections import deque

import cv2
import numpy as np

from core.settings import Settings

from .adjust import odd_kernel, to_bgr, to_gray

MOTION_ALGOS = (
    "None",
    "MOG2",
    "KNN",
    "Farneback",
    "Lucas-Kanade",
    "Frame difference",
    "Three-frame difference",
)

BOX_COLOR = (0, 200, 255)
ARROW_COLOR = (255, 255, 255)

# Optical flow is measured in pixels per frame; everything else here is measured
# in grey levels. This is the conversion that lets one threshold knob serve both:
# 8 px/frame of flow reads as full scale. It is a calibration constant, not a
# derived one — a slow wide-angle plume may want it higher.
FLOW_GAIN = 32.0

# MOG2 and KNN label shadows 127 and real foreground 255. Shadows are the moving
# thing's effect on the background, not the moving thing, so they are dropped.
FOREGROUND = 255


def _key(shape, s: Settings) -> tuple:
    """What the carried state is only valid for.

    Frame shape (so a resized region invalidates it) plus the parameters that are
    baked into a background model at construction time, and the Farneback
    interval, which sets how many frames are kept. The per-frame knobs —
    threshold, morphology, the other flow parameters — are deliberately absent:
    they are applied fresh every frame and must stay live while paused.
    """
    return (
        shape,
        s.motion_algo,
        int(s.mog_history),
        float(s.mog_var),
        bool(s.mog_shadows),
        int(s.knn_history),
        float(s.knn_dist),
        bool(s.knn_shadows),
        _interval(s),
    )


def _interval(s: Settings) -> int:
    """Farneback's frame interval N, clamped to the knob's 1..30 so a hand-edited
    settings file cannot make the state hold thousands of frames."""
    return min(30, max(1, int(s.fb_interval)))


def _subtractor(s: Settings):
    if s.motion_algo == "KNN":
        return cv2.createBackgroundSubtractorKNN(
            history=max(1, int(s.knn_history)),
            dist2Threshold=max(1.0, float(s.knn_dist)),
            detectShadows=bool(s.knn_shadows),
        )
    return cv2.createBackgroundSubtractorMOG2(
        history=max(1, int(s.mog_history)),
        varThreshold=max(1.0, float(s.mog_var)),
        detectShadows=bool(s.mog_shadows),
    )


class _Amplifier:
    """Band-pass the middle Laplacian levels independently of the detector."""

    def __init__(self, shape, low: float, high: float, levels: int, fps: float):
        self.key = (shape, low, high, levels, fps)
        self.levels = levels
        # Exact one-pole smoothing factors for the two cutoffs in Hz.
        self.slow_gain, self.fast_gain = -np.expm1(-2 * np.pi * np.array([low, high]) / fps)
        self.slow: list[np.ndarray] = []
        self.fast: list[np.ndarray] = []
        self.index: int | None = None
        self.signal = np.zeros(shape, np.float32)

    def update(self, gray: np.ndarray, index: int) -> np.ndarray:
        if index == self.index:
            return self.signal
        restart = self.index is None or index != self.index + 1
        # Skip the finest detail and the coarsest residual. Only reconstruct
        # the change, so the original grey image can be added back unfiltered.
        level = cv2.pyrDown(gray.astype(np.float32))
        bands = []
        for _ in range(self.levels - 1):
            smaller = cv2.pyrDown(level)
            bands.append(level - cv2.pyrUp(smaller, dstsize=level.shape[::-1]))
            level = smaller

        if restart:
            self.slow = bands
            self.fast = [band.copy() for band in bands]
            self.signal.fill(0)
        else:
            delta = np.zeros_like(level)
            for i in reversed(range(len(bands))):
                cv2.accumulateWeighted(bands[i], self.slow[i], self.slow_gain)
                cv2.accumulateWeighted(bands[i], self.fast[i], self.fast_gain)
                delta = cv2.pyrUp(delta, dstsize=bands[i].shape[::-1])
                delta += self.fast[i] - self.slow[i]
            self.signal = cv2.pyrUp(delta, dstsize=gray.shape[::-1])
        self.index = index
        return self.signal


class MotionState:
    """Everything motion carries from one frame to the next.

    Created by whoever drives the frames and handed to `pipeline.analyse`. Three
    rules keep it honest, and all three are things that happen in normal use:

    1. **The same frame twice must not advance it.** Dragging a knob while paused
       re-analyses the frame on screen, over and over. Feeding a background model
       the same image fifty times teaches it that image is the background, so a
       still frame would fade to nothing while you tuned it.
    2. **A jump resets it.** Seeking or stepping backwards means the previous
       frame is no longer the previous frame; differencing against it would light
       up the whole image.
    3. **A changed model resets it.** Switching algorithm, moving the region, or
       changing Farneback's frame interval leaves a model that is the wrong kind,
       the wrong shape, or holding the wrong number of frames.
    """

    def __init__(self, fps: float = 0.0):
        self.fps = fps
        self.amplifier: _Amplifier | None = None
        self.pending = 0  # the frame index about to be analysed
        self.reset(None)

    def amplified(self, gray: np.ndarray, s: Settings) -> np.ndarray:
        """Return a grayscale view. Changing gain can reuse the paused signal."""
        # ponytail: use 30 Hz for image sequences without a reported frame rate.
        fps = s.amplify_fps if s.amplify_fps > 0 else self.fps
        if not np.isfinite(fps) or fps <= 0:
            fps = 30.0
        margin = fps * 0.0001
        high = min(fps / 2 - margin, max(2 * margin, s.amplify_high))
        low = min(high - margin, max(margin, s.amplify_low))
        levels = min(6, max(2, int(s.amplify_levels)))
        key = (gray.shape, low, high, levels, fps)
        if self.amplifier is None or self.amplifier.key != key:
            self.amplifier = _Amplifier(*key)
        signal = self.amplifier.update(gray, self.pending)
        return np.clip(np.rint(gray + s.amplify_alpha * signal), 0, 255).astype(np.uint8)

    def at(self, index: int) -> "MotionState":
        """Name the frame index that is about to be analysed. Returns self.

        Called at the point of use — `analyse(raw, s, state.at(i))` — so the index
        travels with the state instead of becoming a fourth argument to `analyse`
        that only one of five features has any use for.
        """
        self.pending = int(index)
        return self

    def reset(self, key, depth: int = 2) -> None:
        self.key = key
        # The last `depth` grey frames, newest last: [-1] is the previous frame,
        # [-2] the one before (three-frame diff), [-N] Farneback's interval.
        self.frames: deque[np.ndarray] = deque(maxlen=depth)
        self.subtractor = None
        self.heat: np.ndarray | None = None  # the accumulator, float32
        self.heat_now: np.ndarray | None = None  # this frame alone, float32
        # Object centroids: `ref` is what speeds are measured against and only
        # rotates when the frame advances, `centres` is whatever the current
        # threshold produced. Two of them, because re-rendering a paused frame
        # recomputes the centroids and would otherwise measure the frame against
        # itself and report everything stationary.
        self.ref: list[tuple[float, float]] = []
        self.centres: list[tuple[float, float]] = []
        self.index: int | None = None

    def update(self, gray: np.ndarray, s: Settings) -> np.ndarray:
        """This frame's heat, 0..255. The three rules above live here."""
        key, depth = _key(gray.shape, s), max(2, _interval(s))
        if key != self.key or self.index is None:
            self.reset(key, depth)  # rule 3
        elif self.pending == self.index:
            return self.heat_now  # rule 1
        elif self.pending != self.index + 1:
            self.reset(key, depth)  # rule 2

        heat = _measure(self, gray, s)
        if self.heat is None:
            self.heat = np.zeros(gray.shape, np.float32)
        # An exponential average, not a true N-frame window: one call, no ring
        # buffer, and the difference is a soft tail rather than a hard cutoff.
        # ponytail: swap for a deque of frames if a hard cutoff is ever needed.
        cv2.accumulateWeighted(heat, self.heat, 1.0 / max(1, int(s.heat_window)))

        self.frames.append(gray)
        self.ref, self.centres = self.centres, []
        self.index, self.heat_now = self.pending, heat
        return heat


def _measure(state: MotionState, gray: np.ndarray, s: Settings) -> np.ndarray:
    """One frame's motion as a float32 0..255 image, by the chosen algorithm."""
    if s.motion_algo in ("MOG2", "KNN"):
        if state.subtractor is None:
            state.subtractor = _subtractor(s)
        # learningRate -1 lets OpenCV pick from `history`, which is what the
        # history knob is for; anything else overrides it.
        fg = state.subtractor.apply(gray, learningRate=float(s.motion_learning))
        return np.where(fg == FOREGROUND, 255.0, 0.0).astype(np.float32)

    frames = state.frames
    if not frames:
        return np.zeros(gray.shape, np.float32)  # first frame: nothing to compare
    prev = frames[-1]

    if s.motion_algo == "Farneback":
        n = _interval(s)
        if len(frames) < n:
            return np.zeros(gray.shape, np.float32)  # not N frames back yet
        flow = cv2.calcOpticalFlowFarneback(
            frames[-n],
            gray,
            None,
            min(0.9, max(0.1, float(s.fb_pyr_scale))),
            max(1, int(s.fb_levels)),
            max(3, int(s.fb_winsize)),
            max(1, int(s.fb_iterations)),
            5,
            1.2,
            0,
        )
        # Divided by N so heat stays in px/frame whatever the interval.
        speed = cv2.magnitude(flow[..., 0], flow[..., 1]) / n
        return np.clip(speed * FLOW_GAIN, 0, 255)

    if s.motion_algo == "Lucas-Kanade":
        return _sparse_flow(prev, gray, s)

    if s.motion_algo == "Frame difference":
        return cv2.absdiff(prev, gray).astype(np.float32)

    if len(frames) < 2:
        return np.zeros(gray.shape, np.float32)
    # Three-frame: a pixel counts only where it changed *and* is still changing,
    # which is what removes the ghost a plain difference leaves behind the object.
    # The AND is a per-pixel minimum, not `bitwise_and` — these are grey levels,
    # not flags, and ANDing the bits of 128 and 64 gives 0 for two large changes.
    return cv2.min(
        cv2.absdiff(frames[-2], prev), cv2.absdiff(prev, gray)
    ).astype(np.float32)


def _sparse_flow(prev: np.ndarray, gray: np.ndarray, s: Settings) -> np.ndarray:
    """Lucas-Kanade at tracked corners, painted into a dense image.

    LK is sparse by construction — it answers "how fast did *this point* move",
    not "which pixels moved". Splatting each vector as a disc the size of its
    search window is what lets it feed the same mask and heatmap as the other
    five. ponytail: a disc is not a segmentation; use Farneback when the shape of
    the moving thing matters.
    """
    heat = np.zeros(gray.shape, np.float32)
    points = cv2.goodFeaturesToTrack(
        prev, maxCorners=max(1, int(s.lk_max_points)), qualityLevel=0.01, minDistance=7
    )
    if points is None:
        return heat

    win = max(3, odd_kernel(s.lk_win))
    moved, found, _ = cv2.calcOpticalFlowPyrLK(
        prev, gray, points, None, winSize=(win, win), maxLevel=3
    )
    for (x0, y0), (x1, y1), ok in zip(
        points.reshape(-1, 2), moved.reshape(-1, 2), found.ravel()
    ):
        if not ok:
            continue
        value = min(255.0, float(np.hypot(x1 - x0, y1 - y0)) * FLOW_GAIN)
        cv2.circle(heat, (int(x1), int(y1)), win // 2, value, cv2.FILLED)
    return heat


def _blend(canvas: np.ndarray, heat: np.ndarray, s: Settings) -> None:
    """Paint the heatmap over `canvas`, in place. Silently skips a mismatch.

    Per-pixel alpha rather than one opacity over the whole frame: JET maps zero
    to dark blue, so a flat blend would wash the entire image blue wherever
    nothing is happening. Weighting the blend by the heat itself leaves cold
    areas as the untouched frame, which is what makes the overlay readable.

    The shape guard is for the Histogram view, whose canvas is a 512x256 plot
    rather than the frame — an overlay has no business there.
    """
    if heat is None or canvas.shape[:2] != heat.shape[:2]:
        return
    level = np.clip(heat / 255.0, 0.0, 1.0)
    level[level < max(0.0, float(s.heat_threshold))] = 0.0
    colored = cv2.applyColorMap((level * 255).astype(np.uint8), cv2.COLORMAP_JET)
    alpha = (level * float(s.heat_opacity))[..., None]
    canvas[:] = (canvas * (1 - alpha) + colored * alpha).astype(np.uint8)


def _speeds(centres, previous, limit: float) -> list[float]:
    """Pixels moved since the last frame, by nearest previous centroid.

    Greedy and identity-free: it answers "how fast is something moving here",
    not "where did object 7 go". ponytail: two blobs that cross swap speeds; add
    a real tracker (Hungarian, or cv2.TrackerCSRT) only if per-object identity
    is ever needed.
    """
    out = []
    for cx, cy in centres:
        best = min((np.hypot(cx - px, cy - py) for px, py in previous), default=None)
        out.append(round(float(best), 1) if best is not None and best <= limit else 0.0)
    return out


def run(frame: np.ndarray, s: Settings, out, state: MotionState | None = None) -> None:
    """Keep the amplified view separate from the frame used for detection."""
    if state is not None:
        if s.amplify_on:
            out.canvases["Amplified"] = to_bgr(state.amplified(to_gray(frame), s))
        else:
            state.amplifier = None
    _detect(frame, s, out, state)


def _detect(frame: np.ndarray, s: Settings, out, state: MotionState | None) -> None:
    """Motion for one frame. Does nothing without a state to carry — by design.

    `state=None` is not an error: it is what `pipeline.process` and every
    single-frame caller pass, and motion between one frame and no other frame is
    not a defined quantity.
    """
    if s.motion_algo == "None" or state is None:
        return

    gray = to_gray(frame)
    heat = state.update(gray, s)

    # Derived outside the state on purpose: threshold and kernel stay live while
    # paused, so the mask re-renders as you drag them.
    mask = ((heat > s.motion_threshold) * 255).astype(np.uint8)
    k = odd_kernel(s.motion_open)
    if k > 1:
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((k, k), np.uint8))

    out.canvases["Motion mask"] = to_bgr(mask)
    heatmap = frame.copy()
    _blend(heatmap, state.heat, s)
    out.canvases["Motion heatmap"] = heatmap
    if s.heat_on:
        out.ops.append(lambda canvas: _blend(canvas, state.heat, s))

    found, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    kept = [c for c in found if cv2.contourArea(c) >= s.motion_min_area]
    boxes = [cv2.boundingRect(c) for c in kept]
    centres = [(x + w / 2, y + h / 2) for x, y, w, h in boxes]
    speeds = _speeds(centres, state.ref, float(s.motion_max_travel))
    state.centres = centres

    moving = int(np.count_nonzero(mask))
    out.metrics["motion_px"] = moving
    out.metrics["motion_frac"] = round(moving / mask.size, 4)
    out.metrics["motion_objects"] = len(kept)
    out.metrics["motion_speed"] = max(speeds, default=0.0)
    out.rows["motion"] = [
        {
            "x": int(x),
            "y": int(y),
            "w": int(w),
            "h": int(h),
            "area": float(cv2.contourArea(c)),
            "speed": speed,
        }
        for c, (x, y, w, h), speed in zip(kept, boxes, speeds)
    ]

    if s.motion_boxes:
        out.ops.append(lambda canvas, bs=boxes, sp=speeds: _draw(canvas, bs, sp, s))


def _draw(canvas: np.ndarray, boxes, speeds, s: Settings) -> None:
    for (x, y, w, h), speed in zip(boxes, speeds):
        cv2.rectangle(canvas, (x, y), (x + w, y + h), BOX_COLOR, 1)
        if s.motion_metrics:
            cv2.putText(
                canvas,
                f"{w * h}px {speed:g}/f",
                (x, max(10, y - 4)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.35,
                ARROW_COLOR,
                1,
                cv2.LINE_AA,
            )
