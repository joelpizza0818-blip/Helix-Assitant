import { lazy, Suspense, useEffect, useRef, useState, type CSSProperties } from 'react';
import { afterHeroSettles } from '../three/sceneSchedule';
import { SPOT_PAD, TOUR_SCREEN, TOUR_SCREEN_URL, type ScreenRect } from './tourScreen';
import './PhoneTour.css';

const PhoneTour3D = lazy(() => import('./PhoneTour3D'));

type TourStep = { title: string; body: string; rect: ScreenRect };

/* Rects are in the screenshot's own pixels (714 × 1465). Copy follows movil/lib/features/chat. */
const STEPS: TourStep[] = [
  {
    title: 'Know when you’re connected.',
    body: 'The pill in the header shows whether your phone is offline, connecting or connected to your PC. The menu opens new chats, the desktop panel, subagents and remote control.',
    rect: { x: 8, y: 8, w: 698, h: 64 },
  },
  {
    title: 'Talk to the agent on your PC.',
    body: 'What you write goes to the HELIX agent running on your computer, and its replies come back here as a chat.',
    rect: { x: 14, y: 96, w: 686, h: 182 },
  },
  {
    title: 'Choose the model.',
    body: 'Switch models from your phone: local models through Ollama, open-weight cloud models, or providers that use your own API key.',
    rect: { x: 16, y: 1318, w: 178, h: 42 },
  },
  {
    title: 'Add context or run a command.',
    body: 'The + button attaches a note, your clipboard or a screenshot requested from your PC. The terminal button sends a command to your PC’s shell.',
    rect: { x: 26, y: 1376, w: 126, h: 62 },
  },
  {
    title: 'Type it or say it.',
    body: 'Write your request, or switch to voice mode with the waveform button, then send it.',
    rect: { x: 152, y: 1376, w: 538, h: 62 },
  },
];

/* Share of the scroll spent on the overview before the first step, and held on the last one. */
const OVERVIEW_SHARE = 0.1;
const END_HOLD = 0.06;

const PHONE_LABEL = 'The HELIX mobile app showing a short chat, with a model selector and a message composer.';

const pct = (value: number, total: number) => `${(value / total) * 100}%`;

/** Used when WebGL or the model is unavailable: the same screen in a flat frame, spotlight in CSS. */
function FlatPhone({ spot }: { spot: ScreenRect | null }) {
  const [last, setLast] = useState(spot);
  if (spot && spot !== last) setLast(spot);
  const rect = spot ?? last;
  const style: CSSProperties | undefined = rect
    ? {
        left: pct(rect.x - SPOT_PAD, TOUR_SCREEN.width),
        top: pct(rect.y - SPOT_PAD, TOUR_SCREEN.height),
        width: pct(rect.w + SPOT_PAD * 2, TOUR_SCREEN.width),
        height: pct(rect.h + SPOT_PAD * 2, TOUR_SCREEN.height),
      }
    : undefined;

  return (
    <div className="phone-tour-flat" role="img" aria-label={PHONE_LABEL}>
      <div className="phone-tour-flat__body">
        <div className="phone-tour-flat__screen">
          <img src={TOUR_SCREEN_URL} alt="" width={TOUR_SCREEN.width} height={TOUR_SCREEN.height} decoding="async" />
          <span className={`phone-tour-flat__spot${spot ? ' is-on' : ''}`} style={style} />
        </div>
      </div>
    </div>
  );
}

