"""Export what the chain measured: CSV tables, processed overlays, the settings.

Written as a generator so the caller can drive a progress bar — a report re-runs
the whole chain over the whole source, which with HOG on is a quarter-second a
frame.

**Rows are streamed, not accumulated.** A 900-frame clip with SIFT on produces
close to half a million keypoint rows, and holding those in a list before
writing would cost more memory than the video. So each table's file is opened
the first time a row of that kind appears and written per frame; the per-frame
metrics, which are a handful of numbers each, are the one exception — they are
kept so `metrics.csv` can be written with a header taken from the first row.

`settings.json` holds no measurements at all. The numbers are the CSVs' job, and
duplicating them as JSON meant a 900-frame export carried the same table twice —
half a megabyte of it — in two formats that could disagree.
"""

import csv
import json
from dataclasses import asdict
from pathlib import Path

import cv2

from core.pipeline import analyse, composite
from core.settings import Settings
from core.source import FrameSource

from .motion import MotionState

FORMATS = ("settings", "csv", "overlays", "objects")


class _Tables:
    """One CSV per row kind, opened on first sight and closed together.

    The header comes from the first row, which is safe here because the settings
    are fixed for the whole run — every contour row has the same keys as every
    other contour row.
    """

    def __init__(self, out: Path):
        self.out = out
        self.open: dict[str, tuple] = {}

    def add(self, kind: str, rows: list[dict], frame: int) -> None:
        if not rows:
            return
        if kind not in self.open:
            handle = (self.out / f"{kind}.csv").open("w", newline="")
            writer = csv.DictWriter(handle, ["frame", *rows[0]])
            writer.writeheader()
            self.open[kind] = (handle, writer)
        _, writer = self.open[kind]
        writer.writerows({"frame": frame, **row} for row in rows)

    def close(self) -> list[str]:
        for handle, _ in self.open.values():
            handle.close()
        return sorted(f"{k}.csv" for k in self.open)


def _crops(raw, rows, out: Path, index: int) -> int:
    """Every moving object in this frame, cut out of the source. Returns how many.

    Cut from the *raw* frame rather than the composite, so what lands on disk is
    the object as the camera saw it and not a picture of a box drawn round it.
    The rows are already in full-frame coordinates by the time they get here —
    `pipeline.analyse` translates them out of region space — so they index the
    frame directly.
    """
    height, width = raw.shape[:2]
    written = 0
    for n, row in enumerate(rows):
        x, y = max(0, int(row["x"])), max(0, int(row["y"]))
        x2, y2 = min(width, x + int(row["w"])), min(height, y + int(row["h"]))
        if x2 <= x or y2 <= y:
            continue  # a box entirely off-frame is nothing to write
        cv2.imwrite(str(out / f"frame_{index:06d}_{n:02d}.png"), raw[y:y2, x:x2])
        written += 1
    return written


def write(path: str, s: Settings, out_dir: str, formats: tuple[str, ...]):
    """Generator yielding (done, total); returns a summary dict when exhausted."""
    source = FrameSource(path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    overlay_dir = out / "overlays"
    if "overlays" in formats:
        overlay_dir.mkdir(exist_ok=True)
    object_dir = out / "objects"
    if "objects" in formats:
        object_dir.mkdir(exist_ok=True)

    total = source.count
    tables = _Tables(out)
    summary: list[dict] = []
    written = []
    crops = 0

    # Up front, because it does not depend on a single frame: a metrics table
    # without the parameters that produced it is not reproducible, and these are
    # the parameters. Same shape the app's own settings cache has, so the window
    # loads it back through the same path.
    if "settings" in formats:
        (out / "settings.json").write_text(
            json.dumps(
                {"source": str(path), "frames": total, "settings": asdict(s)}, indent=2
            )
            + "\n"
        )
        written.append("settings.json")

    # Nothing else ticked means nothing to measure — re-analysing the whole
    # source to write a file that is already on disk would be pure waste.
    measured = tuple(f for f in formats if f != "settings")
    # This run's own motion state. The loop below is strictly sequential, frame 0
    # upwards, which is exactly what it wants — and it is a separate object from
    # the viewer's, so exporting while the window plays disturbs neither.
    state = MotionState(source.fps)

    try:
        for index in range(total if measured else 0):
            raw = source.read(index)
            if raw is None:
                break  # a truncated file is a normal thing to hand this
            result = analyse(raw, s, state.at(index))
            summary.append({"frame": index, "name": source.name(index), **result.metrics})

            if "csv" in formats:
                for kind, rows in result.rows.items():
                    tables.add(kind, rows, index)
            if "overlays" in formats:
                cv2.imwrite(str(overlay_dir / f"frame_{index:06d}.png"), composite(result, s))
            if "objects" in formats:
                crops += _crops(raw, result.rows.get("motion", ()), object_dir, index)

            yield index + 1, total
    finally:
        written += tables.close()
        source.release()

    if "csv" in formats and summary:
        with (out / "metrics.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(handle, list(summary[0]), extrasaction="ignore")
            writer.writeheader()
            writer.writerows(summary)
        written.append("metrics.csv")

    if "overlays" in formats:
        written.append(f"overlays/ ({len(summary)} png)")
    if "objects" in formats:
        written.append(f"objects/ ({crops} png)")

    return {"frames": len(summary), "dir": str(out), "written": written}
