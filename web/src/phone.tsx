import {
  createContext,
  useContext,
  useId,
  useLayoutEffect,
  useRef,
  type MouseEvent,
  type ReactNode,
} from "react";
import { SETTINGS_PAGE } from "./commonwords";
import { READ_LINK, SETTINGS_LINK, type Space } from "./links";
import { InSight } from "./menu";
import { Sign } from "./signs";
import type { Page } from "./spaces";
import { SPACE_NAMES, SpaceMarks, spaceHeardAs, type SpaceStatus } from "./spaceswitch";
import { hashNow, replaceAddress, takenFrom, unaddressedNow } from "./stepping";
import { useWords, type Words } from "./words";
import "./phone.css";

// The phone's frame, the layout of every window up to 64rem wide: four tabs at the foot, 阅读, 笔记,
// 订阅 and 设置, and in each tab its layers, one on show at a time. The first layer of a tab is what
// a computer's sidebar holds, under the tab's name as a big title, with ＋ beside it where the tab
// adds anything; the second a list; the third one item, note, subscription or group of settings.
// Each layer has its address, and each step inward one step of the tab's history: the second and
// the third layer have at their head ‹ and the name of the layer above, where ‹ leads, by going back
// where that is the step before. A layer without an address of its own, as the reading tab's
// import, is a step of its own at the address it was taken from (stepping.ts).

// A layer of a tab: its first, second or third, or the reading tab's import, a layer of its own above
// the first.
export type Layer = 1 | 2 | 3 | "add";

// Where ‹ leads: the link of the layer above and its name.
export type Above = { link: string; name: string };

// What the panes drawn in a tab are told on the phone: the layer on show, and where ‹ leads from the
// second layer and from a layer of its own, the tab's first, and from the third, the list under it.
export type PhoneLayers = { layer: Layer; home: Above; list: Above };

const TABS: readonly Page[] = ["read", "notes", "subscriptions", "settings"];
const TAB_SIGNS = {
  read: "read",
  notes: "notes",
  subscriptions: "subscription",
  settings: "settings",
} as const;
// The address of each tab's first layer.
export const HOME_LINKS: Readonly<Record<Page, string>> = {
  read: READ_LINK,
  notes: "#/notes",
  subscriptions: "#/subscriptions",
  settings: SETTINGS_LINK,
};
const TAB_BAR: Words = { zh: "标签", en: "Tabs" };
// The name ‹ is heard by: where it leads.
const BACK_TO: Words<(name: string) => string> = {
  zh: (name) => `返回“${name}”`,
  en: (name) => `Back to ${name}`,
};
// The height of the tab bar, with the room it leaves under it for the home indicator, while it is
// on show, and 0px while it is not, set on the document's root for what stands above it, as the
// sheet beside an item does.
const TABS_HEIGHT = "--phone-tabs-height";

const LayersContext = createContext<PhoneLayers | undefined>(undefined);

export const PhoneLayersProvider = LayersContext.Provider;

// The layers of the tab a pane is drawn in, on the phone; none on a computer.
export function usePhoneLayers(): PhoneLayers | undefined {
  return useContext(LayersContext);
}

// A pane of a tab drawn at a layer, or at several: on the phone in sight only while one of them is
// on show, so that a popup opened in it, or a question asked in it, goes as another layer comes on
// show, as it goes with its space; on a computer as its space is.
export function LayerInSight({
  layer,
  children,
}: {
  layer: Layer | readonly Layer[];
  children: ReactNode;
}) {
  const layers = usePhoneLayers();
  const spaceInSight = useContext(InSight);
  const own =
    layers === undefined ||
    (typeof layer === "object" ? layer.includes(layers.layer) : layer === layers.layer);
  return <InSight value={spaceInSight && own}>{children}</InSight>;
}

// The name of a tab, as its first layer's title and the tab bar say it.
export function tabName(page: Page): Words {
  return page === "settings" ? SETTINGS_PAGE : SPACE_NAMES[page];
}

