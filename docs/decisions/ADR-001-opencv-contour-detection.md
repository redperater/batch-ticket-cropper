# ADR-001: Use OpenCV for clear ticket-boundary detection

## Status

Accepted

## Date

2026-07-14

## Context

The cropper already uses Pillow and NumPy masks to find a ticket surface or
printed content. That is effective for straight scans, but it cannot identify a
clear skewed or perspective-shaped ticket as a document boundary. We need an
offline, Windows-compatible improvement that preserves the current fallbacks
for ambiguous scans.

## Decision

Add `opencv-python` and run a contour detector before the existing mask-based
detectors. The detector accepts only a sufficiently large, convex contour with
four corners, then crops to its padded bounding box. If it cannot find that
high-confidence shape, the cropper continues with the existing surface and
foreground detectors.

## Alternatives considered

### Keep only the existing threshold masks

This adds no dependency, but it cannot distinguish a genuine four-sided ticket
boundary from a generic surface region.

### Use OCR to locate printed content

OCR can be useful for tickets with no visible paper edge, but it introduces
large models and does not reliably establish the paper boundary. It remains a
possible future fallback, not a requirement for this cropper.

### Apply a perspective transform immediately

The first iteration deliberately keeps the existing rectangular output model.
Warping a ticket changes output geometry and needs representative scan samples
and separate acceptance criteria.

## Consequences

- Clear quadrilateral tickets are recognized before surface or foreground masks.
- Ambiguous scans retain their existing behavior.
- The executable build includes the OpenCV dependency.
- Perspective-shaped tickets are bounded, not perspective-warped.
