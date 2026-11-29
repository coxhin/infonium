import { useCallback, useLayoutEffect, useRef, useState, type RefCallback } from "react";

// A motion that comes in with what has just been written: the class under which a stylesheet
// gives it, and the keyframes it runs, as tokens.css names them.
export type Motion = { className: string; keyframes: string };

export type Appearing = {
  // The class of each element that carries the motion, while the motion runs.
  className: string | undefined;
  // The ref of each element that carries the class.
  carrier: RefCallback<HTMLElement>;
  // Begins the motion on what is drawn now.
  begin: () => void;
};

// What has just been written comes in with its motion once, as it is drawn on show: not when
// what was written before is drawn, and not when it comes on show later, as it does each time
// its tab is chosen or the drawer is unfolded. Whether it is on show is told by the elements
// themselves, since what is not on show runs no motion: once the class is given, the motion
// follows the animations of its keyframes that run under what carries it, and those alone. The
// class is taken off at once if none runs, as when nothing of it is on show or less motion is
// asked for, and otherwise once each has finished or was cut short, as hiding what carries it
// cuts it. An animation's finished promise tells both ends; Chrome sends no animationcancel for
// a motion cut short before its first frame.
export function useAppearing(motion: Motion): Appearing {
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
  useLayoutEffect(() => {
    if (run === undefined) {
      return;
    }
    const end = () => setRun((current) => (current === run ? undefined : current));
    const running = [...carriers.current].flatMap((element) =>
      element
        .getAnimations({ subtree: true })
        .filter(
          (animation) =>
            animation instanceof CSSAnimation && animation.animationName === motion.keyframes,
        ),
    );
    if (running.length === 0) {
      end();
      return;
    }
    void Promise.allSettled(running.map((animation) => animation.finished)).then(end);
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
