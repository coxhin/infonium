import { SPACES, type Space } from "./links";
import { NEW_ITEMS } from "./sidebarselection";
import { useWords, type Say, type Words } from "./words";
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
const CHECK_FAILED: Words = { zh: "有订阅检查失败", en: "a check failed" };
// What a space tells, as it is heard after the space's name.
const HEARD_AFTER: Words<(told: string) => string> = {
  zh: (told) => `，${told}`,
  en: (told) => `, ${told}`,
};
// The most a count beside a space's name shows; the sidebar of the reading space tells the whole.
const MOST_SHOWN = 99;

// What the spaces tell while another is on show: the count of new items, of the media the reading
// space's sidebar has chosen, and whether the last check of a subscription failed.
export type SpaceStatus = { fresh: number; failed: boolean };

// What a space tells, as it is heard after its name: the reading space its count of new items,
// where the count is shown, and the subscriptions space a check that failed.
function told(space: Space, status: SpaceStatus, counted: boolean, say: Say): string | undefined {
  if (space === "read" && counted && status.fresh > 0) {
    return say(NEW_ITEMS)(status.fresh);
  }
  return space === "subscriptions" && status.failed ? say(CHECK_FAILED) : undefined;
}

// A space's name, as it is heard with what it tells.
export function spaceHeardAs(
  space: Space,
  status: SpaceStatus,
  counted: boolean,
  say: Say,
): string {
  const beside = told(space, status, counted, say);
  return `${say(SPACE_NAMES[space])}${beside === undefined ? "" : say(HEARD_AFTER)(beside)}`;
}

// What a space tells, drawn beside its name or its sign, and not heard there: the count of new
// items on the reading space, where it is counted, and a red dot on the subscriptions space while a
// check failed.
export function SpaceMarks({
  space,
  status,
  counted,
}: {
  space: Space;
  status: SpaceStatus;
  counted: boolean;
}) {
  if (space === "read" && counted && status.fresh > 0) {
    return (
      <span className="space-count" aria-hidden="true">
        {status.fresh > MOST_SHOWN ? `${MOST_SHOWN}+` : status.fresh}
      </span>
    );
  }
  return space === "subscriptions" && status.failed ? (
    <span className="space-dot" aria-hidden="true" />
  ) : null;
}

// The switch at the top of the sidebar: a link to each space, where it was last, the space on show
// marked as the page on show is. Beside the names stands what the spaces tell: the reading space
// its count of new items while another space is on show, where its sidebar does not show it, and
// the subscriptions space a red dot while the last check of one of them failed. A part that tells
// something is named with it, as one phrase, which its words and marks, laid out apart, would not
// be heard as.
export function SpaceSwitch({
  shown,
  links,
  status,
}: {
  shown: Space;
  links: Readonly<Record<Space, string>>;
  status: SpaceStatus;
}) {
  const say = useWords();
  const counted = shown !== "read";
  return (
    <nav className="space-switch seg" aria-label={say(SPACES_NAME)}>
      {SPACES.map((space) => (
        <a
          key={space}
          href={links[space]}
          aria-current={space === shown ? "page" : undefined}
          aria-label={
            told(space, status, counted, say) === undefined
              ? undefined
              : spaceHeardAs(space, status, counted, say)
          }
        >
          {say(SPACE_NAMES[space])}
          <SpaceMarks space={space} status={status} counted={counted} />
        </a>
      ))}
    </nav>
  );
}
