import type { MouseEvent } from "react";
import "./rowmenu.css";

// A row's ⋯, in the sidebar's tree and in the list of items, which opens the row's menu.
export function RowMenu({
  label,
  title,
  tabIndex,
  open,
  onPress,
}: {
  label: string;
  title: string;
  tabIndex?: number;
  open: boolean;
  onPress: (event: MouseEvent<HTMLButtonElement>) => void;
}) {
  return (
    <button
      type="button"
      className="row-menu icon"
      tabIndex={tabIndex}
      aria-label={label}
      aria-haspopup="menu"
      aria-expanded={open}
      title={title}
      onClick={onPress}
    >
      <span aria-hidden="true">⋯</span>
    </button>
  );
}
