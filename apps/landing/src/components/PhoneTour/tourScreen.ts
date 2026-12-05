/** A part of the phone screen, in the screenshot's own pixels. */
export type ScreenRect = { x: number; y: number; w: number; h: number };

/** Size of the cropped screenshot (tour-mobile-chat.webp), in its own pixels. */
export const TOUR_SCREEN = { width: 714, height: 1465 } as const;

export const TOUR_SCREEN_URL = new URL('../../Multimedia/tour-mobile-chat.webp', import.meta.url).href;

/** Space left between the described part and the spotlight ring. */
export const SPOT_PAD = 7;

/**
 * One step of a critically damped spring toward `target` (exact solution, so it
 * is stable at any frame time). Starts gently, never overshoots, and keeps its
 * velocity when the target changes mid-flight. Returns [value, velocity].
 */
export function springStep(value: number, velocity: number, target: number, omega: number, dt: number): [number, number] {
  const offset = value - target;
  const decay = Math.exp(-omega * dt);
  const drift = (velocity + omega * offset) * dt;
  return [target + (offset + drift) * decay, (velocity - omega * drift) * decay];
}
