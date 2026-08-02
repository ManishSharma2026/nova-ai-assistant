/**
 * head.js — nod and shake detection from the webcam.
 *
 * Same gestures as head_gestures.py, different sensor. AirPods give better
 * signal when you are wearing them; the camera works when you are not. Both
 * feed the same yes/no vocabulary, so Nova does not care which one answered.
 *
 * COSTS NOTHING TO RUN. MediaPipe is WASM on-device, the pose maths is
 * trigonometry. No API, no tokens, no network after the model downloads once.
 *
 * Why relative windows rather than absolute angles: head pose from a camera
 * drifts with lighting and distance, and everyone's neutral head position is
 * different. Detecting motion *patterns* inside a short window sidesteps all
 * of that — no calibration step, works for anyone immediately.
 */

const MP = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14";
const MODEL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/" +
              "face_landmarker/float16/1/face_landmarker.task";

const WINDOW_MS = 1200;
const COOLDOWN = 1100;

export class HeadTracker {
  constructor(opts = {}) {
    this.on = opts;
    this.nodDeg = opts.nodDeg ?? 10;
    this.shakeDeg = opts.shakeDeg ?? 12;
    this.buf = [];
    this.running = false;
    this.landmarker = null;
    this.video = null;
    this._lastFire = 0;
    this.pose = null;          // {pitch, yaw, roll} in degrees, live
    this.present = false;      // is a face visible at all
  }

  /** Share a video element with HandTracker rather than opening a second one. */
  async start(videoEl) {
    const { FaceLandmarker, FilesetResolver } = await import(MP);
    const vision = await FilesetResolver.forVisionTasks(`${MP}/wasm`);
    this.landmarker = await FaceLandmarker.createFromOptions(vision, {
      baseOptions: { modelAssetPath: MODEL, delegate: "GPU" },
      runningMode: "VIDEO",
      numFaces: 1,
    });

    if (videoEl) this.video = videoEl;
    else {
      this.video = Object.assign(document.createElement("video"),
        { autoplay: true, playsInline: true, muted: true });
      this.video.srcObject = await navigator.mediaDevices.getUserMedia({
        video: { width: 640, height: 480, facingMode: "user" } });
      await this.video.play();
    }
    this.running = true;
    return this;
  }

  stop() {
    this.running = false;
    this.buf = [];
    this.pose = null;
    this.present = false;
  }

  /** Call once per frame. Safe to call with the same timestamp as HandTracker. */
  update(now = performance.now()) {
    if (!this.running || !this.landmarker || this.video?.readyState < 2) return;

    let res;
    try { res = this.landmarker.detectForVideo(this.video, now); }
    catch { return; }

    const faces = res?.faceLandmarks;
    if (!faces || !faces.length) {
      if (this.present) { this.present = false; this.on.onPresence?.(false); }
      this.pose = null;
      return;
    }
    if (!this.present) { this.present = true; this.on.onPresence?.(true); }

    const p = poseFromLandmarks(faces[0]);
    if (!p) return;
    this.pose = p;
    this.on.onPose?.(p);

    this.buf.push({ t: now, ...p });
    const cut = now - WINDOW_MS * 2;
    while (this.buf.length && this.buf[0].t < cut) this.buf.shift();

    this._analyse(now);
  }

  _analyse(now) {
    if (now - this._lastFire < COOLDOWN) return;
    const recent = this.buf.filter(s => now - s.t < WINDOW_MS);
    if (recent.length < 10) return;

    const pitch = recent.map(s => s.pitch);
    const yaw = recent.map(s => s.yaw);
    const pRange = Math.max(...pitch) - Math.min(...pitch);
    const yRange = Math.max(...yaw) - Math.min(...yaw);
    const pMid = (Math.max(...pitch) + Math.min(...pitch)) / 2;
    const yMid = (Math.max(...yaw) + Math.min(...yaw)) / 2;

    // A shake OSCILLATES. Requiring two midpoint crossings is what stops
    // simply turning to look at something registering as "no".
    const yCross = crossings(yaw, yMid, this.shakeDeg * 0.35);
    const pCross = crossings(pitch, pMid, this.nodDeg * 0.35);

    if (yRange > this.shakeDeg && yCross >= 2 && yRange > pRange * 1.3) {
      this._fire("shake", yRange);
    } else if (pRange > this.nodDeg && pCross >= 1 && pRange > yRange * 1.2) {
      this._fire("nod", pRange);
    }
  }

  _fire(kind, amount) {
    this._lastFire = performance.now();
    this.buf = [];
    if (kind === "nod") this.on.onNod?.(amount);
    else this.on.onShake?.(amount);
  }

  /** Ask a yes/no question. Resolves true, false, or null on timeout. */
  ask(timeout = 8000) {
    return new Promise(resolve => {
      const prevNod = this.on.onNod, prevShake = this.on.onShake;
      const done = v => {
        clearTimeout(timer);
        this.on.onNod = prevNod; this.on.onShake = prevShake;
        resolve(v);
      };
      const timer = setTimeout(() => done(null), timeout);
      this.on.onNod = () => done(true);
      this.on.onShake = () => done(false);
    });
  }
}

