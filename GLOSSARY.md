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
