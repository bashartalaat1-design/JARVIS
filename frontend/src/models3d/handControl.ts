// Camera + MediaPipe Hands. This file only produces landmark frames; the
// recognition lives in handGestures.ts and the actions in the viewer.
import { FilesetResolver, HandLandmarker, type NormalizedLandmark } from '@mediapipe/tasks-vision';

export type HandFrame = { landmarks: { x: number; y: number; z: number }[] | null; at: number };

const CONNECTIONS: [number, number][] = [
  [0, 1], [1, 2], [2, 3], [3, 4],
  [0, 5], [5, 6], [6, 7], [7, 8],
  [5, 9], [9, 10], [10, 11], [11, 12],
  [9, 13], [13, 14], [14, 15], [15, 16],
  [13, 17], [17, 18], [18, 19], [19, 20], [0, 17],
];

export class HandController {
  private landmarker: HandLandmarker | null = null;
  private stream: MediaStream | null = null;
  private frame = 0;
  private running = false;

  async start(video: HTMLVideoElement, onFrame: (frame: HandFrame) => void, onStatus: (line: string) => void) {
    if (this.running) return;
    onStatus('بجهّز الكاميرا…');
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480, facingMode: 'user' }, audio: false });
    } catch (error) {
      onStatus(`مش قادر أفتح الكاميرا: ${error instanceof Error ? error.name : 'خطأ'}`);
      throw error;
    }
    video.srcObject = this.stream;
    await video.play().catch(() => undefined);
    if (!this.landmarker) {
      onStatus('بحمّل موديل اليد…');
      const fileset = await FilesetResolver.forVisionTasks('/mediapipe/wasm');
      this.landmarker = await HandLandmarker.createFromOptions(fileset, {
        baseOptions: { modelAssetPath: '/mediapipe/hand_landmarker.task', delegate: 'GPU' },
        runningMode: 'VIDEO',
        numHands: 2,
        minHandDetectionConfidence: 0.5,
        minTrackingConfidence: 0.5,
      });
    }
    this.running = true;
    onStatus('الكاميرا شغالة — ورّيني إيدك');
    const loop = () => {
      if (!this.running) return;
      this.frame = requestAnimationFrame(loop);
      if (!this.landmarker || video.readyState < 2) return;
      const now = performance.now();
      try {
        const result = this.landmarker.detectForVideo(video, now);
        const hand = (result.landmarks?.[0] ?? null) as NormalizedLandmark[] | null;
        onFrame({
          landmarks: hand ? hand.map(point => ({ x: point.x, y: point.y, z: point.z })) : null,
          at: now,
        });
      } catch {
        /* one bad frame must not stop the loop */
      }
    };
    loop();
  }

  stop() {
    this.running = false;
    cancelAnimationFrame(this.frame);
    this.stream?.getTracks().forEach(track => track.stop());
    this.stream = null;
  }

  get active() {
    return this.running;
  }
}

/** The tracked skeleton, drawn over the preview so he can see it is following him. */
export function drawSkeleton(canvas: HTMLCanvasElement, landmarks: { x: number; y: number }[] | null, mirror = true) {
  const context = canvas.getContext('2d');
  if (!context) return;
  const { width, height } = canvas;
  context.clearRect(0, 0, width, height);
  if (!landmarks) return;
  const point = (index: number) => ({
    x: (mirror ? 1 - landmarks[index].x : landmarks[index].x) * width,
    y: landmarks[index].y * height,
  });
  context.strokeStyle = '#5ce1e6';
  context.lineWidth = 2;
  CONNECTIONS.forEach(([a, b]) => {
    const start = point(a);
    const end = point(b);
    context.beginPath();
    context.moveTo(start.x, start.y);
    context.lineTo(end.x, end.y);
    context.stroke();
  });
  context.fillStyle = '#ffd166';
  landmarks.forEach((_, index) => {
    const spot = point(index);
    context.beginPath();
    context.arc(spot.x, spot.y, 3, 0, Math.PI * 2);
    context.fill();
  });
}
