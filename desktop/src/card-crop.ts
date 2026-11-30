// crop-only-v1: decide which part of the photo becomes the card frame. Pure geometry, no imports.
// Corners are detector evidence only; this does not guarantee they are the real card edges.

export type Point = { x: number; y: number };
export type Bounds = { x: number; y: number; width: number; height: number };
export type Size = { width: number; height: number };
export type CardCropInput = { image: Size; preview: Size; region: Bounds | null; corners: readonly Point[] | null };
export type CardCropReason =
  "legacy-rectify" | "corners-union" | "full-no-corners" | "full-invalid-corners" | "legacy-orientation-mismatch";
export type CardCropPlan =
  | { kind: "none"; reason: "invalid-size" | "no-region" | "invalid-region" }
  | { kind: "crop"; reason: CardCropReason; previewBounds: Bounds; sourceBounds: Bounds; canvas: Size; rectifyCorners: Point[] | null };

const validSize = ({ width, height }: Size) => Number.isInteger(width) && Number.isInteger(height) && width > 0 && height > 0;

const validRegion = ({ x, y, width, height }: Bounds, preview: Size) =>
  [x, y, width, height].every(Number.isFinite) && width > 0 && height > 0 &&
  x < preview.width && y < preview.height && x + width > 0 && y + height > 0;

// The region with a 10% margin on each side, clamped to the preview.
function expanded(region: Bounds, preview: Size): Bounds {
  const x = Math.max(0, Math.floor(region.x - region.width * .10));
  const y = Math.max(0, Math.floor(region.y - region.height * .10));
  const width = Math.min(preview.width, Math.ceil(region.x + region.width * 1.10)) - x;
  const height = Math.min(preview.height, Math.ceil(region.y + region.height * 1.10)) - y;
  return { x, y, width, height };
}

// Four distinct points inside the preview that form a convex quadrilateral. Sorting is for this check only.
function validCorners(corners: readonly Point[], preview: Size) {
  if (corners.length !== 4 || !corners.every(({ x, y }) => Number.isFinite(x) && Number.isFinite(y) &&
      x >= 0 && y >= 0 && x <= preview.width && y <= preview.height)) return false;
  if (corners.some((point, i) => corners.slice(i + 1).some(other => other.x === point.x && other.y === point.y))) return false;
  const center = corners.reduce((sum, point) => ({ x: sum.x + point.x / 4, y: sum.y + point.y / 4 }), { x: 0, y: 0 });
  const order = corners.slice().sort((a, b) => Math.atan2(a.y - center.y, a.x - center.x) - Math.atan2(b.y - center.y, b.x - center.x));
  const turns = order.map((a, i) => {
    const b = order[(i + 1) % 4];
    const c = order[(i + 2) % 4];
    return (b.x - a.x) * (c.y - b.y) - (b.y - a.y) * (c.x - b.x);
  });
  return turns.every(turn => turn > 0) || turns.every(turn => turn < 0);
}

function around(corners: readonly Point[]): Bounds {
  const xs = corners.map(point => point.x);
  const ys = corners.map(point => point.y);
  const x = Math.min(...xs);
  const y = Math.min(...ys);
  return { x, y, width: Math.max(...xs) - x, height: Math.max(...ys) - y };
}

function union(a: Bounds, b: Bounds): Bounds {
  const x = Math.min(a.x, b.x);
  const y = Math.min(a.y, b.y);
  return { x, y, width: Math.max(a.x + a.width, b.x + b.width) - x, height: Math.max(a.y + a.height, b.y + b.height) - y };
}

export function planCardCrop({ image, preview, region, corners }: CardCropInput): CardCropPlan {
  if (!validSize(image) || !validSize(preview)) return { kind: "none", reason: "invalid-size" };
  if (!region) return { kind: "none", reason: "no-region" };
  if (!validRegion(region, preview)) return { kind: "none", reason: "invalid-region" };
  const legacy = expanded(region, preview);
  const usable = corners && validCorners(corners, preview) ? corners : null;
  // Rectification keeps its earlier gate: every corner strictly inside the earlier crop.
  const rectifiable = usable?.every(point => point.x > legacy.x && point.y > legacy.y &&
    point.x < legacy.x + legacy.width && point.y < legacy.y + legacy.height) ?? false;

  let reason: CardCropReason;
  let bounds = legacy;
  if (rectifiable) {
    reason = "legacy-rectify";
  } else if (usable) {
    reason = "corners-union";
    bounds = union(legacy, expanded(around(usable), preview));
  } else if ((region.width >= region.height) === (preview.width >= preview.height)) {
    // Without corner evidence the text region is not taken to be the card.
    reason = corners === null ? "full-no-corners" : "full-invalid-corners";
    bounds = { x: 0, y: 0, width: preview.width, height: preview.height };
  } else {
    // The whole photo would change the reading direction; this keeps the earlier crop and may cut the card.
    reason = "legacy-orientation-mismatch";
  }

  const { x, y, width, height } = bounds;
  const xScale = image.width / preview.width;
  const yScale = image.height / preview.height;
  const long = 1200;
  const short = Math.max(1, Math.round(long * Math.min(width, height) / Math.max(width, height)));
  const canvas = height > width ? { width: short, height: long } : { width: long, height: short };
  return {
    kind: "crop",
    reason,
    previewBounds: bounds,
    sourceBounds: { x: x * xScale, y: y * yScale, width: width * xScale, height: height * yScale },
    canvas,
    rectifyCorners: rectifiable && usable
      ? usable.map(point => ({ x: (point.x - x) * canvas.width / width, y: (point.y - y) * canvas.height / height }))
      : null,
  };
}
