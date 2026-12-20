import {
  createContext,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { keepingStanding } from "./placekeeping";
import { useRememberedSideFolding } from "./remembered";
import { Sign } from "./signs";
import { isRoomBeside, useRoomBeside } from "./windowwidth";
import { useWords, type Words } from "./words";

// On a computer the folded column can be previewed over the reader (sidepreview.ts).
// In one column it is a drawer, whose own folding is another matter (side.tsx).
export const SIDE_COLUMN_ID = "side-column";
export const SIDE_FOLD_CONTROL = ".side-fold";
const UNFOLD: Words = { zh: "展开右栏", en: "Expand side column" };
const FOLD: Words = { zh: "收起右栏", en: "Collapse side column" };

export type SideFold = {
  folded: boolean;
  // Folds the column or unfolds it, as the reader chose, which the browser remembers.
  toggle: () => void;
  // Unfolds it, as something in it was asked for; what the reader chose stays remembered.
  unfoldAsked: () => void;
  // Keeps it unfolded at the width the window comes to, where that would fold it; what the reader
  // chose stays remembered.
  stay: () => void;
};

const SideFoldContext = createContext<SideFold>({
  folded: false,
  toggle: () => {},
  unfoldAsked: () => {},
  stay: () => {},
});

export function useSideFold(): SideFold {
  return useContext(SideFoldContext);
}

// Holds the folding for the app inside it, which is not drawn again when it changes but for what
// reads it. The reader's place is kept while the column folds and unfolds.
export function SideFoldProvider({ children }: { children: ReactNode }) {
  const [chosen, setChosen] = useRememberedSideFolding();
  const [asked, setAsked] = useState(false);
  const roomy = useRoomBeside();
  const folded = !asked && (chosen === undefined ? !roomy : chosen === "folded");
  // The folding last asked for, until the column has come to it: a change may wait for a kept
  // page to say where the reader stands, and a press meanwhile turns from what was asked, not
  // from what is drawn, so that two presses end where they began.
  const coming = useRef<boolean | undefined>(undefined);
  useLayoutEffect(() => {
    if (coming.current === folded) {
      coming.current = undefined;
    }
  });
  const comesTo = () => coming.current ?? folded;
  const fold: SideFold = {
    folded,
    toggle: () => {
      const folding = !comesTo();
      coming.current = folding;
      keepingStanding(() => {
        setAsked(false);
        setChosen(folding ? "folded" : "unfolded");
      });
    },
    unfoldAsked: () => {
      if (comesTo()) {
        coming.current = false;
        keepingStanding(() => setAsked(true));
      }
    },
    stay: () => (chosen === undefined ? !isRoomBeside() : chosen === "folded") && setAsked(true),
  };
  return <SideFoldContext value={fold}>{children}</SideFoldContext>;
}

// The press in the reader's bar that folds the column and unfolds it.
export function SideFoldControl() {
  const say = useWords();
  const { folded, toggle } = useSideFold();
  const name = say(folded ? UNFOLD : FOLD);
  return (
    <button
      className="side-fold icon"
      aria-label={name}
      aria-expanded={!folded}
      aria-controls={SIDE_COLUMN_ID}
      title={name}
      onClick={toggle}
    >
      <Sign of="panel" />
    </button>
  );
}
