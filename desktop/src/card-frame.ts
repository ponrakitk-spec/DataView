import type * as OpenCv from "@techstark/opencv-js";

type Cv = typeof OpenCv;
type Point = { x: number; y: number };
type Bounds = { x: number; y: number; width: number; height: number };

let cvReady: Promise<Cv> | undefined;

function openCv() {
  return cvReady ??= new Promise<Cv>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = new URL("./ocr/opencv.js", window.location.href).href;
    script.onerror = () => reject(new Error("เปิดตัวหากรอบบัตรไม่ได้"));
    script.onload = () => {
      const cv = (window as Window & { cv?: Cv | Promise<Cv> }).cv;
      if (!cv) { reject(new Error("เปิดตัวหากรอบบัตรไม่ได้")); return; }
      Promise.resolve(cv).then(resolve, reject);
    };
    document.head.append(script);
  });
}

function canvasFor(width: number, height: number) {
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width));
  canvas.height = Math.max(1, Math.round(height));
  return canvas;
}

function imageMat(cv: Cv, canvas: HTMLCanvasElement) {
  const context = canvas.getContext("2d")!;
  return cv.matFromImageData(context.getImageData(0, 0, canvas.width, canvas.height));
}

function textRegion(cv: Cv, edges: OpenCv.Mat): Bounds | undefined {
  const { cols: width, rows: height } = edges;
  const integral = new cv.Mat();
  try {
    cv.integral(edges, integral, cv.CV_32S);
    const sum = integral.data32S;
    const stride = width + 1;
    const pixels = (x: number, y: number, right: number, bottom: number) =>
      sum[bottom * stride + right] - sum[y * stride + right] - sum[bottom * stride + x] + sum[y * stride + x];
    let best: Bounds | undefined;
    let bestScore = 0.012;
    for (const fraction of [.38, .49, .60, .72, .84]) {
      for (const ratio of [1.6, 1 / 1.6]) {
        const w = Math.round(Math.min(width * fraction, height * .82 * ratio));
        const h = Math.round(w / ratio);
        if (w < 32 || h < 32) continue;
        const area = w * h;
        const sizeWeight = (area / (width * height)) ** .39;
        const stepX = Math.max(8, Math.floor(width / 30));
        const stepY = Math.max(8, Math.floor(height / 30));
        for (let y = 0; y + h <= height; y += stepY) {
          for (let x = 0; x + w <= width; x += stepX) {
            const outerX = Math.max(0, x - Math.floor(w / 5));
            const outerY = Math.max(0, y - Math.floor(h / 5));
            const outerRight = Math.min(width, x + w + Math.floor(w / 5));
            const outerBottom = Math.min(height, y + h + Math.floor(h / 5));
            const inner = pixels(x, y, x + w, y + h);
            const outer = pixels(outerX, outerY, outerRight, outerBottom);
            const margin = (outerRight - outerX) * (outerBottom - outerY) - area;
            const score = (inner / area - .75 * (outer - inner) / Math.max(1, margin)) * sizeWeight / 255;
            if (score <= bestScore) continue;
            bestScore = score;
            best = { x, y, width: w, height: h };
          }
        }
      }
    }
    return best;
  } finally {
    integral.delete();
  }
}

function overlap(a: Bounds, b: Bounds) {
  const width = Math.max(0, Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x));
  const height = Math.max(0, Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y));
  return width * height / (a.width * a.height + b.width * b.height - width * height);
}

function cardCorners(cv: Cv, edges: OpenCv.Mat, region: Bounds) {
  const joined = new cv.Mat();
  const hierarchy = new cv.Mat();
  const contours = new cv.MatVector();
  const poly = new cv.Mat();
  const kernel = cv.getStructuringElement(cv.MORPH_RECT, new cv.Size(7, 7));
  try {
    cv.morphologyEx(edges, joined, cv.MORPH_CLOSE, kernel);
    cv.findContours(joined, contours, hierarchy, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE);
    let best: Point[] | undefined;
    let bestScore = .58;
    for (let i = 0; i < contours.size(); i++) {
      const contour = contours.get(i);
      try {
        if (cv.contourArea(contour) < region.width * region.height * .45) continue;
        cv.approxPolyDP(contour, poly, cv.arcLength(contour, true) * .025, true);
        if (poly.rows !== 4 || !cv.isContourConvex(poly)) continue;
        const { size } = cv.minAreaRect(poly);
        const ratio = Math.max(size.width, size.height) / Math.min(size.width, size.height);
        if (ratio < 1.3 || ratio > 1.95) continue;
        const score = overlap(cv.boundingRect(poly), region);
        if (score <= bestScore) continue;
        bestScore = score;
        best = Array.from({ length: 4 }, (_, j) => ({ x: poly.data32S[j * 2], y: poly.data32S[j * 2 + 1] }));
      } finally {
        contour.delete();
      }
    }
    return best;
  } finally {
    for (const mat of [joined, hierarchy, contours, poly, kernel]) mat.delete();
  }
}

