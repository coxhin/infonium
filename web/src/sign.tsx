import type { ReactNode } from "react";
import "./sign.css";

// The signs on presses of the reader and the column beside it, drawn on a 20 by 20 grid: that a
// press opens something under it, that it does something again, that it adds.
type SignName = "chevron" | "again" | "plus";

const DRAWINGS: Record<SignName, ReactNode> = {
  chevron: <path d="m5.75 8 4.25 4.25L14.25 8" />,
  again: <path d="M15.75 10a5.75 5.75 0 1 1-1.7-4.07M15.75 3.75v3.5h-3.5" />,
  plus: <path d="M10 4.5v11M4.5 10h11" />,
};

// A sign stands beside words, or on a press that has a name, so it is not heard.
export function Sign({ name }: { name: SignName }) {
  return (
    <svg className={`sign sign-${name}`} viewBox="0 0 20 20" aria-hidden="true">
      {DRAWINGS[name]}
    </svg>
  );
}
