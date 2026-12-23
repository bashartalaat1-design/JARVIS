// Gesture recognition from MediaPipe hand landmarks, with no camera and no
// rendering in it: a plain function from landmark frames to viewer actions, so it
// can be tested by feeding it synthetic hands.
//
// Distances are measured against the hand's own span (wrist to middle knuckle), so
// a pinch means the same thing whether he is leaning over the laptop or sitting
// back on the sofa. Every threshold below is in hand-span units, never pixels.

export type Landmark = { x: number; y: number; z: number };
export type GestureName = 'none' | 'palm' | 'pinch' | 'swipe' | 'release';

export type GestureEvent =
  | { kind: 'rotate'; dx: number; dy: number; label: string }
  | { kind: 'zoom'; factor: number; label: string }
  | { kind: 'grab'; x: number; y: number; label: string }
  | { kind: 'move'; dx: number; dy: number; label: string }
  | { kind: 'release'; label: string }
  | { kind: 'swipe'; direction: -1 | 1; label: string };

const WRIST = 0;
const THUMB_TIP = 4;
const INDEX_TIP = 8;
const MIDDLE_MCP = 9;
const INDEX_MCP = 5;

const PINCH_ON = 0.42; // pinch starts below this many hand-spans
const PINCH_OFF = 0.55; // and only ends above this one: hysteresis stops flicker
const DEAD_ZONE = 0.02; // a hand-span; smaller moves are tremor, not intent
const SWIPE_SPEED = 1.1; // hand-spans per second
const SMOOTHING = 0.45; // exponential smoothing on the palm point

export function handSpan(landmarks: Landmark[]): number {
  const wrist = landmarks[WRIST];
  const knuckle = landmarks[MIDDLE_MCP];
  return Math.max(Math.hypot(knuckle.x - wrist.x, knuckle.y - wrist.y), 1e-4);
}

export function pinchDistance(landmarks: Landmark[]): number {
  const thumb = landmarks[THUMB_TIP];
  const index = landmarks[INDEX_TIP];
  return Math.hypot(thumb.x - index.x, thumb.y - index.y, thumb.z - index.z) / handSpan(landmarks);
}

export function palmPoint(landmarks: Landmark[]): { x: number; y: number; z: number } {
  const index = landmarks[INDEX_MCP];
  const middle = landmarks[MIDDLE_MCP];
  const wrist = landmarks[WRIST];
  return {
    x: (index.x + middle.x + wrist.x) / 3,
    y: (index.y + middle.y + wrist.y) / 3,
    z: (index.z + middle.z + wrist.z) / 3,
  };
}

/** True when the fingers are extended: the open-palm pose that orbits. */
export function isPalmOpen(landmarks: Landmark[]): boolean {
  const span = handSpan(landmarks);
  const tips = [8, 12, 16, 20];
  const bases = [5, 9, 13, 17];
  let extended = 0;
  tips.forEach((tip, index) => {
    const distance = Math.hypot(landmarks[tip].x - landmarks[bases[index]].x, landmarks[tip].y - landmarks[bases[index]].y) / span;
    if (distance > 0.55) extended += 1;
  });
  return extended >= 3;
}

export class GestureRecognizer {
  private smoothed: { x: number; y: number } | null = null;
  private lastPalm: { x: number; y: number; t: number } | null = null;
  private pinching = false;
  private grabbing = false;
  private lastEmit = Number.NEGATIVE_INFINITY;
  private fastFrames = 0;

  reset() {
    this.smoothed = null;
    this.lastPalm = null;
    this.pinching = false;
    this.grabbing = false;
  }

