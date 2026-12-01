import type { ReactNode } from "react";
import "./signs.css";

// A sign, drawn on a 16 by 16 grid in the colour of the words around it. Where those words, or
// the name of the press it stands on, say what it stands for, it is not heard; where it stands
// alone, it is heard by the name it is given.
export function Drawing({ heardAs, children }: { heardAs?: string; children: ReactNode }) {
  return (
    <svg
      className="sign"
      viewBox="0 0 16 16"
      aria-hidden={heardAs === undefined}
      role={heardAs === undefined ? undefined : "img"}
      aria-label={heardAs}
    >
      {children}
    </svg>
  );
}

// The signs of the sidebar and the list column, but for the media's (mediaicon.tsx): those of
// the presses, by what they act on.
const DRAWINGS = {
  list: <path d="M2.5 4h11M2.5 8h11M2.5 12h11" />,
  link: (
    <path d="M6.9 9.1a2.4 2.4 0 0 0 3.4 0l1.9-1.9a2.4 2.4 0 0 0-3.4-3.4l-.7.7M9.1 6.9a2.4 2.4 0 0 0-3.4 0L3.8 8.8a2.4 2.4 0 0 0 3.4 3.4l.7-.7" />
  ),
  sidebar: (
    <>
      <rect x="2.5" y="3.5" width="11" height="9" rx="1.5" />
      <path d="M6.25 3.5v9" />
    </>
  ),
  upload: <path d="M8 10V3M5.25 5.75 8 3l2.75 2.75M3 10.25v1.75a1.25 1.25 0 0 0 1.25 1.25h7.5A1.25 1.25 0 0 0 13 12v-1.75" />,
};

export function Sign({ of }: { of: keyof typeof DRAWINGS }) {
  return <Drawing>{DRAWINGS[of]}</Drawing>;
}
