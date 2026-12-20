import { useWords, type Words } from "./words";
import "./pagepicker.css";

type PageGroup = {
  label: string;
  count: number;
  items: { title: string; address: string; selector: string }[];
};

const CHOOSE: Words = {
  zh: "点选列表或其中一篇文章，预览同类条目。",
  en: "Choose a list or one of its articles to preview matching items.",
};
const EMPTY: Words = {
  zh: "没有找到可点选的文章列表。请检查网址或手动填写规则。",
  en: "No article lists found. Check the address or enter a rule manually.",
};
const LIST: Words<(index: number, count: number) => string> = {
  zh: (index, count) => `列表 ${index} · ${count} 条`,
  en: (index, count) => `List ${index} · ${count} ${count === 1 ? "item" : "items"}`,
};

// The page never runs here. Its samples are text, including their addresses. Each
// button chooses the rule for the whole list, even when it names just one article.
export function PagePicker({
  groups,
  onPick,
  disabled,
  selected,
}: {
  groups: PageGroup[];
  onPick: (selector: string) => void;
  disabled?: boolean;
  selected?: string;
}) {
  const say = useWords();
  return (
    <div className="page-picker">
      <p>{say(groups.length ? CHOOSE : EMPTY)}</p>
      {groups.map(({ label, count, items }, index) => {
        const selector = items[0]?.selector;
        if (!selector) return null;
        const name = say(LIST)(index + 1, count);
        return (
          <div role="group" aria-label={name} key={selector}>
            <button
              type="button"
              aria-pressed={selected === selector}
              disabled={disabled}
              onClick={() => onPick(selector)}
            >
              {name}
              {label && <bdi>{label}</bdi>}
            </button>
            {items.map((item) => (
              <button
                key={item.address}
                type="button"
                disabled={disabled}
                onClick={() => onPick(item.selector)}
              >
                <bdi>{item.title}</bdi>
                <bdi dir="ltr">{item.address}</bdi>
              </button>
            ))}
          </div>
        );
      })}
    </div>
  );
}
