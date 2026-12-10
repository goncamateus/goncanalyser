# analyser

A workspace for looking at what OpenCV sees: a frame runs through preprocessing, then
through extractors, and the result is shown and measured.

## Language

**Colour space**:
The channel representation the working frame is in after preprocessing (BGR, Grayscale,
HSV, LAB or HLS). Everything downstream measures this, not the original BGR.
_Avoid_: colour mode, colour model

**Threshold**:
The last preprocessing stage, turning the working frame into a binary mask that the
structural extractors measure. Has several kinds; Colour range is one of them.
_Avoid_: binarisation

**Colour range**:
A kind of Threshold that keeps the pixels whose colour lies close to the Target colour,
judged per channel in the current Colour space.
_Avoid_: colour filter, colour mask, colour key

**Ignore colour range**:
A kind of Threshold that keeps every pixel except those a Colour range would keep: the
Target colour is the one you do not want.
_Avoid_: inverted colour range, colour exclusion

**Target colour**:
The single colour a Colour range keeps pixels around.
_Avoid_: picked colour, key colour, reference colour

**Histogram equalisation**:
A preprocessing stage that spreads the working frame's intensities over the full range,
so low-contrast detail becomes visible. Has two kinds, Global and Adaptive, and acts
either on the Luminance alone or on every channel.
_Avoid_: auto contrast, normalisation, stretch

**Global equalisation**:
A kind of Histogram equalisation that uses one histogram for the whole frame (or the
whole region, when one is selected).
_Avoid_: plain equalisation

**Adaptive equalisation**:
A kind of Histogram equalisation that equalises each tile of the frame on its own, with
a limit on how far contrast may be boosted, so bright areas do not blow out.
_Avoid_: local equalisation, CLAHE (in prose; fine as the label)

**Luminance**:
The brightness component of a colour, separated from its hue. Equalising the Luminance
raises contrast without changing colours; equalising every channel changes them.
_Avoid_: lightness, intensity, brightness channel

**Region**:
The rectangle of the frame that analysis is limited to. Everything outside it is left
untouched and unmeasured; results are still reported in frame coordinates.
_Avoid_: ROI (in prose), crop, selection

**Zoom**:
How much of the frame the viewer shows, and how large. Changes what you see, never what
is measured: the same frame gives the same numbers at any Zoom.
_Avoid_: magnification, Region
