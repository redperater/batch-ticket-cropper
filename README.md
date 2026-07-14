# Batch Ticket Cropper

This folder contains a Python script for batch-cropping scanned ticket photos.
It keeps the original scans untouched and writes cropped copies to a separate
folder.

## Why this approach

The graceful solution is conservative automation:

1. Detect the ticket/content area against the scanner background.
2. Correct small crooked scans with a deskew search.
3. Crop with a little padding so edges are not cut off.
4. Save debug previews and a JSON report so questionable files can be reviewed.

This works best when the ticket is visibly different from the scanner bed or
when the printed ticket content is clear. If a white ticket is on a white
background with no visible edge, the script will crop around the printed content
plus padding rather than magically finding invisible paper edges.

### Detection order

The cropper uses the first reliable signal it finds:

1. A clear, convex four-sided ticket boundary detected with OpenCV.
2. A ticket surface distinct from the scanner bed.
3. The printed foreground content as a conservative fallback.

OpenCV contour detection is intentionally selective. It does not try to infer
an invisible edge or transform the ticket's perspective; when no trustworthy
quadrilateral is present, the existing surface and foreground methods remain in
control.

## Setup

Install the dependencies:

```powershell
pip install -r requirements.txt
```

If `python` opens the Microsoft Store on this machine, install Python from
python.org first, or use the bundled Codex Python path for testing:

```powershell
& "C:\Users\miner\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" crop_tickets.py scans --output cropped
```

## Usage

Put scans in a folder such as `scans`, then run:

```powershell
python crop_tickets.py scans --output cropped
```

Useful options:

```powershell
# Preview analysis only, no cropped files saved
python crop_tickets.py scans --output preview --dry-run --debug

# Search subfolders too
python crop_tickets.py scans --output cropped --recursive

# Search subfolders and recreate the folder tree under the output folder
python crop_tickets.py scans --output cropped --recursive --mirror-structure

# Crop a bit looser
python crop_tickets.py scans --output cropped --padding 0.12

# Disable deskew if the rotation estimate is not helpful
python crop_tickets.py scans --output cropped --max-deskew 0
```

Outputs:

- Cropped images go into the output folder.
- Debug previews go into `_debug` when `--debug` is used.
- `crop_report.json` records each file, crop box, deskew angle, and status.

## Windows app

The GUI app lets you browse for both folders:

- `Scan folder`: where the scanned ticket images are.
- `Output folder`: where the cropped copies should be saved.

To build the Windows executable:

```powershell
.\build_exe.ps1
```

The built app will be saved here:

```powershell
dist\TicketCropper.exe
```

When `Mirror folder structure` is enabled in the Windows app, choosing `scans`
as the input and `cropped` as the output creates results under
`cropped\scans\...`, preserving the input subfolders.

`Save debug previews` is off by default. Turn it on only when checking why a
particular scan cropped poorly; otherwise no `_debug` folders are created.
