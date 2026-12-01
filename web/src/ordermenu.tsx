import { MenuItem, Popup, useToggled } from "./menu";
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
  const { control, opening, leave } = useToggled("left");
  const told = `${TITLE}：${ORDER_NAMES[order]}`;

  return (
    <>
      <button className="icon" aria-label={told} aria-haspopup="menu" title={told} {...control}>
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
