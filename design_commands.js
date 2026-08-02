/**
 * design_commands.js — turn typed instructions into edits, with no model call.
 *
 * "make it bigger", "rotate 45", "move left", "make them red", "align left"
 * are all deterministic. Sending them to Gemini would cost a request, add a
 * second of latency, and occasionally get it wrong. A parser is instant,
 * free, offline, and cannot hallucinate.
 *
 * Same three-tier idea as the brain: regex for the unambiguous, the model
 * only for judgment. "Is this layout practical?" is a model question.
 * "Make it wider" is not.
 *
 * parse(text) -> {op, ...args} | null
 * apply(op, objects, selection) -> {changed, message}
 */

const NUM = "(-?\\d+(?:\\.\\d+)?)";

// NOTE: any pattern that needs NUM must be built with new RegExp — `${NUM}`
// inside a regex *literal* is literal text, not interpolation. That silently
// broke "bigger by 50%" while plain "bigger" kept working.
const RULES = [
  // size
  [new RegExp(`^(?:make (?:it|them|this) )?(?:bigger|larger|grow)(?: by ${NUM} ?%?)?$`, "i"),
    m => ({ op: "scale", by: m[1] ? 1 + (+m[1]) / 100 : 1.25 })],
  [new RegExp(`^(?:make (?:it|them|this) )?(?:smaller|shrink)(?: by ${NUM} ?%?)?$`, "i"),
    m => ({ op: "scale", by: m[1] ? Math.max(0.1, 1 - (+m[1]) / 100) : 0.8 })],
  [/^(?:make (?:it|them|this) )?(wider)$/i, () => ({ op: "scale", by: 1.3, axis: "x" })],
  [/^(?:make (?:it|them|this) )?(narrower|thinner)$/i, () => ({ op: "scale", by: 0.77, axis: "x" })],
  [/^(?:make (?:it|them|this) )?(taller)$/i, () => ({ op: "scale", by: 1.3, axis: "y" })],
  [/^(?:make (?:it|them|this) )?(shorter|flatter)$/i, () => ({ op: "scale", by: 0.77, axis: "y" })],
  [new RegExp(`^(?:set )?(?:size|scale) (?:to )?${NUM}%?$`, "i"),
    m => ({ op: "size", pct: +m[1] })],

  // rotation
  [new RegExp(`^rotate(?: (?:it|them|this))?(?: by)? ${NUM}(?: ?(?:deg|degrees|°))?$`, "i"),
    m => ({ op: "rotate", deg: +m[1] })],
  [/^(?:rotate|spin|turn)(?: it| them| this)?$/i, () => ({ op: "rotate", deg: 45 })],
  [/^(?:reset rotation|straighten|level)$/i, () => ({ op: "rotate", to: 0 })],

  // movement
  [new RegExp(`^(?:move|nudge|shift)(?: it| them| this)? (left|right|up|down)(?: (?:by )?${NUM})?$`, "i"),
    m => ({ op: "move", dir: m[1].toLowerCase(), px: m[2] ? +m[2] : 40 })],
  [/^(?:c(?:enter|entre))(?: it| them| this)?$/i, () => ({ op: "center" })],

  // colour
  [/^(?:make (?:it|them|this) |colou?r (?:it|them|this) (?:to )?|set colou?r (?:to )?)?(red|orange|amber|yellow|green|teal|cyan|blue|violet|purple|pink|white|grey|gray)$/i,
    m => ({ op: "color", name: m[1].toLowerCase() })],

  // shape type
  [/^(?:make (?:it|them|this) (?:a |an )?|change (?:it|them|this) to (?:a |an )?|turn (?:it|them|this) into (?:a |an )?)(box|rect|rectangle|square|circle|ellipse|ring|tri|triangle|arrow|line)$/i,
    m => ({ op: "kind", kind: m[1].toLowerCase() })],

  // arrangement
  [/^align (left|right|top|bottom|cent(?:er|re))$/i,
    m => ({ op: "align", edge: m[1].toLowerCase().replace("centre", "center") })],
  [/^(?:distribute|space)(?: them)?(?: (evenly|horizontally|vertically))?$/i,
    m => ({ op: "distribute", axis: /vert/i.test(m[1] || "") ? "y" : "x" })],
  [/^(?:tidy|clean ?up|arrange|grid)$/i, () => ({ op: "grid" })],

  // structure
  [/^(?:duplicate|copy|clone)(?: it| them| this)?$/i, () => ({ op: "duplicate" })],
  [/^(?:delete|remove|clear)(?: it| them| this)?$/i, () => ({ op: "delete" })],
  [/^(?:connect|link|join)(?: them)?$/i, () => ({ op: "connect" })],
  [/^(?:disconnect|unlink)$/i, () => ({ op: "disconnect" })],
  [/^(?:bring (?:to )?front|front)$/i, () => ({ op: "z", dir: 1 })],
  [/^(?:send (?:to )?back|back)$/i, () => ({ op: "z", dir: -1 })],

  // selection
  [/^select all$/i, () => ({ op: "select", what: "all" })],
  [/^(?:select )?none$|^deselect$/i, () => ({ op: "select", what: "none" })],
  [new RegExp(`^select (?:the )?(box|circle|ring|tri|triangle|arrow|line)e?s?$`, "i"),
    m => ({ op: "select", what: "kind", kind: m[1].toLowerCase() })],
];

export const COLORS = {
  red: "#ff5c5c", orange: "#ff9f43", amber: "#f0a52e", yellow: "#ffd93d",
  green: "#4ade80", teal: "#2dd4bf", cyan: "#48caff", blue: "#5b8cff",
  violet: "#a78bfa", purple: "#c084fc", pink: "#ff69aa",
  white: "#e8edf7", grey: "#8b95a6", gray: "#8b95a6",
};