export function PhoneTour() {
  const sectionRef = useRef<HTMLElement>(null);
  const fillRefs = useRef<(HTMLElement | null)[]>([]);
  const [active, setActive] = useState(0); // 0 = overview, 1…n = steps
  const [use3d, setUse3d] = useState(true);
  // The 3D phone (its WebGL context, lighting and shaders) is built after the
  // hero's, so the two don't compete while the page loads.
  const [near, setNear] = useState(false);
  const [reduceMotion] = useState(
    () => typeof window !== 'undefined' && (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false),
  );

  useEffect(() => {
    const section = sectionRef.current;
    if (!section) return;
    let frame = 0;
    let shown = -1;
    const update = () => {
      frame = 0;
      const travel = Math.max(1, section.offsetHeight - window.innerHeight);
      const p = Math.min(1, Math.max(0, -section.getBoundingClientRect().top / travel));
      const q = p < OVERVIEW_SHARE ? -1 : Math.min(1, (p - OVERVIEW_SHARE) / (1 - OVERVIEW_SHARE - END_HOLD)) * STEPS.length;
      const index = q < 0 ? -1 : Math.min(STEPS.length - 1, Math.floor(q));
      // The fills follow the scroll every frame, written straight to the DOM;
      // React only renders when the step itself changes.
      fillRefs.current.forEach((fill, i) => {
        if (!fill) return;
        const amount = i < index ? 1 : i === index ? Math.min(1, q - index) : 0;
        fill.style.transform = `scaleX(${amount})`;
      });
      if (index + 1 !== shown) {
        shown = index + 1;
        setActive(shown);
      }
    };
    const schedule = () => {
      if (frame === 0) frame = requestAnimationFrame(update);
    };
    // Follow the scroll only while the section is on screen; one last update on
    // the way out leaves the progress at its start or end.
    let listening = false;
    const listen = (on: boolean) => {
      if (on === listening) return;
      listening = on;
      const method = on ? 'addEventListener' : 'removeEventListener';
      window[method]('scroll', schedule, { passive: true });
      window[method]('resize', schedule);
      schedule();
    };
    const onScreen = new IntersectionObserver(([entry]) => listen(entry.isIntersecting));
    onScreen.observe(section);
    // Build the 3D phone once the hero has settled, or right away if the
    // visitor gets close to the section first.
    const build = () => {
      setNear(true);
      approaching.disconnect();
      afterHero.cancel();
    };
    const approaching = new IntersectionObserver(([entry]) => entry.isIntersecting && build(), {
      rootMargin: '25% 0px',
    });
    approaching.observe(section);
    const afterHero = afterHeroSettles();
    void afterHero.promise.then(build);
    schedule();
    return () => {
      onScreen.disconnect();
      approaching.disconnect();
      afterHero.cancel();
      listen(false);
      if (frame !== 0) cancelAnimationFrame(frame);
    };
  }, []);

  const scrollToStep = (index: number) => {
    const section = sectionRef.current;
    if (!section) return;
    const travel = section.offsetHeight - window.innerHeight;
    const p = OVERVIEW_SHARE + ((index + 0.3) / STEPS.length) * (1 - OVERVIEW_SHARE - END_HOLD);
    const top = window.scrollY + section.getBoundingClientRect().top + p * travel;
    window.scrollTo({ top, behavior: reduceMotion ? 'auto' : 'smooth' });
  };

  const spot = active === 0 ? null : STEPS[active - 1].rect;

  return (
    <section className="phone-tour" id="story" ref={sectionRef} aria-labelledby="phone-tour-title">
      <div className="phone-tour__stage">
        <div className="phone-tour__copy">
          <h2 id="phone-tour-title">Your desktop agent, in your pocket.</h2>

          <div className="phone-tour__panel">
            <p className={`phone-tour__intro${active === 0 ? ' is-active' : ''}`}>
              The HELIX mobile app connects to HELIX on your Windows PC. Keep scrolling for a tour of the chat screen.
            </p>
            <ol className="phone-tour__steps">
              {STEPS.map((step, index) => (
                <li
                  key={step.title}
                  className={active === index + 1 ? 'is-active' : undefined}
                  aria-current={active === index + 1 ? 'step' : undefined}
                >
                  <h3>{step.title}</h3>
                  <p>{step.body}</p>
                </li>
              ))}
            </ol>
          </div>

          <div className="phone-tour__progress">
            <div className="phone-tour__segments" role="group" aria-label="Tour steps">
              {STEPS.map((step, index) => (
                <button
                  key={step.title}
                  type="button"
                  className={index === active - 1 ? 'is-current' : undefined}
                  aria-label={`Step ${index + 1} of ${STEPS.length}: ${step.title}`}
                  onClick={() => scrollToStep(index)}
                >
                  <i
                    ref={(node) => {
                      fillRefs.current[index] = node;
                    }}
                  />
                </button>
              ))}
            </div>
            <span className="phone-tour__count" aria-hidden="true">
              {active === 0 ? `${STEPS.length} steps` : `${active} / ${STEPS.length}`}
            </span>
          </div>
        </div>

        <div className="phone-tour__device">
          {!near ? null : use3d ? (
            <Suspense fallback={null}>
              <PhoneTour3D spot={spot} label={PHONE_LABEL} onUnavailable={() => setUse3d(false)} />
            </Suspense>
          ) : (
            <FlatPhone spot={spot} />
          )}
        </div>
      </div>
    </section>
  );
}

export default PhoneTour;
