/*
 * Orders the page's 3D work so scenes don't build at the same time: the hero
 * settles first (models loaded, shaders compiled, entrance played), and only
 * then do scenes further down build theirs.
 */
let settle: () => void = () => undefined;
const settled = new Promise<void>((resolve) => {
  settle = resolve;
});

/** Called by the hero when its entrance is over, or when it has given up. */
export function markHeroSettled() {
  settle();
}

/**
 * Resolves in the first idle moment after the hero has settled, or after
 * `fallbackMs` if it never does (no hero on the page, or it is offscreen).
 */
export function afterHeroSettles(fallbackMs = 6000): { promise: Promise<void>; cancel: () => void } {
  let cancelled = false;
  let idle = 0;
  let timer = 0;
  const promise = new Promise<void>((resolve) => {
    const finish = () => {
      if (!cancelled) resolve();
    };
    const whenIdle = () => {
      if (cancelled) return;
      window.clearTimeout(timer);
      if (typeof window.requestIdleCallback === 'function') idle = window.requestIdleCallback(finish, { timeout: 1000 });
      else timer = window.setTimeout(finish, 200);
    };
    timer = window.setTimeout(whenIdle, fallbackMs);
    void settled.then(whenIdle);
  });
  return {
    promise,
    cancel: () => {
      cancelled = true;
      window.clearTimeout(timer);
      if (idle !== 0) window.cancelIdleCallback?.(idle);
    },
  };
}
