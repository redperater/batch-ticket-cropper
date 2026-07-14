from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from crop_tickets import CropOptions, run_batch, summarize_results, validate_options


def make_scan(path: Path, angle: float = 0.0) -> None:
    canvas = Image.new("RGB", (1200, 800), (246, 246, 243))
    ticket = Image.new("RGB", (420, 190), (255, 255, 250))
    draw = ImageDraw.Draw(ticket)
    draw.rectangle((0, 0, 419, 189), outline=(70, 70, 68), width=4)
    draw.text((26, 24), "AUDIT TICKET", fill=(20, 20, 20))
    draw.text((26, 68), "OR No. 001234", fill=(20, 20, 20))
    draw.text((26, 112), "Amount: 1,250.00", fill=(20, 20, 20))
    draw.line((24, 150, 395, 150), fill=(35, 35, 35), width=3)
    ticket = ticket.rotate(angle, expand=True, fillcolor=(246, 246, 243))
    canvas.paste(ticket, (390, 300))
    canvas.save(path, quality=95)


def make_offcenter_trip_ticket_scan(path: Path) -> None:
    canvas = Image.new("RGB", (1000, 1400), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    draw.line((0, 0, 999, 0), fill=(12, 12, 12), width=4)
    draw.line((0, 0, 0, 1399), fill=(18, 18, 18), width=3)

    ticket_box = (450, 0, 890, 720)
    draw.rectangle(ticket_box, fill=(220, 222, 215))
    draw.rectangle(ticket_box, outline=(205, 207, 200), width=2)
    draw.text((600, 50), "MINERGY", fill=(45, 45, 45))
    draw.text((595, 92), "Trip Ticket", fill=(45, 45, 45))
    for index, y in enumerate(range(145, 650, 45)):
        draw.text((485, y - 18), f"Field {index + 1}:", fill=(55, 55, 55))
        draw.line((610, y, 860, y), fill=(35, 35, 35), width=2)
    canvas.save(path, quality=95)


def make_perspective_ticket_scan(path: Path) -> None:
    canvas = Image.new("RGB", (1200, 900), (247, 247, 244))
    draw = ImageDraw.Draw(canvas)
    ticket = [(240, 170), (960, 110), (1010, 720), (180, 770)]
    draw.polygon(ticket, fill=(220, 222, 215), outline=(65, 65, 62), width=6)
    draw.text((490, 270), "AUDIT TRIP TICKET", fill=(30, 30, 30))
    draw.text((500, 340), "Reference: 001234", fill=(30, 30, 30))
    draw.line((390, 450, 850, 420), fill=(45, 45, 45), width=3)
    canvas.save(path, quality=95)


class CropTicketsTests(unittest.TestCase):
    def test_run_batch_crops_straight_and_crooked_scans(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_dir = root / "scans"
            output_dir = root / "cropped"
            input_dir.mkdir()
            make_scan(input_dir / "straight.jpg", angle=0)
            make_scan(input_dir / "crooked.jpg", angle=-5)

            results = run_batch(
                CropOptions(
                    input=input_dir,
                    output=output_dir,
                    debug=True,
                    overwrite=True,
                )
            )

            summary = summarize_results(results)
            self.assertEqual(summary["ok"], 2)
            self.assertEqual(summary["error"], 0)
            self.assertTrue((output_dir / "straight_cropped.jpg").exists())
            self.assertTrue((output_dir / "crooked_cropped.jpg").exists())
            self.assertTrue((output_dir / "crop_report.json").exists())
            self.assertTrue((output_dir / "_debug" / "straight_debug.jpg").exists())

    def test_run_batch_ignores_scan_edges_when_ticket_is_offcenter(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_dir = root / "scans"
            output_dir = root / "cropped"
            input_dir.mkdir()
            make_offcenter_trip_ticket_scan(input_dir / "ticket.jpg")

            results = run_batch(
                CropOptions(
                    input=input_dir,
                    output=output_dir,
                    debug=True,
                    overwrite=True,
                )
            )

            self.assertEqual(results[0].status, "ok")
            crop_box = results[0].crop_box
            self.assertIsNotNone(crop_box)
            assert crop_box is not None
            left, top, right, bottom = crop_box
            self.assertGreater(left, 360)
            self.assertLess(right, 960)
            self.assertLess(bottom, 820)
            self.assertLess(right - left, 620)
            self.assertLess(bottom - top, 860)
            with Image.open(output_dir / "ticket_cropped.jpg") as cropped:
                top_row = ImageOps.grayscale(cropped).crop((0, 0, cropped.width, 1))
                top_values = list(top_row.tobytes())
            dark_fraction = sum(1 for value in top_values if value < 35) / len(top_values)
            self.assertLess(dark_fraction, 0.006)

    def test_run_batch_uses_opencv_contour_for_perspective_ticket(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_dir = root / "scans"
            output_dir = root / "cropped"
            input_dir.mkdir()
            make_perspective_ticket_scan(input_dir / "perspective.jpg")

            results = run_batch(
                CropOptions(
                    input=input_dir,
                    output=output_dir,
                    overwrite=True,
                )
            )

            self.assertEqual(results[0].status, "ok")
            self.assertIn("opencv-contour", results[0].message)
            self.assertTrue((output_dir / "perspective_cropped.jpg").exists())

    def test_run_batch_mirrors_input_subfolders(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_dir = root / "Trip Ticket Audit"
            first_vehicle = input_dir / "Vehicles" / "HILUX UPI 887"
            second_vehicle = input_dir / "Vehicles" / "L300 ABC 123"
            output_dir = root / "cropped"
            first_vehicle.mkdir(parents=True)
            second_vehicle.mkdir(parents=True)
            make_scan(first_vehicle / "ticket.jpg", angle=0)
            make_scan(second_vehicle / "ticket.jpg", angle=0)

            results = run_batch(
                CropOptions(
                    input=input_dir,
                    output=output_dir,
                    recursive=True,
                    mirror_structure=True,
                    overwrite=True,
                )
            )

            self.assertEqual(len(results), 2)
            self.assertTrue(
                (
                    output_dir
                    / input_dir.name
                    / "Vehicles"
                    / "HILUX UPI 887"
                    / "ticket_cropped.jpg"
                ).exists()
            )
            self.assertTrue(
                (
                    output_dir
                    / input_dir.name
                    / "Vehicles"
                    / "L300 ABC 123"
                    / "ticket_cropped.jpg"
                ).exists()
            )
            self.assertTrue((output_dir / "crop_report.json").exists())

    def test_validate_options_rejects_missing_input(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            missing = Path(temp_dir) / "missing"
            with self.assertRaises(ValueError):
                validate_options(CropOptions(input=missing))


if __name__ == "__main__":
    unittest.main()
