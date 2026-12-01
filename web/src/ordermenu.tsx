import { useRef, useState } from "react";
import { MenuItem, Popup, openingAt, type Opening } from "./menu";
import type { Order } from "./sidebarselection";
import { Sign } from "./signs";

const ORDER_NAMES: Record<Order, string> = { name: "按名称排列", new: "按新来源数排列" };
const TITLE = "分类和订阅的排列";

// The press that opens the menu of the orders folders and subscriptions can stand in, and the menu.
// The press says the order they stand in now; the menu, left by a choice or by a key, gives the
// keyboard back to it.
export function OrderMenu({
  order,
  onChoose,
}: {
  order: Order;
  onChoose: (order: Order) => void;
}) {
  const [opening, setOpening] = useState<Opening>();
  const opener = useRef<HTMLButtonElement>(null);
  const told = `${TITLE}：${ORDER_NAMES[order]}`;

  function leave(refocus: boolean) {
    setOpening(undefined);
    if (refocus) {
      opener.current?.focus({ preventScroll: true });
    }
  }

  return (
    <>
      <button
        ref={opener}
        className="icon"
        aria-label={told}
        aria-haspopup="menu"
        aria-expanded={opening !== undefined}
        title={told}
        onClick={(event) =>
          setOpening(opening === undefined ? openingAt(event.currentTarget) : undefined)
        }
      >
        <Sign of="sort" />
      </button>
      {opening !== undefined && (
        <Popup opening={opening} role="menu" label={TITLE} onLeave={leave}>
          <p className="menu-heading" aria-hidden="true">
            {TITLE}
          </p>
          {(Object.keys(ORDER_NAMES) as Order[]).map((each) => (
            <MenuItem
              key={each}
              checked={each === order}
              onChoose={() => {
                onChoose(each);
                leave(true);
              }}
            >
              {ORDER_NAMES[each]}
            </MenuItem>
          ))}
        </Popup>
      )}
    </>
  );
}
