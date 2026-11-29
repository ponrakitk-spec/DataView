"""Diagnose where the name leaves the OCR path on the synthetic development set.

python -m desktop.ocr_name_geometry_diagnostic DATASET WORK DIAGNOSTIC [REPORT.json]
WORK is the automatic-name trial folder (plan.json and the earlier capture.json);
DIAGNOSTIC is the output of ocr-name-geometry-diagnostic.mjs. Reference boxes are used
only here, after the pipeline has run. Output is aggregate only.
"""
import json
import math
from pathlib import Path
import statistics
import sys

BAND_SKEW_LIMIT = 0.035  # rowsOf in card-text.ts returns no rows above this rotation.
FULL, NONE = 0.99, 0.001


def project_points(points, matrix):
    projected = []
    for x, y in points:
        u, v, w = (row[0] * x + row[1] * y + row[2] for row in matrix)
        if not math.isfinite(w) or abs(w) < 1e-12:
            raise ValueError("The projection is undefined")
        projected.append((u / w, v / w))
    return projected


def project_box(box, matrix):
    """[left, top, right, bottom] to its projected quad, ordered TL, TR, BR, BL."""
    left, top, right, bottom = box
    return project_points([(left, top), (right, top), (right, bottom), (left, bottom)], matrix)


def area(polygon):
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]))) / 2


def coverage_fraction(quad, rectangle):
    """Share of the quad's area that lies inside [left, top, right, bottom]."""
    polygon = list(quad)
    total = area(polygon)
    if not total > 0:
        raise ValueError("The reference has no area")
    left, top, right, bottom = rectangle
    # Sutherland-Hodgman clipping against the four sides.
    for axis, limit, keep_greater in ((0, left, True), (0, right, False), (1, top, True), (1, bottom, False)):
        clipped = []
        for start, end in zip(polygon, polygon[1:] + polygon[:1]):
            inside = lambda point: point[axis] >= limit if keep_greater else point[axis] <= limit
            if inside(start):
                clipped.append(start)
            if inside(start) != inside(end):
                t = (limit - start[axis]) / (end[axis] - start[axis])
                clipped.append((start[0] + t * (end[0] - start[0]), start[1] + t * (end[1] - start[1])))
        polygon = clipped
        if not polygon:
            return 0.0
    return area(polygon) / total


def reference_quad(case, clear_box, degrees, variant_settings, canvas):
    """The generator's own geometry: the clear-image name box scaled or rotated about the centre."""
    width, height = canvas
    scale = variant_settings.get("scale", 1)
    angle = math.radians(degrees) if case["variant"] == "skew" else 0.0
    cos, sin = math.cos(angle) * scale, math.sin(angle) * scale
    cx, cy = case["width"] / 2, case["height"] / 2
    matrix = [[cos, -sin, cx - cos * width / 2 + sin * height / 2],
              [sin, cos, cy - sin * width / 2 - cos * height / 2], [0, 0, 1]]
    return project_box(clear_box, matrix)


def invert(m):
    (a, b, c), (d, e, f), (g, h, i) = m
    adjugate = [[e * i - f * h, c * h - b * i, b * f - c * e], [f * g - d * i, a * i - c * g, c * d - a * f],
                [d * h - e * g, b * g - a * h, a * e - b * d]]
    determinant = a * adjugate[0][0] + b * adjugate[1][0] + c * adjugate[2][0]
    return [[value / determinant for value in row] for row in adjugate]