const KIND_ALIAS = {
  rect: "box", rectangle: "box", square: "box",
  ellipse: "circle", triangle: "tri",
};

export function parse(text) {
  const t = (text || "").trim().replace(/\s+/g, " ").replace(/[.!]+$/, "");
  if (!t) return null;
  for (const [rx, build] of RULES) {
    const m = t.match(rx);
    if (m) {
      const out = build(m);
      if (out.kind) out.kind = KIND_ALIAS[out.kind] || out.kind;
      return out;
    }
  }
  return null;
}

/** Apply to a selection. Pure over the array so it is easy to test. */
export function apply(cmd, objects, selection) {
  const sel = selection.length ? selection : objects;
  if (!sel.length && cmd.op !== "select") return { changed: 0, message: "nothing selected" };
  let n = 0;

  const bounds = list => ({
    l: Math.min(...list.map(o => o.x - o.w / 2)),
    r: Math.max(...list.map(o => o.x + o.w / 2)),
    t: Math.min(...list.map(o => o.y - o.h / 2)),
    b: Math.max(...list.map(o => o.y + o.h / 2)),
  });

  switch (cmd.op) {
    case "scale":
      sel.forEach(o => {
        if (cmd.axis !== "y") o.w = Math.max(24, o.w * cmd.by);
        if (cmd.axis !== "x") o.h = Math.max(24, o.h * cmd.by);
        n++;
      });
      return { changed: n, message: `scaled ${n}` };

    case "size":
      sel.forEach(o => { const k = cmd.pct / 100;
                         o.w = Math.max(24, (o.w0 || o.w) * k);
                         o.h = Math.max(24, (o.h0 || o.h) * k); n++; });
      return { changed: n, message: `set to ${cmd.pct}%` };

    case "rotate":
      sel.forEach(o => {
        o.rot = cmd.to !== undefined ? cmd.to : o.rot + cmd.deg * Math.PI / 180;
        n++;
      });
      return { changed: n, message: cmd.to !== undefined ? "straightened" : `rotated ${cmd.deg}°` };

    case "move": {
      const d = { left: [-1, 0], right: [1, 0], up: [0, -1], down: [0, 1] }[cmd.dir];
      sel.forEach(o => { o.x += d[0] * cmd.px; o.y += d[1] * cmd.px; n++; });
      return { changed: n, message: `moved ${cmd.dir}` };
    }

    case "color":
      sel.forEach(o => { o.color = COLORS[cmd.name]; n++; });
      return { changed: n, message: `coloured ${cmd.name}` };

    case "kind":
      sel.forEach(o => { o.kind = cmd.kind; n++; });
      return { changed: n, message: `changed to ${cmd.kind}` };

    case "align": {
      const b = bounds(sel);
      sel.forEach(o => {
        if (cmd.edge === "left") o.x = b.l + o.w / 2;
        else if (cmd.edge === "right") o.x = b.r - o.w / 2;
        else if (cmd.edge === "top") o.y = b.t + o.h / 2;
        else if (cmd.edge === "bottom") o.y = b.b - o.h / 2;
        else { o.x = (b.l + b.r) / 2; }
        n++;
      });
      return { changed: n, message: `aligned ${cmd.edge}` };
    }

    case "distribute": {
      if (sel.length < 3) return { changed: 0, message: "need at least three" };
      const k = cmd.axis;
      const sorted = [...sel].sort((a, b2) => a[k] - b2[k]);
      const first = sorted[0][k], last = sorted[sorted.length - 1][k];
      const step = (last - first) / (sorted.length - 1);
      sorted.forEach((o, i) => { o[k] = first + step * i; n++; });
      return { changed: n, message: "distributed" };
    }

    case "grid": {
      const cols = Math.ceil(Math.sqrt(sel.length));
      const gapX = Math.max(...sel.map(o => o.w)) * 1.25;
      const gapY = Math.max(...sel.map(o => o.h)) * 1.25;
      const b = bounds(sel);
      sel.forEach((o, i) => {
        o.x = b.l + o.w / 2 + (i % cols) * gapX;
        o.y = b.t + o.h / 2 + Math.floor(i / cols) * gapY;
        o.rot = 0; n++;
      });
      return { changed: n, message: "tidied" };
    }

    case "z":
      sel.forEach(o => {
        const i = objects.indexOf(o);
        if (i < 0) return;
        objects.splice(i, 1);
        cmd.dir > 0 ? objects.push(o) : objects.unshift(o);
        n++;
      });
      return { changed: n, message: cmd.dir > 0 ? "brought to front" : "sent to back" };

    default:
      return { changed: 0, message: "" };
  }
}

/**
 * Describe the layout in words, so Nova can comment on it without ever
 * seeing pixels. Cheap: a short paragraph, not an image.
 */
export function describe(objects, canvasW, canvasH) {
  if (!objects.length) return "The canvas is empty.";
  const parts = objects.map((o, i) => {
    const col = Math.round((o.x / canvasW) * 100);
    const row = Math.round((o.y / canvasH) * 100);
    const size = Math.round((o.w / canvasW) * 100);
    const rot = Math.round(o.rot * 180 / Math.PI) % 360;
    return `${i + 1}. ${o.kind} at ${col}% across, ${row}% down, ` +
           `${size}% of width wide` + (rot ? `, rotated ${rot}°` : "");
  });
  const links = objects.filter(o => o.links?.length).length;
  return `${objects.length} objects on a ${canvasW}x${canvasH} canvas:\n` +
         parts.join("\n") + (links ? `\n${links} connected.` : "");
}
