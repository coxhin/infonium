import { useState } from "react";

// The class under which the numbers of what was just written appear (citing.css).
const APPEARING = "appearing";

// Whether what was just written comes in with a motion: by default, the numbers of a digest or
// an answer appear. It does once, when it is written while its place is on show; not when what
// was written before is drawn, nor when it is shown again, as it is each time its tab is
// chosen. The class is held from the drawing that shows what was written until its motion has
// ended, or until its place is hidden, which cuts the motion short.
export type Appearing = {
  className: string | undefined;
  begin: () => void;
  end: () => void;
};

export function useAppearing(className: string = APPEARING): Appearing {
  const [appearing, setAppearing] = useState(false);
  return {
    className: appearing ? className : undefined,
    begin: () => setAppearing(true),
    end: () => setAppearing(false),
  };
}