// Whether a press on a link is the plain one that follows it in the page, and not one that opens
// it elsewhere, as in a new tab.
export function followedHere(event: MouseEvent): boolean {
  return (
    event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
  );
}

// Goes to the layer above, by its link: back, where the step the window is at was taken from it, so
// that ‹ and Back agree; in place of a step that has no address of its own, which it closes; and
// else by a step of its own, as a link followed.
export function goUp(link: string): void {
  if (takenFrom() === link) {
    history.back();
  } else if (unaddressedNow() !== undefined) {
    replaceAddress(link);
  } else {
    location.hash = link;
  }
}

// ‹ and the name of the layer above, a link to it, heard as where it leads.
export function LayerBack({ to }: { to: keyof Omit<PhoneLayers, "layer"> }) {
  const say = useWords();
  const layers = usePhoneLayers();
  if (layers === undefined) {
    return null;
  }
  const above = layers[to];
  return (
    <a
      className="layer-back"
      href={above.link}
      aria-label={say(BACK_TO)(above.name)}
      onClick={(event) => {
        if (followedHere(event)) {
          event.preventDefault();
          goUp(above.link);
        }
      }}
    >
      <Sign of="back" />
      <span className="layer-back-name" dir="auto">
        {above.name}
      </span>
    </a>
  );
}

// The bar at the head of a layer on the phone: ‹ to the layer above, and at its right end the
// layer's own presses, if any; nothing on a computer.
export function LayerBar({
  to,
  children,
}: {
  to: keyof Omit<PhoneLayers, "layer">;
  children?: ReactNode;
}) {
  const layers = usePhoneLayers();
  if (layers === undefined) {
    return null;
  }
  return (
    <div className="layer-bar">
      <LayerBack to={to} />
      {children !== undefined && <div className="layer-presses">{children}</div>}
    </div>
  );
}

// What ＋ at the top of a first layer does, and the name it is heard by.
export type Adding = { name: Words; add: () => void };

// A tab's first layer: the tab's name as its big title, ＋ at its right where the tab adds anything,
// and under them what a computer's sidebar holds.
export function PhoneHome({
  page,
  adding,
  children,
}: {
  page: Page;
  adding?: Adding;
  children: ReactNode;
}) {
  const say = useWords();
  const titleId = useId();
  return (
    <section className="phone-home" aria-labelledby={titleId}>
      <div className="home-head">
        <h1 id={titleId} className="home-title" tabIndex={-1}>
          {say(tabName(page))}
        </h1>
        {adding !== undefined && (
          <button
            className="icon home-add"
            aria-label={say(adding.name)}
            title={say(adding.name)}
            onClick={adding.add}
          >
            <Sign of="add" />
          </button>
        )}
      </div>
      {children}
    </section>
  );
}

// The tab bar: a link to each tab where it stands, its sign over its name, the tab on show marked,
// with what the spaces tell, as the switch tells it: 阅读 its count of new items while another tab
// is on show, and 订阅 a red dot while a check failed, heard after the tab's name. The tab on show
// leads to its first layer; on that layer it scrolls it to its top. It stands at the window's foot,
// clear of the home indicator, and tells its height, with that room, to the document's root.
export function TabBar({
  shown,
  links,
  status,
}: {
  shown: Page;
  links: Readonly<Record<Page, string>>;
  status: SpaceStatus;
}) {
  const say = useWords();
  const bar = useRef<HTMLElement>(null);

  useLayoutEffect(() => {
    const root = document.documentElement.style;
    const measured = bar.current;
    if (measured === null) {
      return undefined;
    }
    const tell = () => root.setProperty(TABS_HEIGHT, `${measured.offsetHeight}px`);
    tell();
    const resized = new ResizeObserver(tell);
    resized.observe(measured);
    return () => {
      resized.disconnect();
      root.setProperty(TABS_HEIGHT, "0px");
    };
  }, []);

  return (
    <nav ref={bar} className="tab-bar" aria-label={say(TAB_BAR)}>
      {TABS.map((page) => {
        const current = page === shown;
        const link = current ? HOME_LINKS[page] : links[page];
        const space: Space | undefined = page === "settings" ? undefined : page;
        return (
          <a
            key={page}
            className="tab"
            href={link}
            aria-current={current ? "page" : undefined}
            aria-label={
              space === undefined ? undefined : spaceHeardAs(space, status, !current, say)
            }
            onClick={(event) => {
              if (!current || !followedHere(event)) {
                return;
              }
              // A layer without an address of its own is closed to the first layer, as ‹ closes
              // it, with no step of its own; the first layer itself is scrolled to its top.
              if (unaddressedNow() !== undefined) {
                event.preventDefault();
                goUp(link);
              } else if (hashNow() === link) {
                event.preventDefault();
                scrollTo({ top: 0 });
              }
            }}
          >
            <span className="tab-sign">
              <Sign of={TAB_SIGNS[page]} />
              {space !== undefined && <SpaceMarks space={space} status={status} counted={!current} />}
            </span>
            <span className="tab-name">{say(tabName(page))}</span>
          </a>
        );
      })}
    </nav>
  );
}

