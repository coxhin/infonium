import { MenuItem, Popup, useToggled } from "./menu";
import type { Order } from "./sidebarselection";
import { Sign } from "./signs";
import { useWords, type Words } from "./words";

const ORDER_NAMES: Record<Order, Words> = {
  name: { zh: "按名称排列", en: "By name" },
  new: { zh: "按新来源数排列", en: "By number of new items" },
};
const TITLE: Words = { zh: "分类和订阅的排列", en: "Order of folders and subscriptions" };
// The press as it says the order chosen.
const TOLD: Words<(title: string, order: string) => string> = {
  zh: (title, order) => `${title}：${order}`,
  en: (title, order) => `${title}: ${order}`,
};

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
  const say = useWords();
  const { control, opening, leave } = useToggled("left");
  const told = say(TOLD)(say(TITLE), say(ORDER_NAMES[order]));

  return (
    <>
      <button className="icon" aria-label={told} aria-haspopup="menu" title={told} {...control}>
        <Sign of="sort" />
      </button>
      {opening !== undefined && (
        <Popup opening={opening} role="menu" label={say(TITLE)} onLeave={leave}>
          <p className="menu-heading" aria-hidden="true">
            {say(TITLE)}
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
              {say(ORDER_NAMES[each])}
            </MenuItem>
          ))}
        </Popup>
      )}
    </>
  );
}
