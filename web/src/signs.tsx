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

// The signs of the app, but for the media's (mediaicon.tsx): those of the presses, by what they act
// on or do, and those of the sidebar's rows, by what they are.
const DRAWINGS = {
  // What adds: a new note, an import, a subscription.
  add: <path d="M8 2.75v10.5M2.75 8h10.5" />,
  again: <path d="M12.6 8a4.6 4.6 0 1 1-1.36-3.25M12.6 3v2.8H9.8" />,
  all: <path d="M4.5 2.5h6.75a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4.5zM7 5.75h2.75M7 8.25h2.75" />,
  // The way back to the layer above, on the phone.
  back: <path d="M10 3 5 8l5 5" />,
  // 归档: a box with its lid.
  archive: (
    <path d="M2.75 3.25h10.5v2.5H2.75zM3.75 5.75v6a1 1 0 0 0 1 1h6.5a1 1 0 0 0 1-1v-6M6.5 8.25h3" />
  ),
  // 稍后读: a bookmark.
  later: <path d="M4.75 2.75h6.5v10.5L8 10.75l-3.25 2.5z" />,
  // 回收站: a bin.
  trash: (
    <path d="M2.75 4.25h10.5M6.25 4.25v-1.5h3.5v1.5M4 4.25l.65 8.1a1 1 0 0 0 1 .9h4.7a1 1 0 0 0 1-.9l.65-8.1M6.75 6.75v4M9.25 6.75v4" />
  ),
  close: <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />,
  folder: (
    <path d="M2.5 5a1.25 1.25 0 0 1 1.25-1.25H6l1.25 1.5h5A1.25 1.25 0 0 1 13.5 6.5v5a1.25 1.25 0 0 1-1.25 1.25h-8.5A1.25 1.25 0 0 1 2.5 11.5z" />
  ),
  link: (
    <path d="M6.9 9.1a2.4 2.4 0 0 0 3.4 0l1.9-1.9a2.4 2.4 0 0 0-3.4-3.4l-.7.7M9.1 6.9a2.4 2.4 0 0 0-3.4 0L3.8 8.8a2.4 2.4 0 0 0 3.4 3.4l.7-.7" />
  ),
  new: (
    <path d="M2.5 9l1.75-5.25h7.5L13.5 9v2.75A1.25 1.25 0 0 1 12.25 13h-8.5a1.25 1.25 0 0 1-1.25-1.25zM2.5 9h3.25l.75 1.5h3l.75-1.5h3.25" />
  ),
  // The notes space: a page with a pen.
  notes: (
    <path d="M9.5 2.75h-5a1.25 1.25 0 0 0-1.25 1.25v8a1.25 1.25 0 0 0 1.25 1.25h7a1.25 1.25 0 0 0 1.25-1.25v-4.5M11.9 2.6a1.1 1.1 0 0 1 1.5 1.5L8.5 9 6.75 9.25 7 7.5z" />
  ),
  // The way into what a row of the phone's first layer leads to.
  onward: <path d="M6.25 3.75 10.5 8l-4.25 4.25" />,
  pin: <path d="M5 2.5h6M6 2.5v4l-2 2V10h8V8.5l-2-2v-4M8 10v3.5" />,
  panel: (
    <>
      <rect x="2.5" y="3.5" width="11" height="9" rx="1.5" />
      <path d="M9.75 3.5v9" />
    </>
  ),
  // The reading space: an open book.
  read: (
    <path d="M2.5 3.75h3.5a2 2 0 0 1 2 2v7a1.5 1.5 0 0 0-1.5-1.5h-4zM13.5 3.75H10a2 2 0 0 0-2 2v7a1.5 1.5 0 0 1 1.5-1.5h4z" />
  ),
  search: (
    <>
      <circle cx="7" cy="7" r="4.25" />
      <path d="M10.25 10.25 13.5 13.5" />
    </>
  ),
  sidebar: (
    <>
      <rect x="2.5" y="3.5" width="11" height="9" rx="1.5" />
      <path d="M6.25 3.5v9" />
    </>
  ),
  settings: (
    <>
      <path d="M6.73 3.84 7 2.34a5.75 5.75 0 0 1 2 0l.27 1.5a4.35 4.35 0 0 1 1.7.98l1.43-.52a5.75 5.75 0 0 1 1 1.73l-1.16.99a4.35 4.35 0 0 1 0 1.96l1.16.99a5.75 5.75 0 0 1-1 1.73l-1.43-.52a4.35 4.35 0 0 1-1.7.98L9 13.66a5.75 5.75 0 0 1-2 0l-.27-1.5a4.35 4.35 0 0 1-1.7-.98l-1.43.52a5.75 5.75 0 0 1-1-1.73l1.16-.99a4.35 4.35 0 0 1 0-1.96L2.6 6.03a5.75 5.75 0 0 1 1-1.73l1.43.52a4.35 4.35 0 0 1 1.7-.98z" />
      <circle cx="8" cy="8" r="2" />
    </>
  ),
  sort: <path d="M3 4.75h10M5 8h6M7 11.25h2" />,
  subscription: (
    <>
      <path d="M3.5 7.5a5 5 0 0 1 5 5M3.5 3.5a9 9 0 0 1 9 9" />
      <circle cx="4.25" cy="11.75" r=".5" />
    </>
  ),
  unfiled: <path d="M3 4.5h10M3 8h10M3 11.5h5.5" />,
  upload: (
    <path d="M8 10V3M5.25 5.75 8 3l2.75 2.75M3 10.25v1.75a1.25 1.25 0 0 0 1.25 1.25h7.5A1.25 1.25 0 0 0 13 12v-1.75" />
  ),
};

export function Sign({ of }: { of: keyof typeof DRAWINGS }) {
  return <Drawing>{DRAWINGS[of]}</Drawing>;
}

// That a press opens something under itself, said after the press's words.
export function Chevron() {
  return (
    <svg className="sign chevron" viewBox="0 0 16 16" aria-hidden="true">
      <path d="M4.5 6.25 8 9.75l3.5-3.5" />
    </svg>
  );
}
