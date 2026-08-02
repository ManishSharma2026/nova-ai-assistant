/**
 * shapes.js — draw roughly, get a clean shape.
 *
 * The feature that turns a canvas into a design tool: scribble a circle and
 * it becomes a circle. Sketch a rectangle and the corners square up. Draw a
 * line with a hook on the end and it becomes an arrow.
 *
 * ALL LOCAL, NO MODEL. This is geometry — resample the stroke, measure
 * closure, find corners by curvature, compare against ideal forms. An LLM
 * would be slower, cost a request, and be worse at it: "is this closed" is a
 * distance comparison, not a judgment call.
 *
 * recognise(points, opts) -> {kind, confidence, ...geometry} | null
 *   kinds: circle · ellipse · rect · triangle · line · arrow · polygon · path
 */

/* ── helpers ─────────────────────────────────────────── */

const dist = (a, b) => Math.hypot(b.x - a.x, b.y - a.y);

function pathLength(pts) {
  let d = 0;
  for (let i = 1; i < pts.length; i++) d += dist(pts[i - 1], pts[i]);
  return d;
}

/** Even spacing makes every downstream measure stable regardless of speed. */
export function resample(pts, n = 64) {
  if (pts.length < 2) return pts.slice();
  const total = pathLength(pts);
  if (total === 0) return pts.slice();
  const step = total / (n - 1);
  const out = [pts[0]];
  let d = 0;
  let prev = pts[0];

  for (let i = 1; i < pts.length;) {
    const seg = dist(prev, pts[i]);
    if (d + seg >= step) {
      const t = (step - d) / seg;
      const p = { x: prev.x + t * (pts[i].x - prev.x),
                  y: prev.y + t * (pts[i].y - prev.y) };
      out.push(p);
      prev = p;
      d = 0;
    } else {
      d += seg;
      prev = pts[i];
      i++;
    }
  }
  while (out.length < n) out.push(pts[pts.length - 1]);
  return out.slice(0, n);
}

function bbox(pts) {
  const xs = pts.map(p => p.x), ys = pts.map(p => p.y);
  const l = Math.min(...xs), r = Math.max(...xs);
  const t = Math.min(...ys), b = Math.max(...ys);
  return { l, r, t, b, w: r - l, h: b - t, cx: (l + r) / 2, cy: (t + b) / 2 };
}

/**
 * Corner detection by turning angle over a window.
 *
 * `wrap` matters: on a CLOSED stroke the corner where the start meets the end
 * sits at the array boundary, and a linear scan skips it. That made every
 * rectangle look like a triangle.
 */
function corners(pts, thresholdDeg = 40, wrap = false) {
  const n = pts.length;
  const k = 4;
  const raw = [];
  const from = wrap ? 0 : k;
  const to = wrap ? n : n - k;

  for (let i = from; i < to; i++) {
    const a = pts[wrap ? (i - k + n) % n : i - k];
    const b = pts[i];
    const c = pts[wrap ? (i + k) % n : i + k];
    const v1 = { x: b.x - a.x, y: b.y - a.y };
    const v2 = { x: c.x - b.x, y: c.y - b.y };
    const m1 = Math.hypot(v1.x, v1.y), m2 = Math.hypot(v2.x, v2.y);
    if (m1 < 1e-6 || m2 < 1e-6) continue;
    const cosang = (v1.x * v2.x + v1.y * v2.y) / (m1 * m2);
    const ang = Math.acos(Math.max(-1, Math.min(1, cosang))) * 180 / Math.PI;
    if (ang > thresholdDeg) raw.push({ i, ang });
  }

  // Collapse runs of adjacent detections into a single corner, keeping the
  // sharpest. A hand-drawn corner spreads over several samples.
  const merged = [];
  for (const c of raw) {
    const last = merged[merged.length - 1];
    if (last && Math.abs(c.i - last.i) < 7) {
      if (c.ang > last.ang) merged[merged.length - 1] = c;
    } else merged.push(c);
  }
  // wrapping can produce a duplicate at both ends of the array
  if (wrap && merged.length > 1) {
    const first = merged[0], last = merged[merged.length - 1];
    if ((first.i + n - last.i) % n < 7) merged.pop();
  }
  return merged;
}

/**
 * How round, measured AFTER normalising the bounding box to a square.
 *
 * Raw radius spread only finds circles — an ellipse has genuinely varying
 * radii and scored as badly as a scribble. Normalising first means an
 * ellipse and a circle both come out round, and the aspect ratio afterwards
 * tells you which one it is.
 */
