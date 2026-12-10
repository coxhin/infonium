export const LEAST_ZOOM = 0.5;
export const MOST_ZOOM = 3;
export const NATURAL_ZOOM = 1;
export const PERCENT = 100;

function clamped(zoom: number): number {
  return Math.min(MOST_ZOOM, Math.max(LEAST_ZOOM, zoom));
}

export function boundedZoom(zoom: number): number {
  return Math.round(clamped(zoom) * PERCENT) / PERCENT;
}

export type ZoomPoint = Pick<MouseEvent, "clientX" | "clientY">;
export type ZoomBy = (factor: number, point: ZoomPoint, continuing: boolean) => void;

// Keep the unrounded zoom during a gesture so that even motions smaller than one percent add up.
export function applyingZoom(
  read: () => number,
  apply: (zoom: number, point: ZoomPoint) => void,
): ZoomBy {
  let last: { exact: number; shown: number } | undefined;
  return (factor, point, continuing) => {
    const current = read();
    const from = continuing && last?.shown === current ? last.exact : current;
    const exact = clamped(from * factor);
    const shown = boundedZoom(exact);
    last = { exact, shown };
    if (shown !== current) {
      apply(shown, point);
    }
  };
}

// Trackpad pinches can arrive as Ctrl-wheel turns. Small turns follow the fingers and a
// notch of a physical wheel is capped at roughly a fifth of the current zoom.
const PINCH_RATE = 0.01;
const LARGEST_TURN = 20;
const LINE_PIXELS = 16;
const GESTURE_GAP = 300;

type TouchPinch = ZoomPoint & { distance: number };
type WebKitGesture = MouseEvent & { scale: number };
type Input = "wheel" | "touch" | "gesture";
type ZoomInputs = "wheel" | "trackpad" | "all";

function touchPinch(event: TouchEvent, target: Node): TouchPinch | undefined {
  const [first, second] = Array.from(event.touches).filter(
    (touch) => touch.target instanceof Node && target.contains(touch.target),
  );
  if (first === undefined || second === undefined) {
    return undefined;
  }
  return {
    clientX: (first.clientX + second.clientX) / 2,
    clientY: (first.clientY + second.clientY) / 2,
    distance: Math.hypot(first.clientX - second.clientX, first.clientY - second.clientY),
  };
}

export function listenForZoom(
  target: HTMLElement | Document | Window,
  zoomBy: ZoomBy,
  inputs: ZoomInputs,
  accepts: (point: ZoomPoint) => boolean = () => true,
): () => void {
  const listening = new AbortController();
  const options = { capture: true, passive: false, signal: listening.signal };
  let prior: Input | undefined;
  let wheeledAt = -Infinity;
  let distance = 0;
  let webKitScale: number | undefined;
  let webKitUsesTouch = false;

  const zoom = (input: Input, factor: number, point: ZoomPoint) => {
    zoomBy(factor, point, prior === input);
    prior = input;
  };
  const wheeled = (input: Event) => {
    const event = input as WheelEvent;
    if (!event.ctrlKey || !accepts(event)) {
      return;
    }
    event.preventDefault();
    if (distance > 0 || webKitScale !== undefined) {
      return;
    }
    const pixels =
      event.deltaMode === WheelEvent.DOM_DELTA_LINE ? event.deltaY * LINE_PIXELS : event.deltaY;
    const turn = Math.min(LARGEST_TURN, Math.max(-LARGEST_TURN, pixels));
    if (event.timeStamp - wheeledAt > GESTURE_GAP) {
      prior = undefined;
    }
    wheeledAt = event.timeStamp;
    zoom("wheel", Math.exp(-turn * PINCH_RATE), event);
  };
  target.addEventListener("wheel", wheeled, options);

  if (inputs === "all" && target instanceof Node) {
    const resetTouch = () => {
      distance = 0;
      if (prior === "touch") {
        prior = undefined;
      }
    };
    const touched = (input: Event) => {
      const event = input as TouchEvent;
      const pinch = touchPinch(event, target);
      if (pinch === undefined) {
        resetTouch();
        return;
      }
      event.preventDefault();
      webKitUsesTouch = true;
      if (distance > 0 && pinch.distance > 0) {
        zoom("touch", pinch.distance / distance, pinch);
      }
      distance = pinch.distance;
    };
    target.addEventListener(
      "touchstart",
      (event) => {
        resetTouch();
        touched(event);
      },
      options,
    );
    target.addEventListener("touchmove", touched, options);
    target.addEventListener("touchend", resetTouch, options);
    target.addEventListener("touchcancel", resetTouch, options);
  }

  if (inputs !== "wheel") {
    // Safari has separate gesture events. When both are sent, use the touch coordinates.
    const gestureStarted = (event: Event) => {
      if (accepts(event as WebKitGesture)) {
        event.preventDefault();
        webKitUsesTouch = distance > 0;
        webKitScale = 1;
        prior = undefined;
      }
    };
    const gestureChanged = (event: Event) => {
      if (webKitScale === undefined) {
        return;
      }
      event.preventDefault();
      const gesture = event as WebKitGesture;
      if (!webKitUsesTouch && Number.isFinite(gesture.scale) && gesture.scale > 0) {
        zoom("gesture", gesture.scale / webKitScale, gesture);
        webKitScale = gesture.scale;
      }
    };
    const gestureEnded = (event: Event) => {
      if (webKitScale !== undefined) {
        event.preventDefault();
        webKitScale = undefined;
      }
    };
    target.addEventListener("gesturestart", gestureStarted, options);
    target.addEventListener("gesturechange", gestureChanged, options);
    target.addEventListener("gestureend", gestureEnded, options);
  }

  return () => listening.abort();
}
