import { SPACES, type Space } from "./links";
import { useWords, type Words } from "./words";
import "./spaceswitch.css";

// The spaces as the switch names them. A part is a third of the sidebar, 54 pixels for its words,
// and keeps room for what its space tells beside its name, a count or a dot: the English names
// are short for it, as "Reading" and "Subscriptions" are 50 and 82 pixels long.
export const SPACE_NAMES: Record<Space, Words> = {
  read: { zh: "阅读", en: "Read" },
  notes: { zh: "笔记", en: "Notes" },
  subscriptions: { zh: "订阅", en: "Feeds" },
};
const SPACES_NAME: Words = { zh: "空间", en: "Spaces" };

// The switch at the top of the sidebar: a link to each space, where it was last, the space on show
// marked as the page on show is. Each part keeps room beside its name for what the space tells
// while another is on show.
export function SpaceSwitch({
  shown,
  links,
}: {
  shown: Space;
  links: Readonly<Record<Space, string>>;
}) {
  const say = useWords();
  return (
    <nav className="space-switch seg" aria-label={say(SPACES_NAME)}>
      {SPACES.map((space) => (
        <a key={space} href={links[space]} aria-current={space === shown ? "page" : undefined}>
          {say(SPACE_NAMES[space])}
        </a>
      ))}
    </nav>
  );
}