  /** One frame in, the actions to run out. `tNow` is milliseconds. */
  update(landmarks: Landmark[] | null, tNow: number): GestureEvent[] {
    if (!landmarks || landmarks.length < 21) {
      if (this.grabbing) {
        this.grabbing = false;
        this.pinching = false;
        this.smoothed = null;
        this.lastPalm = null;
        return [{ kind: 'release', label: 'سحبت إيدك' }];
      }
      this.smoothed = null;
      this.lastPalm = null;
      return [];
    }
    const raw = palmPoint(landmarks);
    const span = handSpan(landmarks);
    this.smoothed = this.smoothed
      ? { x: this.smoothed.x + (raw.x - this.smoothed.x) * SMOOTHING, y: this.smoothed.y + (raw.y - this.smoothed.y) * SMOOTHING }
      : { x: raw.x, y: raw.y };
    const palm = { x: this.smoothed.x, y: this.smoothed.y };

    const pinch = pinchDistance(landmarks);
    const wasPinching = this.pinching;
    if (!this.pinching && pinch < PINCH_ON) this.pinching = true;
    else if (this.pinching && pinch > PINCH_OFF) this.pinching = false;

    const previous = this.lastPalm;
    this.lastPalm = { ...palm, t: tNow };
    const events: GestureEvent[] = [];
    if (!previous) return events;

    const dt = Math.max((tNow - previous.t) / 1000, 1 / 120);
    const dx = (palm.x - previous.x) / span;
    const dy = (palm.y - previous.y) / span;
    const speed = Math.hypot(dx, dy) / dt;

    if (this.pinching) {
      if (!wasPinching) {
        // A pinch that starts on the model grabs it; the caller decides whether a
        // part was under the finger.
        this.grabbing = true;
        events.push({ kind: 'grab', x: palm.x, y: palm.y, label: 'قبضة على الجزء' });
        return events;
      }
      if (Math.abs(dx) > DEAD_ZONE || Math.abs(dy) > DEAD_ZONE) {
        events.push({ kind: 'move', dx: dx * 12, dy: dy * 12, label: 'تحريك الجزء باليد' });
      }
      return events;
    }

    if (wasPinching && this.grabbing) {
      this.grabbing = false;
      events.push({ kind: 'release', label: 'فتحت القبضة' });
      return events;
    }

    this.fastFrames = speed > SWIPE_SPEED && Math.abs(dx) > Math.abs(dy) * 1.6 ? this.fastFrames + 1 : 0;
    if (isPalmOpen(landmarks) && this.fastFrames >= 3) {
      if (tNow - this.lastEmit > 350) {
        this.fastFrames = 0;
        this.lastEmit = tNow;
        events.push({ kind: 'swipe', direction: dx > 0 ? 1 : -1, label: dx > 0 ? 'سحبة يمين' : 'سحبة شمال' });
      }
      return events;
    }

    if (this.fastFrames > 0) return events; // a fast move is a swipe in progress, not an orbit
    if (Math.abs(dx) > DEAD_ZONE || Math.abs(dy) > DEAD_ZONE) {
      events.push({ kind: 'rotate', dx: dx * 220, dy: dy * 220, label: 'كف مفتوح: دوران' });
    }
    return events;
  }
}

/** A synthetic open hand, for tests: palm centred at (x, y), fingers spread. */
export function fakeHand(x: number, y: number, size = 0.1, pinch = false): Landmark[] {
  const points: Landmark[] = Array.from({ length: 21 }, () => ({ x, y, z: 0 }));
  points[WRIST] = { x, y: y + size, z: 0 };
  points[MIDDLE_MCP] = { x, y, z: 0 };
  points[INDEX_MCP] = { x: x - size * 0.5, y: y + size * 0.2, z: 0 };
  const fingerTips = [8, 12, 16, 20];
  fingerTips.forEach((tip, index) => {
    points[tip] = { x: x - size * 0.6 + index * size * 0.4, y: y - size * 1.6, z: 0 };
  });
  const bases = [5, 9, 13, 17];
  bases.forEach((base, index) => {
    points[base] = { x: x - size * 0.6 + index * size * 0.4, y: y + size * 0.1, z: 0 };
  });
  // A pinch puts the thumb tip on the index tip, which is what the recogniser
  // measures; an open hand spreads the thumb away from the fingers.
  points[THUMB_TIP] = pinch
    ? { ...points[INDEX_TIP], z: 0 }
    : { x: x - size * 2.2, y: y + size * 0.3, z: 0 };
  points[3] = { x: x - size * 1.6, y: y + size * 0.5, z: 0 };
  return points;
}
