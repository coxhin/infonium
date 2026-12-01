import {
  createContext,
  useContext,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { keepingPlace } from "./placekeeping";
import { useRememberedSideFolding } from "./remembered";
import { Sign } from "./sign";

// The column beside the reader folds to nothing and back in the wide layout. In one column it is a
// drawer, whose own folding is another matter (side.tsx).
export const SIDE_COLUMN_ID = "side-column";
export const SIDE_FOLD_CONTROL = ".side-fold";

// Until the reader chooses, the column is folded in a window narrower than this.
const ROOM_FOR_IT = matchMedia("(width >= 75rem)");

function onRoomChange(notify: () => void): () => void {
  ROOM_FOR_IT.addEventListener("change", notify);
  return () => ROOM_FOR_IT.removeEventListener("change", notify);
}

export type SideFold = {
  folded: boolean;
  // Folds the column or unfolds it, as the reader chose, which the browser remembers.
  toggle: () => void;
  // Unfolds it, as something in it was asked for; what the reader chose stays remembered.
  unfoldAsked: () => void;
};

const SideFoldContext = createContext<SideFold>({
  folded: false,
  toggle: () => {},
  unfoldAsked: () => {},
});

export function useSideFold(): SideFold {
  return useContext(SideFoldContext);
}

// Holds the folding for the app inside it, which is not drawn again when it changes but for what
// reads it. The reader's place is kept while the column folds and unfolds.
export function SideFoldProvider({ children }: { children: ReactNode }) {
  const [chosen, setChosen] = useRememberedSideFolding();
  const [asked, setAsked] = useState(false);
  const roomy = useSyncExternalStore(onRoomChange, () => ROOM_FOR_IT.matches);
  const folded = !asked && (chosen === undefined ? !roomy : chosen === "folded");
  const fold = useMemo<SideFold>(
    () => ({
      folded,
      toggle: () =>
        keepingPlace(() => {
          setAsked(false);
          setChosen(folded ? "unfolded" : "folded");
        }),
      unfoldAsked: () => folded && keepingPlace(() => setAsked(true)),
    }),
    [folded],
  );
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
      <Sign name="panel" />
    </button>
  );
}
