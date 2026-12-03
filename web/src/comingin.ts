import {
  useCallback,
  useEffect,
  useInsertionEffect,
  useLayoutEffect,
  useRef,
  useState,
  type RefCallback,
  type RefObject,
} from "react";

// A motion that something runs once as it comes in: the class under which a stylesheet gives
// it, and the keyframes it runs, as tokens.css names them (rise for --arrive, appear for
// --appear, fade-in for --fade).
export type Motion = { className: string; keyframes: string };

// The motion under which a block's translation fades in, in the text and over a PDF's pages
// (translated.css, pagetranslation.css): the keyframes of --fade.
export const TRANSLATION_ARRIVING: Motion = { className: "arriving", keyframes: "fade-in" };

export type ComingIn = {
  // The class of each element that carries the motion, while the motion runs.
  className: string | undefined;
  // The ref of each element that carries the class.
  carrier: RefCallback<HTMLElement>;
  // Begins the motion on what is drawn now.
  begin: () => void;
};

// The stylesheets' animations that run, each under the element it runs on and under all that
// hold that element. To tell those of one element a browser may go through every animation of the
// document, as Chrome does, and a long text's translation is hundreds of elements that come in
// together: so the document is asked, once for all that begin in one drawing.
let running: Map<Node, CSSAnimation[]> | undefined;

function forgetRunning(): void {
  running = undefined;
}

function runningUnder(element: HTMLElement): CSSAnimation[] {
  if (running === undefined) {
    running = new Map();
    for (const animation of document.getAnimations()) {
      if (animation instanceof CSSAnimation && animation.effect instanceof KeyframeEffect) {
        for (let node: Node | null = animation.effect.target; node; node = node.parentNode) {
          const held = running.get(node);
          if (held === undefined) {
            running.set(node, [animation]);
          } else {
            held.push(animation);
          }
        }
      }
    }
    queueMicrotask(forgetRunning);
  }
  return running.get(element) ?? [];
}

// What comes in, as what has just been written or a translation that has just arrived, comes in
// with its motion once, as it is drawn on show: not when what came in before is drawn again, and
// not when it comes on show later, as it does each time its tab is chosen, the drawer is
// unfolded or its view is switched back to. Whether it is on show is told by the elements
// themselves, since what is not on show runs no motion: once the class is given, the motion
// follows the animations of its keyframes that run under what carries it, and those alone. The
// class is taken off at once if none runs, as when nothing of it is on show or less motion is
// asked for, and otherwise once each has finished or was cut short, as hiding what carries it
// cuts it. An animation's finished promise tells both ends; an event would not: Chrome sends no
// animationcancel for a motion cut short before its first frame, and with less motion asked for
// there is no motion to send one.
export function useComingIn(motion: Motion): ComingIn {
  // The motion under way, counted, so that the end of one that another followed ends neither.
  const [run, setRun] = useState<number>();
  const runs = useRef(0);
  const carriers = useRef(new Set<HTMLElement>());
  const carrier = useCallback((element: HTMLElement | null) => {
    if (element === null) {
      return undefined;
    }
    carriers.current.add(element);
    return () => {
      carriers.current.delete(element);
    };
  }, []);
  // Runs before the effect below of anything drawn with this: what ran in the drawing before,
  // which may be of the same task, is not what runs now.
  useInsertionEffect(forgetRunning, [run]);
  useLayoutEffect(() => {
    if (run === undefined) {
      return;
    }
    const end = () => setRun((current) => (current === run ? undefined : current));
    const followed = [...carriers.current]
      .flatMap(runningUnder)
      .filter((animation) => animation.animationName === motion.keyframes);
    if (followed.length === 0) {
      end();
      return;
    }
    void Promise.allSettled(followed.map((animation) => animation.finished)).then(end);
  }, [run]);
  return {
    className: run === undefined ? undefined : motion.className,
    carrier,
    begin: () => {
      runs.current += 1;
      setRun(runs.current);
    },
  };
}

// Whether the reader is watching a view, as a translation that comes into it asks: not while the
// view opens or comes back, as the effect runs only once that is drawn, nor while it is away.
export function useWatching(onShow: boolean): RefObject<boolean> {
  const watching = useRef(false);
  useEffect(() => {
    watching.current = onShow;
  }, [onShow]);
  return watching;
}