/**
 * Head pose from landmark geometry rather than the transformation matrix.
 *
 * The matrix route needs you to know MediaPipe's exact column ordering and
 * Euler convention, and getting it wrong yields angles that look plausible
 * and are wrong. Geometry is unambiguous and verifiable: where the nose sits
 * relative to the cheeks tells you yaw, relative to the eye-chin line tells
 * you pitch. Everything is normalised by face size, so it works at any
 * distance from the camera.
 *
 * Landmarks: 1 nose tip · 152 chin · 234/454 cheeks · 33/263 eye corners
 */
const L = { NOSE: 1, CHIN: 152, CHEEK_R: 234, CHEEK_L: 454, EYE_R: 33, EYE_L: 263 };

export function poseFromLandmarks(pts) {
  const n = pts[L.NOSE], chin = pts[L.CHIN];
  const cr = pts[L.CHEEK_R], cl = pts[L.CHEEK_L];
  const er = pts[L.EYE_R], el = pts[L.EYE_L];
  if (!n || !chin || !cr || !cl || !er || !el) return null;

  const faceW = Math.hypot(cl.x - cr.x, cl.y - cr.y) || 1e-6;

  // yaw: nose drifts toward the cheek you are turning away from
  const midX = (cr.x + cl.x) / 2, midY = (cr.y + cl.y) / 2;
  const yaw = ((n.x - midX) / faceW) * 180;

  // pitch: nose rides up the eye->chin span as you tip your head back
  const eyeX = (er.x + el.x) / 2, eyeY = (er.y + el.y) / 2;
  const faceH = Math.hypot(chin.x - eyeX, chin.y - eyeY) || 1e-6;
  const along = ((n.y - eyeY) / faceH) - 0.40;      // ~0.40 is neutral
  const pitch = along * 180;

  // roll: tilt of the eye line
  const roll = Math.atan2(el.y - er.y, el.x - er.x) * 180 / Math.PI;

  return { pitch, yaw, roll, faceW, midX, midY };
}

function crossings(vals, centre, thresh) {
  let n = 0, side = 0;
  for (const v of vals) {
    const s = v > centre + thresh ? 1 : v < centre - thresh ? -1 : 0;
    if (s && s !== side) { if (side) n++; side = s; }
  }
  return n;
}

/* ── on-demand ──
   Watching for a nod all day is the most expensive thing Nova could do:
   video capture plus face inference every frame, for a gesture you make
   maybe twenty times. So do not watch. Wake the camera when a question is
   actually asked, take the answer, shut it off.

   Cost: a few seconds of camera per day instead of hours. The model stays
   loaded between calls, so the second question starts instantly. */

let _shared = null;          // model kept warm, camera not

export async function askOnce({ timeout = 8000, videoEl = null,
                                onReady = null } = {}) {
  if (!_shared) _shared = new HeadTracker({});

  let ownVideo = null;
  try {
    if (!_shared.landmarker || !_shared.video?.srcObject) {
      if (!videoEl) {
        ownVideo = Object.assign(document.createElement("video"),
          { autoplay: true, playsInline: true, muted: true });
        ownVideo.srcObject = await navigator.mediaDevices.getUserMedia({
          video: { width: 640, height: 480, facingMode: "user" } });
        await ownVideo.play();
      }
      await _shared.start(videoEl || ownVideo);
    }
    _shared.running = true;
    onReady?.();

    // drive frames only while we are waiting for the answer
    let live = true;
    const pump = () => {
      if (!live) return;
      _shared.update(performance.now());
      requestAnimationFrame(pump);
    };
    pump();

    const answer = await _shared.ask(timeout);
    live = false;
    return answer;
  } catch (e) {
    return null;
  } finally {
    _shared.running = false;
    _shared.buf = [];
    // release the camera; keep the loaded model so the next ask is instant
    const stream = (videoEl || ownVideo)?.srcObject;
    if (ownVideo && stream) stream.getTracks().forEach(t => t.stop());
    if (ownVideo) _shared.video = null;
  }
}

/** True if the machine is on battery — worth checking before always-on modes. */
export async function onBattery() {
  try {
    const b = await navigator.getBattery?.();
    return b ? !b.charging : false;
  } catch { return false; }
}

/**
 * Use AirPods if they are on, the camera if not, and keep working either way.
 * Nova only needs a yes or a no — which sensor produced it is irrelevant.
 *
 * mode: "ondemand" (default) camera only while a question is open
 *       "always"            continuous; only sensible while plugged in
 */
export class AnyHead {
  constructor(opts = {}) {
    this.opts = opts;
    this.mode = opts.mode || "ondemand";
    this.camera = null;
    this.source = "none";
  }

  async start(videoEl) {
    if (this.mode !== "always") { this.source = "ondemand"; return this; }
    if (await onBattery() && !this.opts.allowOnBattery) {
      console.info("head: on battery — staying on-demand to save power");
      this.mode = "ondemand"; this.source = "ondemand"; return this;
    }
    try {
      this.camera = new HeadTracker(this.opts);
      await this.camera.start(videoEl);
      this.source = "camera";
    } catch (e) {
      this.source = "none";
      this.opts.onError?.(e);
    }
    return this;
  }

  update(now) { this.camera?.update(now); }

  /** Works in either mode — on-demand wakes the camera just for this. */
  ask(timeout = 8000) {
    if (this.mode === "always" && this.camera) return this.camera.ask(timeout);
    return askOnce({ timeout, onReady: this.opts.onReady });
  }

  stop() { this.camera?.stop(); this.camera = null; }
}
