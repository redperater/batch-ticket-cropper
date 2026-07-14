#!/usr/bin/env python3
"""
Batch crop scanned ticket photos.

The script is intentionally conservative:
- originals are never modified
- output files are written to a separate folder
- small deskew correction is optional and enabled by default
- debug images can be written to inspect what the detector found

Example:
    python crop_tickets.py "scans" --output "cropped" --debug
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
MIN_DESKEW_APPLY_DEGREES = 1.0


@dataclass
class CropResult:
    source: str
    output: str | None
    status: str
    angle_degrees: float
    crop_box: tuple[int, int, int, int] | None
    message: str


@dataclass
class CropDetection:
    box: tuple[int, int, int, int]
    mask: Image.Image
    method: str


@dataclass
class CropOptions:
    input: Path
    output: Path = Path("cropped_tickets")
    pattern: str = "*"
    recursive: bool = False
    mirror_structure: bool = False
    padding: float = 0.0
    threshold_offset: int = 12
    max_deskew: float = 8.0
    angle_step: float = 0.5
    min_area: float = 0.002
    debug: bool = False
    dry_run: bool = False
    overwrite: bool = False


ProgressCallback = Callable[[int, int, Path, CropResult], None]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Batch-crop scanned ticket photos with optional small-angle deskew."
    )
    parser.add_argument(
        "input",
        type=Path,
        help="Input image file or folder containing scanned ticket images.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("cropped_tickets"),
        help="Output folder. Defaults to ./cropped_tickets.",
    )
    parser.add_argument(
        "--pattern",
        default="*",
        help='File glob used when input is a folder. Example: "*.jpg". Defaults to all supported images.',
    )
    parser.add_argument(
        "--recursive",
        action="store_true",
        help="Search input folders recursively.",
    )
    parser.add_argument(
        "--mirror-structure",
        action="store_true",
        help="Mirror the input folder and subfolders inside the output folder.",
    )
    parser.add_argument(
        "--padding",
        type=float,
        default=0.0,
        help="Padding around detected content as a fraction of the crop size. Defaults to 0.0.",
    )
    parser.add_argument(
        "--threshold-offset",
        type=int,
        default=12,
        help="How aggressively to separate the ticket from a light scanner bed. Higher crops tighter.",
    )
    parser.add_argument(
        "--max-deskew",
        type=float,
        default=8.0,
        help="Maximum deskew angle in degrees. Use 0 to disable deskew. Defaults to 8.",
    )
    parser.add_argument(
        "--angle-step",
        type=float,
        default=0.5,
        help="Deskew search step in degrees. Defaults to 0.5.",
    )
    parser.add_argument(
        "--min-area",
        type=float,
        default=0.002,
        help="Minimum detected foreground area as a fraction of the image. Defaults to 0.002.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Write debug images showing the detected crop box and foreground mask.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Analyze images and write the report without saving cropped images.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing cropped files.",
    )
    return parser.parse_args()


def options_from_args(args: argparse.Namespace) -> CropOptions:
    return CropOptions(
        input=args.input,
        output=args.output,
        pattern=args.pattern,
        recursive=args.recursive,
        mirror_structure=args.mirror_structure,
        padding=args.padding,
        threshold_offset=args.threshold_offset,
        max_deskew=args.max_deskew,
        angle_step=args.angle_step,
        min_area=args.min_area,
        debug=args.debug,
        dry_run=args.dry_run,
        overwrite=args.overwrite,
    )


def validate_options(options: CropOptions) -> None:
    if options.padding < 0:
        raise ValueError("--padding must be zero or greater.")
    if options.angle_step <= 0:
        raise ValueError("--angle-step must be greater than zero.")
    if options.min_area <= 0 or options.min_area >= 1:
        raise ValueError("--min-area must be between 0 and 1.")
    if not options.input.exists():
        raise ValueError(f"Input path does not exist: {options.input}")


def iter_images(path: Path, pattern: str, recursive: bool) -> Iterable[Path]:
    if path.is_file():
        if path.suffix.lower() in IMAGE_EXTENSIONS:
            yield path
        return

    globber = path.rglob if recursive else path.glob
    for candidate in sorted(globber(pattern)):
        if candidate.is_file() and candidate.suffix.lower() in IMAGE_EXTENSIONS:
            yield candidate


def unique_output_path(output_dir: Path, source: Path, overwrite: bool) -> Path:
    destination = output_dir / f"{source.stem}_cropped{source.suffix.lower()}"
    if overwrite or not destination.exists():
        return destination

    counter = 2
    while True:
        candidate = output_dir / f"{source.stem}_cropped_{counter}{source.suffix.lower()}"
        if not candidate.exists():
            return candidate
        counter += 1


def path_is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def output_dir_for_source(source: Path, options: CropOptions) -> Path:
    if not options.mirror_structure or not options.input.is_dir():
        return options.output

    input_root = options.input.resolve()
    try:
        relative_parent = source.parent.resolve().relative_to(input_root)
    except ValueError:
        return options.output

    return options.output / options.input.name / relative_parent


def safe_convert_rgb(image: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(image)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGB")
    if image.mode == "RGBA":
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        return background
    return image


def otsu_threshold(gray: Image.Image) -> int:
    histogram = gray.histogram()
    total = sum(histogram)
    if total == 0:
        return 128

    sum_total = sum(value * count for value, count in enumerate(histogram))
    sum_background = 0.0
    weight_background = 0
    best_variance = -1.0
    best_threshold = 128

    for threshold, count in enumerate(histogram):
        weight_background += count
        if weight_background == 0:
            continue

        weight_foreground = total - weight_background
        if weight_foreground == 0:
            break

        sum_background += threshold * count
        mean_background = sum_background / weight_background
        mean_foreground = (sum_total - sum_background) / weight_foreground
        variance = (
            weight_background
            * weight_foreground
            * (mean_background - mean_foreground)
            * (mean_background - mean_foreground)
        )

        if variance > best_variance:
            best_variance = variance
            best_threshold = threshold

    return best_threshold


def border_median(gray: Image.Image) -> int:
    arr = np.asarray(gray)
    height, width = arr.shape
    band = max(4, min(width, height) // 35)
    border = np.concatenate(
        [
            arr[:band, :].ravel(),
            arr[-band:, :].ravel(),
            arr[:, :band].ravel(),
            arr[:, -band:].ravel(),
        ]
    )
    return int(np.median(border))


def build_foreground_mask(
    image: Image.Image,
    threshold_offset: int,
    min_area_fraction: float,
) -> tuple[Image.Image, float]:
    gray = ImageOps.grayscale(image)
    gray = ImageOps.autocontrast(gray, cutoff=0.5)
    gray = gray.filter(ImageFilter.MedianFilter(size=3))

    background = border_median(gray)
    otsu = otsu_threshold(gray)

    if background >= 128:
        threshold = min(background - threshold_offset, otsu + threshold_offset)
        threshold = max(20, min(245, threshold))
        mask = gray.point(lambda pixel: 255 if pixel < threshold else 0, mode="L")
    else:
        threshold = max(background + threshold_offset, otsu - threshold_offset)
        threshold = max(20, min(245, threshold))
        mask = gray.point(lambda pixel: 255 if pixel > threshold else 0, mode="L")

    width, height = mask.size
    edge_clear = max(2, min(width, height) // 150)
    draw = ImageDraw.Draw(mask)
    draw.rectangle((0, 0, width, edge_clear), fill=0)
    draw.rectangle((0, height - edge_clear, width, height), fill=0)
    draw.rectangle((0, 0, edge_clear, height), fill=0)
    draw.rectangle((width - edge_clear, 0, width, height), fill=0)

    # Grow text, stamps, and light ticket borders into one crop target.
    grow = max(5, min(width, height) // 90)
    if grow % 2 == 0:
        grow += 1
    mask = mask.filter(ImageFilter.MaxFilter(size=grow))
    mask = mask.filter(ImageFilter.MinFilter(size=max(3, grow // 2 * 2 + 1)))

    arr = np.asarray(mask)
    foreground_fraction = float(np.count_nonzero(arr) / arr.size)

    if foreground_fraction < min_area_fraction:
        return mask, foreground_fraction

    return mask, foreground_fraction


def build_surface_mask(
    image: Image.Image,
    threshold_offset: int = 8,
) -> tuple[Image.Image, float, int]:
    gray = ImageOps.grayscale(image)
    gray = gray.filter(ImageFilter.MedianFilter(size=5))

    background = border_median(gray)
    if background >= 128:
        threshold = max(0, background - threshold_offset)
        mask = gray.point(lambda pixel: 255 if pixel < threshold else 0, mode="L")
    else:
        threshold = min(255, background + threshold_offset)
        mask = gray.point(lambda pixel: 255 if pixel > threshold else 0, mode="L")

    width, height = mask.size
    edge_clear = max(8, min(width, height) // 40)
    draw = ImageDraw.Draw(mask)
    draw.rectangle((0, 0, width, edge_clear), fill=0)
    draw.rectangle((0, height - edge_clear, width, height), fill=0)
    draw.rectangle((0, 0, edge_clear, height), fill=0)
    draw.rectangle((width - edge_clear, 0, width, height), fill=0)

    arr = np.asarray(mask)
    foreground_fraction = float(np.count_nonzero(arr) / arr.size)
    return mask, foreground_fraction, edge_clear


def largest_run(indices: np.ndarray, max_gap: int) -> tuple[int, int] | None:
    if indices.size == 0:
        return None

    best_start = int(indices[0])
    best_end = int(indices[0])
    run_start = int(indices[0])
    previous = int(indices[0])

    for value in indices[1:]:
        current = int(value)
        if current - previous > max_gap + 1:
            if previous - run_start > best_end - best_start:
                best_start = run_start
                best_end = previous
            run_start = current
        previous = current

    if previous - run_start > best_end - best_start:
        best_start = run_start
        best_end = previous

    return best_start, best_end + 1


def projection_box_from_mask(
    mask: Image.Image,
    edge_margin: int,
) -> tuple[int, int, int, int] | None:
    arr = np.asarray(mask) > 0
    height, width = arr.shape
    if not np.any(arr):
        return None

    window = max(15, min(width, height) // 60)
    if window % 2 == 0:
        window += 1
    kernel = np.ones(window, dtype=np.float32) / float(window)

    col_counts = arr.sum(axis=0).astype(np.float32)
    row_counts = arr.sum(axis=1).astype(np.float32)
    col_smooth = np.convolve(col_counts, kernel, mode="same")
    row_smooth = np.convolve(row_counts, kernel, mode="same")

    col_threshold = max(20.0, height * 0.04)
    row_threshold = max(20.0, width * 0.04)
    col_run = largest_run(np.flatnonzero(col_smooth > col_threshold), max_gap=window // 2)
    row_run = largest_run(np.flatnonzero(row_smooth > row_threshold), max_gap=window // 2)
    if col_run is None or row_run is None:
        return None

    left, right = col_run
    top, bottom = row_run
    box_width = right - left
    box_height = bottom - top

    if box_width < width * 0.08 or box_height < height * 0.08:
        return None
    if box_width > width * 0.96 and box_height > height * 0.96:
        return None

    edge_restore = edge_margin + window
    if top <= edge_restore:
        top = 0
    if left <= edge_restore:
        left = 0
    if width - right <= edge_restore:
        right = width
    if height - bottom <= edge_restore:
        bottom = height

    return left, top, right, bottom


def detect_opencv_contour(
    image: Image.Image,
    options: CropOptions,
) -> CropDetection | None:
    """Return a crop for a clear four-sided ticket, otherwise defer to mask detection."""
    rgb = np.asarray(image.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 30, 90)
    kernel = np.ones((5, 5), dtype=np.uint8)
    closed_edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel, iterations=2)

    contours, _ = cv2.findContours(closed_edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    width, height = image.size
    image_area = width * height
    min_contour_area = image_area * max(options.min_area, 0.03)
    best_contour: np.ndarray | None = None
    best_area = 0.0

    for contour in contours:
        area = float(cv2.contourArea(contour))
        if area < min_contour_area:
            continue

        perimeter = cv2.arcLength(contour, True)
        if perimeter <= 0:
            continue
        corners = cv2.approxPolyDP(contour, 0.02 * perimeter, True)
        if len(corners) != 4 or not cv2.isContourConvex(corners):
            continue

        left, top, box_width, box_height = cv2.boundingRect(corners)
        if box_width < width * 0.12 or box_height < height * 0.12:
            continue
        if box_width > width * 0.96 and box_height > height * 0.96:
            continue

        if area > best_area:
            best_contour = corners
            best_area = area

    if best_contour is None:
        return None

    left, top, box_width, box_height = cv2.boundingRect(best_contour)
    contour_mask = np.zeros_like(gray)
    cv2.drawContours(contour_mask, [best_contour], -1, 255, thickness=cv2.FILLED)
    return CropDetection(
        box=padded_box(
            (left, top, left + box_width, top + box_height),
            image.size,
            options.padding,
        ),
        mask=Image.fromarray(contour_mask, mode="L"),
        method="opencv-contour",
    )


def detect_crop_region(
    image: Image.Image,
    options: CropOptions,
) -> CropDetection | None:
    contour_detection = detect_opencv_contour(image, options)
    if contour_detection is not None:
        return contour_detection

    surface_mask, surface_fraction, edge_margin = build_surface_mask(image)
    surface_box = projection_box_from_mask(surface_mask, edge_margin)
    if surface_box is not None and surface_fraction >= options.min_area:
        return CropDetection(
            box=padded_box(surface_box, image.size, options.padding),
            mask=surface_mask,
            method="surface",
        )

    foreground_mask, foreground_fraction = build_foreground_mask(
        image,
        threshold_offset=options.threshold_offset,
        min_area_fraction=options.min_area,
    )
    if foreground_fraction < options.min_area:
        return None

    foreground_box = bbox_from_mask(foreground_mask)
    if foreground_box is None:
        return None

    return CropDetection(
        box=padded_box(foreground_box, image.size, options.padding),
        mask=foreground_mask,
        method="foreground",
    )


def bbox_from_mask(mask: Image.Image) -> tuple[int, int, int, int] | None:
    return mask.getbbox()


def padded_box(
    box: tuple[int, int, int, int],
    image_size: tuple[int, int],
    padding_fraction: float,
) -> tuple[int, int, int, int]:
    left, top, right, bottom = box
    width, height = image_size
    box_width = right - left
    box_height = bottom - top
    pad = int(round(max(box_width, box_height) * padding_fraction))

    return (
        max(0, left - pad),
        max(0, top - pad),
        min(width, right + pad),
        min(height, bottom + pad),
    )


def resize_for_angle_search(mask: Image.Image, max_side: int = 900) -> Image.Image:
    width, height = mask.size
    scale = min(1.0, max_side / max(width, height))
    if scale >= 1.0:
        return mask
    return mask.resize((max(1, int(width * scale)), max(1, int(height * scale))), Image.Resampling.BILINEAR)


def alignment_cost(mask: Image.Image, angle: float) -> float:
    rotated = mask.rotate(angle, resample=Image.Resampling.BILINEAR, expand=True, fillcolor=0)
    box = rotated.getbbox()
    if box is None:
        return float("inf")

    arr = np.asarray(rotated, dtype=np.uint8)
    foreground = int(np.count_nonzero(arr))
    if foreground == 0:
        return float("inf")

    left, top, right, bottom = box
    box_area = (right - left) * (bottom - top)
    angle_penalty = abs(angle) * 0.004
    return (box_area / foreground) + angle_penalty


def estimate_deskew_angle(mask: Image.Image, max_deskew: float, angle_step: float) -> float:
    if max_deskew <= 0:
        return 0.0

    search_mask = resize_for_angle_search(mask)
    bbox = search_mask.getbbox()
    if bbox is None:
        return 0.0

    search_mask = search_mask.crop(padded_box(bbox, search_mask.size, 0.1))
    angles = np.arange(-max_deskew, max_deskew + (angle_step / 2.0), angle_step)
    best_angle = 0.0
    zero_cost = alignment_cost(search_mask, 0.0)
    best_cost = zero_cost

    for angle in angles:
        cost = alignment_cost(search_mask, float(angle))
        if cost < best_cost:
            best_cost = cost
            best_angle = float(angle)

    if zero_cost == float("inf"):
        return 0.0

    improvement = (zero_cost - best_cost) / zero_cost
    if improvement < 0.012:
        return 0.0

    return round(best_angle, 3)


def fill_color_from_border(image: Image.Image) -> tuple[int, int, int]:
    rgb = image.convert("RGB")
    arr = np.asarray(rgb)
    height, width, _ = arr.shape
    band = max(4, min(width, height) // 35)
    border = np.concatenate(
        [
            arr[:band, :, :].reshape(-1, 3),
            arr[-band:, :, :].reshape(-1, 3),
            arr[:, :band, :].reshape(-1, 3),
            arr[:, -band:, :].reshape(-1, 3),
        ]
    )
    return tuple(int(channel) for channel in np.median(border, axis=0))


def draw_debug_overlay(
    original: Image.Image,
    box: tuple[int, int, int, int] | None,
    debug_path: Path,
    mask: Image.Image,
) -> None:
    overlay = original.copy().convert("RGB")
    draw = ImageDraw.Draw(overlay)
    if box is not None:
        draw.rectangle(box, outline=(255, 0, 0), width=max(3, min(overlay.size) // 250))

    mask_preview = ImageOps.colorize(mask.resize(overlay.size), black="black", white="lime").convert("RGB")
    blended = Image.blend(overlay, mask_preview, alpha=0.22)
    debug_path.parent.mkdir(parents=True, exist_ok=True)
    blended.save(debug_path)


def trim_scan_edge_artifacts(image: Image.Image) -> Image.Image:
    gray = np.asarray(ImageOps.grayscale(image))
    height, width = gray.shape
    max_trim = max(8, min(width, height) // 60)

    def dark_fraction(values: np.ndarray) -> float:
        return float(np.count_nonzero(values < 35) / values.size)

    def edge_artifact_fraction(values: np.ndarray) -> float:
        return float(np.count_nonzero(values < 90) / values.size)

    def looks_like_dark_scan_edge(values: np.ndarray) -> bool:
        return dark_fraction(values) > 0.006 or edge_artifact_fraction(values) > 0.018

    top = 0
    bottom = height
    left = 0
    right = width

    for y in range(min(max_trim, height)):
        if looks_like_dark_scan_edge(gray[y, :]):
            top = y + 1

    for offset in range(min(max_trim, height - top)):
        y = height - 1 - offset
        if looks_like_dark_scan_edge(gray[y, :]):
            bottom = y

    for x in range(min(max_trim, width)):
        if looks_like_dark_scan_edge(gray[:, x]):
            left = x + 1

    for offset in range(min(max_trim, width - left)):
        x = width - 1 - offset
        if looks_like_dark_scan_edge(gray[:, x]):
            right = x

    if left <= 0 and top <= 0 and right >= width and bottom >= height:
        return image

    if right - left < width * 0.85 or bottom - top < height * 0.85:
        return image

    return image.crop((left, top, right, bottom))


def crop_one(
    source: Path,
    output_dir: Path,
    options: CropOptions,
) -> CropResult:
    try:
        with Image.open(source) as opened:
            image = safe_convert_rgb(opened)
    except Exception as exc:  # pragma: no cover - defensive I/O handling
        return CropResult(str(source), None, "error", 0.0, None, f"Could not open image: {exc}")

    initial_detection = detect_crop_region(image, options)
    if initial_detection is None:
        return CropResult(str(source), None, "skipped", 0.0, None, "No crop box found.")

    crop_box = initial_detection.box
    working = image.crop(crop_box)
    deskew_detection = detect_crop_region(working, options)
    deskew_mask = deskew_detection.mask if deskew_detection is not None else initial_detection.mask.crop(crop_box)
    angle = estimate_deskew_angle(deskew_mask, options.max_deskew, options.angle_step)
    if abs(angle) < MIN_DESKEW_APPLY_DEGREES:
        angle = 0.0

    final_box: tuple[int, int, int, int] | None = None
    if angle:
        fill = fill_color_from_border(working)
        working = working.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=fill)
        final_detection = detect_crop_region(working, options)
        if final_detection is not None:
            final_box = final_detection.box

    destination = unique_output_path(output_dir, source, options.overwrite)

    if options.debug:
        debug_path = output_dir / "_debug" / f"{source.stem}_debug.jpg"
        draw_debug_overlay(image, crop_box, debug_path, initial_detection.mask)

    if options.dry_run:
        method = initial_detection.method
        return CropResult(str(source), None, "dry-run", angle, crop_box, f"Analyzed only ({method} detection).")

    output_dir.mkdir(parents=True, exist_ok=True)
    cropped = working.crop(final_box) if final_box is not None else working
    cropped = trim_scan_edge_artifacts(cropped)
    save_kwargs = {}
    if destination.suffix.lower() in {".jpg", ".jpeg"}:
        save_kwargs.update({"quality": 95, "subsampling": 0})
    cropped.save(destination, **save_kwargs)

    method = initial_detection.method
    return CropResult(str(source), str(destination), "ok", angle, crop_box, f"Cropped successfully ({method} detection).")


def write_report(results: Sequence[CropResult], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "crop_report.json"
    report_path.write_text(
        json.dumps([asdict(result) for result in results], indent=2),
        encoding="utf-8",
    )


def summarize_results(results: Sequence[CropResult]) -> dict[str, int]:
    return {
        "ok": sum(result.status == "ok" for result in results),
        "dry-run": sum(result.status == "dry-run" for result in results),
        "skipped": sum(result.status == "skipped" for result in results),
        "error": sum(result.status == "error" for result in results),
    }


def run_batch(
    options: CropOptions,
    progress_callback: ProgressCallback | None = None,
) -> list[CropResult]:
    validate_options(options)

    images = [
        image
        for image in iter_images(options.input, options.pattern, options.recursive)
        if not path_is_relative_to(image, options.output)
    ]
    if not images:
        raise ValueError(f"No supported images found in {options.input}")

    results: list[CropResult] = []
    for index, source in enumerate(images, start=1):
        result = crop_one(source, output_dir_for_source(source, options), options)
        if progress_callback is not None:
            progress_callback(index, len(images), source, result)
        results.append(result)

    write_report(results, options.output)
    return results


def main() -> int:
    args = parse_args()
    options = options_from_args(args)

    def print_progress(index: int, total: int, source: Path, result: CropResult) -> None:
        print(f"[{index}/{total}] {source}")
        print(f"  {result.status}: {result.message}")
        if result.angle_degrees:
            print(f"  deskew angle: {result.angle_degrees:+.2f} degrees")

    try:
        results = run_batch(options, progress_callback=print_progress)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    summary = summarize_results(results)

    print()
    print(
        "Done. "
        f"ok={summary['ok']}, "
        f"dry-run={summary['dry-run']}, "
        f"skipped={summary['skipped']}, "
        f"error={summary['error']}"
    )
    print(f"Report: {options.output / 'crop_report.json'}")
    if options.debug:
        print(f"Debug previews: {options.output / '_debug'}")

    return 0 if summary["error"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
