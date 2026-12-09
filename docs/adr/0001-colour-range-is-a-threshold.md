# Colour range is a Threshold kind, compared in the current colour space

Filtering by colour is two more Threshold kinds, Colour range and Ignore colour range,
rather than an extractor of its own or a stage that cuts the colour out of the frame.
As a Threshold its mask is what contours and blobs already measure, so "which blobs are
red?" needs no new wiring. The comparison happens in whatever Colour space is selected,
not always in HSV, because in this workspace everything downstream measures the space
the user picked, and the filter follows the same rule.

## Considered Options

- **A standalone "colour filter" extractor** with its own view. Rejected: its mask would
  not feed the structural extractors.
- **A cut-out stage that blacks out the unwanted colour and keeps the rest in colour**,
  so keypoints and texture run on the real image without the background. Not built:
  it is a separate "remove background" feature, still open.
- **Always comparing in HSV**. Rejected for consistency with the Colour space contract.
  The Target colour is stored as BGR, so switching spaces keeps the same colour, while the
  per-channel tolerances are read in the current space.
