import { useCallback, useEffect, useRef, useState } from 'react';

/** A canvas that redraws every frame with the elapsed seconds since it started. */
export function useCanvas(draw: (ctx: CanvasRenderingContext2D, width: number, height: number, time: number) => void, deps: unknown[] = []) {
  // The element is state, not only a ref: when a mode swaps one canvas for
  // another the loop has to follow the new node, or it keeps drawing off-screen.
  const [canvas, setCanvas] = useState<HTMLCanvasElement | null>(null);
  const ref = useCallback((node: HTMLCanvasElement | null) => setCanvas(node), []);
  const drawRef = useRef(draw);
  drawRef.current = draw;
  useEffect(() => {
    if (!canvas) return;
    const context = canvas.getContext('2d');
    if (!context) return;
    let frame = 0;
    const started = performance.now();
    const render = () => {
      frame = requestAnimationFrame(render);
      const rect = canvas.getBoundingClientRect();
      const ratio = Math.min(window.devicePixelRatio, 2);
      if (canvas.width !== Math.floor(rect.width * ratio) || canvas.height !== Math.floor(rect.height * ratio)) {
        canvas.width = Math.floor(rect.width * ratio);
        canvas.height = Math.floor(rect.height * ratio);
      }
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, rect.width, rect.height);
      drawRef.current(context, rect.width, rect.height, (performance.now() - started) / 1000);
    };
    render();
    return () => cancelAnimationFrame(frame);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canvas, ...deps]);
  return ref;
}

export function grid(ctx: CanvasRenderingContext2D, width: number, height: number, step = 32) {
  ctx.strokeStyle = 'rgba(92,225,230,0.10)';
  ctx.lineWidth = 1;
  for (let x = 0; x < width; x += step) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, height);
    ctx.stroke();
  }
  for (let y = 0; y < height; y += step) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
    ctx.stroke();
  }
}