function circularity(pts, box) {
  const sx = box.w > 1 ? 1 / box.w : 1;
  const sy = box.h > 1 ? 1 / box.h : 1;
  const rs = pts.map(p => Math.hypot((p.x - box.cx) * sx, (p.y - box.cy) * sy));
  const mean = rs.reduce((a, b) => a + b, 0) / rs.length;
  if (mean === 0) return 1;
  const sd = Math.sqrt(rs.reduce((a, r) => a + (r - mean) ** 2, 0) / rs.length);
  return sd / mean;
}

/** How straight: deviation from the line joining the endpoints. */
function straightness(pts) {
  const a = pts[0], b = pts[pts.length - 1];
  const len = dist(a, b);
  if (len < 1e-6) return 1;
  let worst = 0;
  for (const p of pts) {
    const t = ((p.x - a.x) * (b.x - a.x) + (p.y - a.y) * (b.y - a.y)) / (len * len);
    const proj = { x: a.x + t * (b.x - a.x), y: a.y + t * (b.y - a.y) };
    worst = Math.max(worst, dist(p, proj));
  }
  return worst / len;
}

/* ── recognition ─────────────────────────────────────── */

export function recognise(raw, opts = {}) {
  if (!raw || raw.length < 4) return null;
  const pts = resample(raw, 64);
  const box = bbox(pts);
  const diag = Math.hypot(box.w, box.h);
  if (diag < (opts.minSize ?? 24)) return null;

  const closeGap = dist(pts[0], pts[pts.length - 1]) / diag;
  const closed = closeGap < (opts.closeTol ?? 0.22);
  const cs = corners(pts, 40, closed);       // wrap only makes sense if closed
  const circ = circularity(pts, box);

  const base = { box, points: pts, closed, corners: cs.length };

  // ── open strokes ──
  if (!closed) {
    // Measure straightness on the SHAFT only. An arrowhead is a deliberate
    // kink at the end; including it made every arrow look like a scribble.
    const shaft = pts.slice(0, Math.floor(pts.length * 0.78));
    const shaftStraight = straightness(shaft);
    const whole = straightness(pts);

    if (shaftStraight < 0.07) {
      const tailStart = Math.floor(pts.length * 0.7);
      const hook = cs.some(c => c.i >= tailStart) || whole > shaftStraight * 2.2;
      return {
        ...base,
        kind: hook ? "arrow" : "line",
        confidence: 1 - shaftStraight * 6,
        from: shaft[0], to: shaft[shaft.length - 1],
      };
    }
    return { ...base, kind: "path", confidence: 0.5 };
  }

  // ── closed strokes ──
  // Circularity (aspect-normalised) is the strongest single signal: a round
  // stroke keeps a near-constant normalised radius, a polygon does not.
  if (circ < 0.11 && cs.length <= 2) {
    const ratio = box.w / (box.h || 1);
    const isCircle = ratio > 0.75 && ratio < 1.33;
    const r = (box.w + box.h) / 4;
    return {
      ...base,
      kind: isCircle ? "circle" : "ellipse",
      confidence: Math.max(0.4, 1 - circ * 5),
      cx: box.cx, cy: box.cy,
      rx: isCircle ? r : box.w / 2,
      ry: isCircle ? r : box.h / 2,
    };
  }

  if (cs.length === 3) {
    return { ...base, kind: "triangle", confidence: 0.8,
             vertices: cs.map(c => pts[c.i]) };
  }

  if (cs.length === 4) {
    // squareness: how much of the bounding box the stroke actually fills
    const fill = pathLength(pts) / (2 * (box.w + box.h));
    return { ...base, kind: "rect", confidence: Math.max(0.4, 1 - Math.abs(1 - fill)),
             x: box.cx, y: box.cy, w: box.w, h: box.h };
  }

  if (cs.length >= 5 && cs.length <= 10) {
    return { ...base, kind: "polygon", confidence: 0.6,
             vertices: cs.map(c => pts[c.i]) };
  }

  return { ...base, kind: "path", confidence: 0.4 };
}

/** Turn a recognition into a workshop object. */
export function toObject(rec, DPR = 1) {
  const b = rec.box;
  const common = { x: b.cx, y: b.cy, w: Math.max(24, b.w), h: Math.max(24, b.h),
                   rot: 0, grab: null, fade: 1 };
  switch (rec.kind) {
    case "circle":
    case "ellipse":
      return { ...common, kind: "circle", w: rec.rx * 2, h: rec.ry * 2 };
    case "rect":
      return { ...common, kind: "box" };
    case "triangle":
      return { ...common, kind: "tri" };
    case "line":
    case "arrow":
      return { ...common, kind: rec.kind, from: rec.from, to: rec.to };
    case "polygon":
      return { ...common, kind: "poly", vertices: rec.vertices };
    default:
      return { ...common, kind: "path", points: rec.points };
  }
}
