"""Image Adjustment tab — the preprocessing every other tab reads."""

from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QColorDialog

from features.adjust import (
    BLURS,
    COLOR_SPACES,
    COLOUR_RANGES,
    EQUALISATION_CHANNELS,
    EQUALISATIONS,
    THRESHOLDS,
)

from .base import Section

# What each tolerance knob means in each Colour space. Grayscale has one
# intensity; the other two knobs do nothing there and say so.
CHANNELS = {
    "BGR": ("Blue", "Green", "Red"),
    "Grayscale": ("Intensity", "(unused)", "(unused)"),
    "HSV": ("Hue", "Saturation", "Value"),
    "LAB": ("Lightness", "A (green-red)", "B (blue-yellow)"),
    "HLS": ("Hue", "Lightness", "Saturation"),
}


class AdjustTab(Section):
    def __init__(self):
        super().__init__()

        self.group("Tone")
        self.knob(
            "Brightness", -100, 100, 0, tip="additive offset", field="brightness", cast=int
        )
        self.knob("Contrast", 0.1, 3.0, 1.0, 100, "multiplicative gain", field="contrast")
        self.knob("Saturation", 0.0, 3.0, 1.0, 100, "0 = grey, 1 = untouched", field="saturation")
        self.knob("Gamma", 0.1, 3.0, 1.0, 100, "<1 darkens, >1 lifts shadows", field="gamma")

        self.group("Histogram equalisation")
        self.equalisation = self.combo(EQUALISATIONS, field="equalisation")
        self.equalisation.setToolTip("Equalisation: one histogram, or one per tile")
        self.combo(EQUALISATION_CHANNELS, field="equalisation_channels").setToolTip(
            "Channels: brightness only, or B, G and R each on its own"
        )
        self.adaptive_equalisation_knobs = (
            self.knob("Clip limit", 1.0, 10.0, 2.0, 10, "how far contrast may be boosted",
                      field="clip_limit"),
            self.knob("Tile grid", 2, 16, 8, tip="tiles per side", field="tile_grid", cast=int),
        )
        self.note(
            "Spreads the frame's intensities over the full range. <b>Global</b> uses one "
            "histogram; <b>Adaptive</b> equalises each tile, so bright areas do "
            "not blow out. <b>Luminance</b> keeps colours; <b>Per channel</b> equalises "
            "B, G and R on their own and shifts them. Switch the view to "
            "<i>Histogram</i> to see the result."
        )
        self.equalisation.currentTextChanged.connect(self.enable_adaptive_equalisation)
        self.enable_adaptive_equalisation(self.equalisation.currentText())

        self.group("Colour space")
        self.space = self.combo(COLOR_SPACES.keys(), field="color_space")
        self.note(
            "Converted <b>before</b> everything downstream, so edges, keypoints and "
            "texture all measure the space you pick here. HSV, HLS and LAB are drawn "
            "as raw channels, i.e. false colour."
        )

        self.group("Smoothing")
        self.combo(BLURS, field="blur_kind")
        self.knob(
            "Kernel", 0, 31, 0, tip="0 or 1 = off; even values round up",
            field="blur", cast=int,
        )
        self.note("Median beats Gaussian on salt-and-pepper noise and keeps edges sharper.")

        self.group("Threshold")
        self.kind = self.combo(THRESHOLDS, field="threshold_kind")
        self.knob("Level", 0, 255, 127, tip="ignored by Otsu and the adaptive modes",
                  field="threshold", cast=int)
        self.knob(
            "Adaptive neighbourhood", 3, 51, 11,
            tip="the two adaptive modes only; odd, and clamped to >= 3",
            field="adaptive_block", cast=int,
        )
        self.note(
            "The result is what the <b>contour finder</b> reads, so a contour that "
            "looks wrong is usually a threshold that is wrong. Switch the view to "
            "<i>Threshold</i> to see exactly what it is being handed."
        )

        self.group("Colour range")
        # The Target colour has no widget of its own: the swatch shows it and the
        # dialog and eyedropper set it, so it is kept here and added to values().
        self.target = (0, 0, 255)  # BGR, Settings' default
        self.swatch = self.button("", self.choose_colour)
        self.swatch.setToolTip("Target colour: click to choose it in a colour dialog")
        self.pick = self.button("Pick from image", lambda: None)
        self.tolerances = [
            self.knob("", 0, 255, value, tip="± around the Target colour, in this channel",
                      field=f"colour_tol_{i}", cast=int)
            for i, value in ((1, 15), (2, 60), (3, 60))
        ]
        self.note(
            "Applies only when the Threshold is <b>Colour range</b> (keep the pixels near "
            "the Target colour) or <b>Ignore colour range</b> (keep everything else). "
            "Tolerances are read in the Colour space above; hue wraps around, so red "
            "works. Picking a colour switches the Threshold to Colour range."
        )
        self.space.currentTextChanged.connect(self.relabel)
        self.relabel(self.space.currentText())
        self.paint_swatch()

        self.group("Selection")
        self.enabled = self.check("Limit analysis to a region", field="roi_on")
        self.draw = self.button("Draw region on the image", lambda: None)
        self.x = self.spin("X", tip="left edge, px", field="roi_x")
        self.y = self.spin("Y", tip="top edge, px", field="roi_y")
        self.w = self.spin("W", tip="0 = out to the right edge", field="roi_w")
        self.h = self.spin("H", tip="0 = out to the bottom edge", field="roi_h")
        self.button("Reset to the full frame", self.reset_region)
        self.note(
            "Everything is measured <b>inside the rectangle only</b> — the frame "
            "around it stays on screen as context and never reaches the numbers. "
            "Arrows step by 10; <b>0</b> for W or H means out to the edge.<br><br>"
            "Exported coordinates are translated back to full-frame pixels, so a "
            "CSV means the same thing with a region as without one."
        )

        self.stretch()

    def enable_adaptive_equalisation(self, kind: str) -> None:
        """Clip limit and tile grid mean nothing outside Adaptive, so say so."""
        for knob in self.adaptive_equalisation_knobs:
            knob.setEnabled(kind == "Adaptive")

    # --- Colour range -------------------------------------------------------

    def relabel(self, space: str) -> None:
        """Name the tolerance knobs after the current Colour space's channels."""
        for knob, name in zip(self.tolerances, CHANNELS.get(space, CHANNELS["BGR"])):
            knob.label.setText(f"{name} ±")

    def paint_swatch(self) -> None:
        b, g, r = self.target
        text = "black" if (0.299 * r + 0.587 * g + 0.114 * b) > 128 else "white"
        self.swatch.setText(f"Target colour  #{r:02x}{g:02x}{b:02x}")
        self.swatch.setStyleSheet(f"background: rgb({r}, {g}, {b}); color: {text};")

    def choose_colour(self) -> None:
        b, g, r = self.target
        colour = QColorDialog.getColor(QColor(r, g, b), self, "Target colour")
        if colour.isValid():
            self.set_target((colour.blue(), colour.green(), colour.red()))

    def set_target(self, bgr: tuple[int, int, int]) -> None:
        """New Target colour. Switches the Threshold to Colour range if it is
        neither colour kind, so a pick always has a visible effect. One push."""
        self.target = tuple(int(v) for v in bgr)
        self.paint_swatch()
        if self.kind.currentText() not in COLOUR_RANGES:
            self.kind.blockSignals(True)
            self.kind.setCurrentText("Colour range")
            self.kind.blockSignals(False)
        self.changed.emit()

    def values(self) -> dict:
        b, g, r = self.target
        return {**super().values(), "target_b": b, "target_g": g, "target_r": r}

    def restore(self, data: dict) -> None:
        super().restore(data)
        b, g, r = self.target
        self.target = tuple(
            int(data.get(key, old)) for key, old in
            (("target_b", b), ("target_g", g), ("target_r", r))
        )
        self.paint_swatch()
        self.relabel(self.space.currentText())

    def reset_region(self) -> None:
        """Back to the whole frame, without disturbing the other three tabs."""
        for spin in (self.x, self.y, self.w, self.h):
            spin.setValue(0)

    def set_frame_size(self, width: int, height: int) -> None:
        """Cap the boxes at the source's dimensions, so a rect cannot be typed off-frame."""
        for spin, limit in ((self.x, width), (self.y, height), (self.w, width), (self.h, height)):
            spin.setMaximum(max(0, limit))
