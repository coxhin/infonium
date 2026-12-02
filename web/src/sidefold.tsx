import { createContext, useContext, useState, type ReactNode } from "react";
import { keepingStanding } from "./placekeeping";
import { useRememberedSideFolding } from "./remembered";
import { Sign } from "./signs";
import { isRoomBeside, useRoomBeside } from "./windowwidth";

// The column beside the reader folds to nothing and back in the wide layout. In one column it is a
// drawer, whose own folding is another matter (side.tsx).
export const SIDE_COLUMN_ID = "side-column";
export const SIDE_FOLD_CONTROL = ".side-fold";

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
  const fold: SideFold = {
    folded,
    toggle: () =>
      keepingStanding(() => {
        setAsked(false);
        setChosen(folded ? "unfolded" : "folded");
      }),
    unfoldAsked: () => folded && keepingStanding(() => setAsked(true)),
    stay: () => (chosen === undefined ? !isRoomBeside() : chosen === "folded") && setAsked(true),
  };
  return <SideFoldContext value={fold}>{children}</SideFoldContext>;
}

// The press in the reader's bar that folds the column and unfolds it.
export function SideFoldControl() {
  const { folded, toggle } = useSideFold();
  const name = folded ? "展开右栏" : "收起右栏";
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
