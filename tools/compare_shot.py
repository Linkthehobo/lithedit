import argparse
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
from guard import guard_path


def hud_mask(size, screenshot):
    """HUD rectangles for the four FoM:R reference shots, scaled from 1680x1050."""
    rects = [(0, 0, 100, 600), (0, 0, 280, 80),
             (1440, 0, 1680, 260), (0, 870, 472, 1050)]
    if screenshot == 0:
        rects.extend([(100, 64, 724, 724), (748, 64, 1184, 674)])
    if screenshot == 3:
        rects.extend([(104, 64, 364, 168), (104, 168, 166, 600)])
    width, height = size
    return [(x0 * width // 1680, y0 * height // 1050,
             (x1 * width + 1679) // 1680, (y1 * height + 1049) // 1050)
            for x0, y0, x1, y1 in rects]


def _valid_pixels(shape, mask):
    if isinstance(mask, np.ndarray):
        if mask.shape != shape or mask.dtype != np.bool_:
            raise ValueError("Expected a boolean mask matching the image dimensions")
        excluded = mask
    else:
        excluded = np.zeros(shape, dtype=bool)
        for x0, y0, x1, y1 in mask or ():
            height, width = shape
            excluded[max(0, y0):max(0, min(height, y1)),
                     max(0, x0):max(0, min(width, x1))] = True

    # Ignore centers whose Sobel neighborhood touches the mask.
    padded = np.pad(excluded, 1, mode="edge")
    height, width = shape
    valid = ~excluded
    for y in range(3):
        for x in range(3):
            valid &= ~padded[y:y + height, x:x + width]
    return valid


def _edges(image, valid):
    if not valid.any():
        return valid
    gray = np.asarray(image.convert("L"))
    histogram = np.bincount(gray[valid], minlength=256)
    cdf = histogram.cumsum()
    baseline = histogram[histogram.nonzero()[0][0]]
    span = cdf[-1] - baseline
    lookup = np.maximum(cdf - baseline, 0).astype(np.float32)
    if span:
        lookup *= 255 / span
    pixels = np.pad(lookup[gray], 1, mode="edge")
    left = pixels[:-2, :-2] + 2 * pixels[1:-1, :-2] + pixels[2:, :-2]
    right = pixels[:-2, 2:] + 2 * pixels[1:-1, 2:] + pixels[2:, 2:]
    top = pixels[:-2, :-2] + 2 * pixels[:-2, 1:-1] + pixels[:-2, 2:]
    bottom = pixels[2:, :-2] + 2 * pixels[2:, 1:-1] + pixels[2:, 2:]
    magnitude = np.hypot(right - left, bottom - top)
    return valid & (magnitude > 0) & (magnitude >= np.percentile(magnitude[valid], 90))


def compare(real: Image.Image, ours: Image.Image, out="out.png", *, mask=None) -> dict[str, float | None]:
    """Score edges outside True mask pixels or half-open (x0, y0, x1, y1) rectangles."""
    if out is not None:
        guard_path(out)
    if real.size != ours.size:
        raise ValueError(f"Image dimensions differ: {real.size} vs {ours.size}")
    valid = _valid_pixels((real.height, real.width), mask)
    real_edges, our_edges = _edges(real, valid), _edges(ours, valid)
    overlap = real_edges & our_edges
    union = np.count_nonzero(real_edges | our_edges)

    score = {"edge_iou": float(np.count_nonzero(overlap) / union) if union else None}
    if out is None:
        return score

    overlay = np.zeros((*real_edges.shape, 3), dtype=np.uint8)
    overlay[real_edges] = (255, 64, 160)
    overlay[our_edges] = (64, 224, 255)
    overlay[overlap] = (255, 255, 255)
    width, height = real.size
    panel = Image.new("RGB", (3 * width, height))
    for index, image in enumerate((real, ours, Image.fromarray(overlay))):
        panel.paste(image.convert("RGB"), (index * width, 0))
    panel.save(out)
    return score


def rank_scores(scores):
    return sorted(
        ((world, score) for world, score in scores.items() if score is not None),
        key=lambda item: (-item[1], item[0].casefold()),
    )


def main():
    parser = argparse.ArgumentParser(description="Compare equal-sized screenshots with Sobel edge IoU.")
    parser.add_argument("real")
    parser.add_argument("ours")
    parser.add_argument("out", nargs="?", default="out.png")
    parser.add_argument("--hud", type=int, choices=range(4), metavar="SCREENSHOT_INDEX",
                        help="exclude the HUD from FoM:R reference shot 0, 1, 2 or 3")
    args = parser.parse_args()
    for path in (args.real, args.ours, args.out):
        guard_path(path)
    with Image.open(args.real) as real, Image.open(args.ours) as ours:
        mask = hud_mask(real.size, args.hud) if args.hud is not None else None
        print(json.dumps(compare(real, ours, args.out, mask=mask)))


if __name__ == "__main__":
    main()