function rectify(cv: Cv, image: HTMLCanvasElement, points: Point[]) {
  const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);
  const center = points.reduce((sum, point) => ({ x: sum.x + point.x / 4, y: sum.y + point.y / 4 }), { x: 0, y: 0 });
  const order = points.slice().sort((a, b) => Math.atan2(a.y - center.y, a.x - center.x) - Math.atan2(b.y - center.y, b.x - center.x));
  if (distance(order[0], order[1]) + distance(order[2], order[3]) < distance(order[1], order[2]) + distance(order[3], order[0])) {
    order.push(order.shift()!);
  }
  const output = canvasFor(1200, 750);
  const padding = 20;
  const right = output.width - padding - 1;
  const bottom = output.height - padding - 1;
  const rgba = imageMat(cv, image);
  const source = cv.matFromArray(4, 1, cv.CV_32FC2, order.flatMap(point => [point.x, point.y]));
  const destination = cv.matFromArray(4, 1, cv.CV_32FC2, [padding, padding, right, padding, right, bottom, padding, bottom]);
  const transform = cv.getPerspectiveTransform(source, destination);
  const corrected = new cv.Mat();
  try {
    cv.warpPerspective(rgba, corrected, transform, new cv.Size(output.width, output.height));
    cv.imshow(output, corrected);
    return output;
  } finally {
    for (const mat of [rgba, source, destination, transform, corrected]) mat.delete();
  }
}

export async function locateCard(image: ImageBitmap): Promise<HTMLCanvasElement[]> {
  const cv = await openCv();
  const scale = Math.min(1, 850 / Math.max(image.width, image.height));
  const preview = canvasFor(image.width * scale, image.height * scale);
  preview.getContext("2d")!.drawImage(image, 0, 0, preview.width, preview.height);
  const rgba = imageMat(cv, preview);
  const gray = new cv.Mat();
  const edges = new cv.Mat();
  let region: Bounds | undefined;
  let corners: Point[] | undefined;
  try {
    cv.cvtColor(rgba, gray, cv.COLOR_RGBA2GRAY);
    cv.GaussianBlur(gray, gray, new cv.Size(3, 3), 0);
    cv.Canny(gray, edges, 40, 105);
    region = textRegion(cv, edges);
    if (region) {
      cv.Canny(gray, edges, 20, 60);
      corners = cardCorners(cv, edges, region);
    }
  } finally {
    for (const mat of [rgba, gray, edges]) mat.delete();
  }
  if (!region) return [];
  const x = Math.max(0, Math.floor(region.x - region.width * .10));
  const y = Math.max(0, Math.floor(region.y - region.height * .10));
  const width = Math.min(preview.width, Math.ceil(region.x + region.width * 1.10)) - x;
  const height = Math.min(preview.height, Math.ceil(region.y + region.height * 1.10)) - y;
  const xScale = image.width / preview.width;
  const yScale = image.height / preview.height;
  const quarterTurn = height > width;
  const horizontal = 1200;
  const vertical = Math.round(horizontal * Math.min(width, height) / Math.max(width, height));
  const crop = canvasFor(quarterTurn ? vertical : horizontal, quarterTurn ? horizontal : vertical);
  crop.getContext("2d")!.drawImage(image, x * xScale, y * yScale, width * xScale, height * yScale, 0, 0, crop.width, crop.height);
  if (corners && corners.every(point => point.x > x && point.y > y && point.x < x + width && point.y < y + height)) {
    const scaled = corners.map(point => ({ x: (point.x - x) * crop.width / width, y: (point.y - y) * crop.height / height }));
    return [rectify(cv, crop, scaled), crop];
  }
  return [crop];
}