def correlation(image_path, layout_path, matrix, shift=0):
    """Pearson correlation of the layout canvas with the original warped by the recorded matrix."""
    from PIL import Image

    original = Image.open(image_path).convert("L")
    layout = Image.open(layout_path).convert("L")
    moved = [[matrix[0][k] + shift * matrix[2][k] for k in range(3)], matrix[1], matrix[2]]
    inverse = invert(moved)
    flat = [value / inverse[2][2] for row in inverse for value in row][:8]
    warp = lambda source: source.transform(layout.size, Image.Transform.PERSPECTIVE, flat, Image.Resampling.BILINEAR)
    small = (layout.width // 4, layout.height // 4)
    warped = warp(original).resize(small).tobytes()
    valid = warp(Image.new("L", original.size, 255)).resize(small).tobytes()
    target = layout.resize(small).tobytes()
    pairs = [(a, b) for a, b, mask in zip(warped, target, valid) if mask == 255]
    return statistics.correlation([a for a, _ in pairs], [b for _, b in pairs])


def spread(values):
    return None if not values else {"min": round(min(values), 3), "median": round(statistics.median(values), 3),
                                    "max": round(max(values), 3)}


def summarise(items):
    def classes(key):
        counts = {"full": 0, "partial": 0, "none": 0, "unknown": 0}
        for item in items:
            value = item[key]
            counts["unknown" if value is None else "full" if value >= FULL else "none" if value <= NONE else "partial"] += 1
        return {**counts, "coverage": spread([item[key] for item in items if item[key] is not None])}

    tally = lambda key: {str(value): sum(item[key] == value for item in items) for value in sorted(
        {item[key] for item in items}, key=str)}
    return {
        "images": len(items),
        "coverage": {stage: classes(stage) for stage in ("locateCrop", "layoutCanvas", "nameRegion")},
        "firstStageBelowFull": tally("firstLoss"),
        "locate": {"cornersFound": sum(item["corners"] for item in items),
                   "rectifiedFrameMade": sum(item["rectified"] for item in items), "layoutFrom": tally("layoutChain"),
                   "chosenByNumberSearch": sum(item["fromNumberSearch"] for item in items)},
        "tesseractRotationRadians": {key: spread([abs(item[key]) for item in items if item[key] is not None])
                                     for key in ("thaiRotate", "bilingualRotate")},
        "overRowGate": {key: sum(item[key] is not None and abs(item[key]) > BAND_SKEW_LIMIT for item in items)
                        for key in ("thaiRotate", "bilingualRotate")},
        "lines": {key: spread([item[key] for item in items])
                  for key in ("thaiLines", "thaiRows", "bilingualLines", "bilingualRows")},
        "candidateRows": {key: sum(bool(item[key]) for item in items) for key in ("idRow", "englishRow", "hint")},
        "regionKind": tally("kind"),
        "referenceInLayout": {"top": spread([item["refTop"] for item in items]),
                              "bottom": spread([item["refBottom"] for item in items]),
                              "right": spread([item["refRight"] for item in items])},
        "nameRegionInLayout": {"top": spread([item["roiTop"] for item in items]),
                               "bottom": spread([item["roiBottom"] for item in items])},
    }


def analyse(dataset, work, diagnostic):
    from desktop.ocr_engine_compare import digest
    from desktop.ocr_name_auto_trial import load_capture, verify_plan

    entries = verify_plan((work / "plan.json").read_text(encoding="utf-8"))
    earlier = {row["id"]: row for row in load_capture(work, entries)["rows"]}
    old = json.loads((work / "capture.json").read_text(encoding="utf-8"))
    capture = json.loads((diagnostic / "capture.json").read_text(encoding="utf-8"))
    if (capture["planSha256"] != digest((work / "plan.json").read_bytes())
            or [row["id"] for row in capture["rows"]] != [entry["id"] for entry in entries]):
        raise ValueError("The diagnostic capture does not belong to this plan")
    read = lambda name: json.loads((dataset / name).read_text(encoding="utf-8"))
    cases = {case["id"]: case for case in read("cases.json")}
    boxes = {box["id"]: box["boxes"]["name"] for box in read("boxes.json")}
    metadata = read("dataset.json")
    degrees = {item["templateId"]: item["skewDegrees"] for item in metadata["templates"]}
    clear = {case["templateId"]: boxes[case["id"]] for case in cases.values() if case["variant"] == "clear"}

    control = dict.fromkeys(("name", "address", "taxId", "regionRectangle", "cropBytes"), 0)
    items, box_error, matched, shifted = [], [], [], []
    for row in capture["rows"]:
        key = row["id"]
        case, before = cases[key], earlier[key]
        for field in ("name", "address", "taxId"):
            control[field] += row["fields"][field] == before["scan"]["fields"][field]
        control["regionRectangle"] += row.get("region") == (before["crop"] or {}).get("rectangle")
        control["cropBytes"] += before["crop"] is not None and row["cropSha256"] == digest(
            (work / "crops" / before["crop"]["file"]).read_bytes())

        quad = reference_quad(case, clear[case["templateId"]], degrees[case["templateId"]],
                              metadata["variants"][case["variant"]], metadata["layout"]["canvas"])
        xs, ys = [p[0] for p in quad], [p[1] for p in quad]
        box_error.append(max(abs(a - b) for a, b in zip((min(xs), min(ys), max(xs), max(ys)), boxes[key])))

        def covered(frame, rectangle=None):
            if not frame or not frame["matrix"]:
                return None
            return coverage_fraction(project_points(quad, frame["matrix"]),
                                     rectangle or [0, 0, frame["width"], frame["height"]])

        layout, region = row.get("layout"), row.get("region")
        roi = region and [region["left"], region["top"], region["left"] + region["width"], region["top"] + region["height"]]
        located = next((frame for frame in row["frames"] if frame["chain"] == ["crop"]), None)
        stages = {"locateCrop": covered(located), "layoutCanvas": covered(layout),
                  "nameRegion": covered(layout, roi) if roi else None}
        first_loss = next((name for name, value in stages.items() if value is None or value < FULL), "none")
        inside = project_points(quad, layout["matrix"]) if layout and layout["matrix"] else None
        if inside:
            path = dataset / "images" / Path(case["name"]).name
            layout_path = diagnostic / "layouts" / f"{key}.png"
            matched.append(correlation(path, layout_path, layout["matrix"]))
            shifted.append(correlation(path, layout_path, layout["matrix"], shift=10))
        candidate = row.get("candidate") or {}
        items.append({
            "id": key, "variant": case["variant"], "degrees": degrees[case["templateId"]] if case["variant"] == "skew" else 0,
            **stages, "firstLoss": first_loss, "quad": inside, "roi": roi,
            "corners": bool(row["locate"]["corners"]), "rectified": any("rectify" in f["chain"] for f in row["frames"]), "layoutChain": " > ".join(layout["chain"]) if layout else "unknown",
            "fromNumberSearch": bool(row["chosen"]["fromNumberSearch"]),
            **{k: layout[k] for k in ("thaiRotate", "bilingualRotate", "thaiLines", "thaiRows", "bilingualLines",
                                      "bilingualRows")},
            "idRow": candidate.get("idRow"), "englishRow": candidate.get("englishRow"),
            "hint": bool(candidate.get("hints")), "kind": row["name"]["kind"],
            "refTop": min(p[1] for p in inside) / layout["height"], "refBottom": max(p[1] for p in inside) / layout["height"],
            "refRight": max(p[0] for p in inside) / layout["width"],
            "roiTop": roi[1] / layout["height"], "roiBottom": roi[3] / layout["height"],
        })
    skew = [item for item in items if item["variant"] == "skew"]
    cohorts = {"skew": summarise(skew), "other": summarise([i for i in items if i["variant"] != "skew"])}
    for label, test in (("skew positive angle", lambda d: d > 0), ("skew negative angle", lambda d: d < 0),
                        ("skew under 3.5 degrees", lambda d: abs(d) < 3.5), ("skew 3.5 degrees or more", lambda d: abs(d) >= 3.5)):
        chosen = [item for item in skew if test(item["degrees"])]
        if chosen:
            cohorts[label] = summarise(chosen)
    report = {
        "synthetic": True, "split": "development", "seed": metadata["seed"], "images": len(items),
        "stage": "diagnosis only; the application is unchanged",
        "coverageMeaning": "share of the generator's padded name rectangle inside the region; not a reading score",
        "classes": {"full": f">= {FULL}", "none": f"<= {NONE}"},
        "control": {"total": len(items), "equalToEarlierCapture": control},
        "checks": {"referenceVsGeneratorBoxMaxPixels": round(max(box_error), 2),
                   "matrixPixelCorrelation": spread(matched), "sameWithMatrixShifted10Pixels": spread(shifted)},
        "skewDegreesAbsolute": spread([abs(item["degrees"]) for item in skew]),
        "cohorts": cohorts, "edge": capture["edge"], "previousEdge": old["edge"], "sourceSha256": capture["sourceSha256"],
    }
    return report, items


def draw_samples(diagnostic, items):
    """Overlay the reference quad (green) and the name region (red) on synthetic layout canvases."""
    from PIL import Image, ImageDraw

    folder = diagnostic / "samples"
    folder.mkdir(exist_ok=True)
    chosen = [i for i in items if i["variant"] == "skew"] + [i for i in items if i["variant"] == "clear"][:3]
    for item in chosen:
        image = Image.open(diagnostic / "layouts" / f"{item['id']}.png").convert("RGB")
        draw = ImageDraw.Draw(image)
        draw.polygon(item["quad"], outline=(0, 150, 0), width=5)
        draw.rectangle(item["roi"], outline=(220, 0, 0), width=5)
        image.save(folder / f"{item['variant']}-{item['id']}.png")


def main(argv):
    if len(argv) not in (3, 4):
        raise SystemExit("Expected DATASET WORK DIAGNOSTIC [REPORT.json]")
    dataset, work, diagnostic = (Path(value).resolve() for value in argv[:3])
    try:
        report, items = analyse(dataset, work, diagnostic)
        draw_samples(diagnostic, items)
        text = json.dumps(report, indent=2) + "\n"
        if len(argv) == 4:
            Path(argv[3]).write_text(text, encoding="utf-8", newline="\n")
        print(text)
    except Exception:
        raise SystemExit("error: The analysis failed. Check the verified inputs.") from None


if __name__ == "__main__":
    main(sys.argv[1:])