// How far the window was scrolled at each layer of each tab, with what the layer showed then, by
// its address: a layer shown again showing the same is scrolled back there, and one that shows
// something else stands at its top. It is noted as the window scrolls, for the layer on show then.
const scrolledAt = new Map<string, { shows: string; top: number }>();
let showing: { slot: string; shows: string } | undefined;

addEventListener(
  "scroll",
  () => {
    if (showing !== undefined) {
      scrolledAt.set(showing.slot, { shows: showing.shows, top: scrollY });
    }
  },
  { passive: true },
);

// What the reader does that ends a wait to scroll the window back: a move of the page of their own.
const OWN_MOVES = ["pointerdown", "keydown", "wheel", "touchmove"] as const;
// How long a layer drawn anew is waited for to grow tall enough to be scrolled back where it was.
const GROWTH_WAIT_MS = 3000;
// What ends the wait under way, if any.
let stopGrowthWait: (() => void) | undefined;

// Scrolls the window to a place it cannot reach yet, as a layer drawn anew is short until what it
// shows is drawn, once the page has grown to reach it, unless the reader moves the page first.
function scrollOnceGrown(top: number): () => void {
  const grown = new ResizeObserver(() => {
    if (document.documentElement.scrollHeight - innerHeight >= top) {
      stop();
      scrollTo({ top, behavior: "instant" });
    }
  });
  const timer = setTimeout(stop, GROWTH_WAIT_MS);
  function stop() {
    grown.disconnect();
    clearTimeout(timer);
    OWN_MOVES.forEach((move) => removeEventListener(move, stop, { capture: true }));
  }
  grown.observe(document.documentElement);
  OWN_MOVES.forEach((move) => addEventListener(move, stop, { capture: true, passive: true }));
  return stop;
}

// On the phone the window scrolls, and the app, not the browser, scrolls it as a layer comes on
// show, also by Back and Forward: back where the layer was left, where it shows what it showed
// then, and else to its top. A layer drawn anew, as an item gone back to, is scrolled back once
// it has grown tall enough. On a computer the panes scroll, and the browser restores nothing.
export function useLayerScrollKept(phone: boolean, page: Page, layer: Layer, shows: string): void {
  const slot = `${page}:${layer}`;
  useLayoutEffect(() => {
    history.scrollRestoration = phone ? "manual" : "auto";
    stopGrowthWait?.();
    stopGrowthWait = undefined;
    if (!phone) {
      showing = undefined;
      return;
    }
    const before = showing;
    showing = { slot, shows };
    if (before?.slot === slot && before.shows === shows) {
      return;
    }
    const kept = scrolledAt.get(slot);
    const top = kept?.shows === shows ? kept.top : 0;
    scrollTo({ top, behavior: "instant" });
    if (scrollY < top - 1) {
      stopGrowthWait = scrollOnceGrown(top);
    }
  }, [phone, slot, shows]);
}
