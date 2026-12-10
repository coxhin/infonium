import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { requestReason, type Folder, type Subscription } from "./client";
import { CANCEL, RETRY } from "./commonwords";
import type { Placer } from "./folders";
import { Interruption } from "./interruption";
import { keyboardIsNowhere, useKeyboardHolder } from "./keyboarding";
import { addressLink, type SubscriptionsScope } from "./links";
import type { Watched } from "./loading";
import { Opml } from "./opml";
import { LayerBar, LayerInSight, PhoneHome, goUp, usePhoneLayers } from "./phone";
import type { Order, Tally } from "./sidebarselection";
import { Sign } from "./signs";
import { moveSpace, subscriptionsListAddress, type SubscriptionsState } from "./spaces";
import { stepInto, useUnaddressed } from "./stepping";
import { SubscriptionBatch, type Said } from "./subscriptionbatch";
import { withSubscription } from "./subscriptionlist";
import { AddingPanel, SubscriptionPanel } from "./subscriptionpanel";
import { SelectBar, SubscriptionRows } from "./subscriptionrows";
import { SubscribingHint } from "./subscriptions";
import { arranged, holds, matches, sameScope, scopeKey } from "./subscriptionscope";
import { SubscriptionTable } from "./subscriptiontable";
import { useNow } from "./when";
import { useWords, type Say, type Words } from "./words";
import "./heard.css";
import "./subscriptionsspace.css";

// The subscriptions space: its scopes in the sidebar; right of the sidebar the subscriptions of
// the scope selected as a table, with what is done to several at once, and beside it the panel
// of the subscription the address opens, or the form that subscribes. On the phone the space is
// the subscriptions tab: its scopes are the first layer, under ＋, which opens the form that
// subscribes in a layer of its own; the subscriptions of a scope, a row each, the second, where
// 选择 chooses several to act on at once; the panel of one the third.

const SPACE_NAME: Words = { zh: "订阅", en: "Feeds" };
const SCOPE_NAMES: Record<Exclude<SubscriptionsScope["kind"], "folder">, Words> = {
  all: { zh: "全部订阅", en: "All subscriptions" },
  failed: { zh: "检查失败", en: "Check failed" },
  paused: { zh: "已暂停", en: "Paused" },
  unfiled: { zh: "未分类", en: "Unfiled" },
};
const BY_FOLDER: Words = { zh: "按分类", en: "By folder" };
const FOLDER: Words = { zh: "分类", en: "Folder" };
const SUBSCRIPTIONS_SCOPES: Words = { zh: "订阅的范围", en: "Scopes of subscriptions" };
// How many subscriptions a scope holds, as its row is heard.
const HELD_HEARD: Words<(count: number) => string> = {
  zh: (count) => `，${count} 个订阅`,
  en: (count) => (count === 1 ? ", 1 subscription" : `, ${count} subscriptions`),
};
// How many subscriptions the table shows, of how many the scope holds where the filter narrows it.
const SHOWN: Words<(shown: number, held: number) => string> = {
  zh: (shown, held) => (shown === held ? `${held} 个` : `${shown} / ${held} 个`),
  en: (shown, held) => (shown === held ? `${held}` : `${shown} of ${held}`),
};
const ADD: Words = { zh: "＋ 订阅", en: "＋ Subscribe" };
const SUBSCRIBE: Words = { zh: "订阅", en: "Subscribe" };
const SELECT: Words = { zh: "选择", en: "Select" };
const TICKED: Words<(count: number) => string> = {
  zh: (count) => `已选 ${count} 个`,
  en: (count) => `${count} selected`,
};
const TICK_ALL: Words = { zh: "全选", en: "Select all" };
const UNTICK_ALL: Words = { zh: "全不选", en: "Select none" };
const FILTER: Words = { zh: "筛选订阅…", en: "Filter subscriptions…" };
const FILTER_NAME: Words = {
  zh: "按名称或地址筛选订阅",
  en: "Filter subscriptions by name or address",
};
const TABLE_HINT: Words = {
  zh: "点一行打开它的设置：更新方式、分类。",
  en: "Open a row for its settings: how it updates, and its folder.",
};
const READING: Words = { zh: "正在读取订阅…", en: "Reading the subscriptions…" };
const SUBSCRIPTIONS_UNREAD: Words = {
  zh: "订阅没有读到：",
  en: "The subscriptions could not be read: ",
};
const FOLDERS_UNREAD: Words = { zh: "分类没有读到：", en: "The folders could not be read: " };
const NO_SUBSCRIPTIONS: Words = { zh: "还没有订阅。", en: "There are no subscriptions yet." };
const EMPTY_SCOPES: Record<Exclude<SubscriptionsScope["kind"], "all">, Words> = {
  failed: { zh: "没有检查失败的订阅。", en: "No subscription's last check failed." },
  paused: { zh: "没有暂停的订阅。", en: "No subscription is paused." },
  unfiled: { zh: "没有未分类的订阅。", en: "Every subscription is in a folder." },
  folder: {
    zh: "这个分类里没有订阅。可以在订阅的设置里把它移到这个分类。",
    en: "This folder holds no subscriptions. A subscription's settings move it here.",
  },
};
const NONE_MATCH: Words<(filter: string) => string> = {
  zh: (filter) => `没有名称或地址含“${filter}”的订阅。`,
  en: (filter) => `No subscription's name or address holds “${filter}”.`,
};
const UNPLACED: Words<(folder: string, reason: string) => string> = {
  zh: (folder, reason) => `已订阅，但没有放进分类“${folder}”：${reason}`,
  en: (folder, reason) => `Subscribed, but not put in the folder “${folder}”: ${reason}`,
};
const NONE: ReadonlySet<string> = new Set();

function listedOf<Value>(watched: Watched<Value[]>): Value[] {
  return watched.loaded.state === "ready" ? watched.loaded.value : [];
}

// The name of a scope, as the head of its subscriptions and the way back to them say it.
export function subscriptionsScopeName(
  scope: SubscriptionsScope,
  folders: Folder[],
  say: Say,
): string {
  return scope.kind === "folder"
    ? (folders.find((folder) => folder.id === scope.folderId)?.name ?? say(FOLDER))
    : say(SCOPE_NAMES[scope.kind]);
}

// The ids of the folders there are, by which a subscription in a folder that is gone is in none.
function useKnown(folders: Folder[]): ReadonlySet<string> {
  return useMemo(() => new Set(folders.map((folder) => folder.id)), [folders]);
}

// Whether the scope's subscriptions are told by the folders they are in, which are known once the
// folders are read: while they are first read, and while they cannot be read, such a scope waits
// for them, and tells nothing of the subscriptions it holds.
function waitsForFolders(scope: SubscriptionsScope, folders: Watched<Folder[]>): boolean {
  return folders.loaded.state !== "ready" && (scope.kind === "folder" || scope.kind === "unfiled");
}

// One scope, as a row that selects it, marked while it is selected, with how many subscriptions it
// holds once they are read. 检查失败 is in the colour of failures while it holds any. On the phone,
// the subscriptions tab's first layer, a row is a link to the scope's list, a layer further in.
function ScopeRow({
  scope,
  name,
  held,
  state,
}: {
  scope: SubscriptionsScope;
  name: string;
  held: number | undefined;
  state: SubscriptionsState;
}) {
  const say = useWords();
  const layers = usePhoneLayers();
  const failing = (scope.kind === "failed" && held !== undefined && held > 0) || undefined;
  const named = (
    <>
      <span className="scope-name" dir="auto">
        {name}
      </span>
      {held !== undefined && (
        <>
          <span className="scope-held" aria-hidden="true">
            {held}
          </span>
          <span className="heard">{say(HELD_HEARD)(held)}</span>
        </>
      )}
    </>
  );
  return (
    <li>
      {layers === undefined ? (
        <button
          className="subscriptions-scope"
          aria-current={sameScope(scope, state.scope) ? "true" : undefined}
          data-failing={failing}
          onClick={() => state.select(scope)}
        >
          {named}
        </button>
      ) : (
        <a
          className="subscriptions-scope"
          href={addressLink({ page: "subscriptions", place: { kind: "scope", scope } })}
          data-failing={failing}
        >
          {named}
          <Sign of="onward" />
        </a>
      )}
    </li>
  );
}

// The subscriptions space's part of the sidebar: 全部订阅, 检查失败 and 已暂停, then by folder each
// folder, in the order the reading space's sidebar stands them, and 未分类.
export function SubscriptionsNav({
  state,
  subscriptions,
  folders,
  tally,
  order,
}: {
  // The space's place and how its scope is chosen.
  state: SubscriptionsState;
  // The library's subscriptions, read once above the spaces and polled there.
  subscriptions: Watched<Subscription[]>;
  // The library's folders, read once above the spaces.
  folders: Watched<Folder[]>;
  // The counts of new items of each subscription and in each folder, by which the reading space's
  // sidebar orders them where it orders them by new items.
  tally: Tally;
  // How the reading space's sidebar orders folders and subscriptions.
  order: Order;
}) {
  const say = useWords();
  const listedFolders = listedOf(folders);
  const listed = listedOf(subscriptions);
  const known = useKnown(listedFolders);
  const orderedFolders = useMemo(
    () => arranged(listedFolders, listed, tally, order).folders,
    [listedFolders, listed, tally, order],
  );
  const read = subscriptions.loaded.state === "ready";
  const held = (scope: SubscriptionsScope) =>
    read && !waitsForFolders(scope, folders)
      ? listed.filter((subscription) => holds(scope, subscription, known)).length
      : undefined;
  return (
    <div className="subscriptions-nav" role="group" aria-label={say(SUBSCRIPTIONS_SCOPES)}>
      <ul>
        {(["all", "failed", "paused"] as const).map((kind) => (
          <ScopeRow
            key={kind}
            scope={{ kind }}
            name={say(SCOPE_NAMES[kind])}
            held={held({ kind })}
            state={state}
          />
        ))}
      </ul>
      <h2>{say(BY_FOLDER)}</h2>
      <ul>
        {orderedFolders.map((folder) => {
          const scope = { kind: "folder", folderId: folder.id } as const;
          return (
            <ScopeRow
              key={folder.id}
              scope={scope}
              name={folder.name}
              held={held(scope)}
              state={state}
            />
          );
        })}
        <ScopeRow
          scope={{ kind: "unfiled" }}
          name={say(SCOPE_NAMES.unfiled)}
          held={held({ kind: "unfiled" })}
          state={state}
        />
      </ul>
    </div>
  );
}

// Where the keyboard is in the space, for what takes it back where what held it went: a row of
// the table or of the phone's list, by its subscription, or the presses on those ticked.
function heldPartOf(element: Element): string | undefined {
  if (element.closest(".subscription-batch") !== null) {
    return "batch";
  }
  return element.closest<HTMLElement>("[data-subscription]")?.dataset.subscription;
}

// The link that opens a subscription's panel from its row, in the table or in the phone's list.
const ROW_OPENER = ":is(.col-name a, a.row-main)";

// Whether the keyboard is on the page itself, or was left in a space no longer on show.
function keyboardLeftBehind(): boolean {
  const held = document.activeElement;
  return held === null || held === document.body || held.closest("[inert]") !== null;
}

// Everything of the subscriptions space right of the sidebar. Over the table: the space's name and
// how many subscriptions it shows, ＋ 订阅, which opens the form that subscribes in the panel's
// place, and the filter; and, once rows are ticked, what is done to them, and what that did. The
// table shows the scope's subscriptions as the filter narrows it. A subscription the address opens
// has its panel beside the table, which a close press or Escape closes, the address going back to
// the scope's and the keyboard to the subscription's row; a subscription opened that the scope or
// the filter would hide shows the scope of all and no filter. A subscription made by the form is
// put in the folder selected, if one is, and its panel opens.
export function SubscriptionsSpace({
  state,
  subscriptions,
  folders,
  tally,
  placer,
  order,
  seen,
  left,
  onOpenItem,
  onChanged,
}: {
  // The space's place and how its scope is chosen.
  state: SubscriptionsState;
  // The library's subscriptions, read once above the spaces and polled there.
  subscriptions: Watched<Subscription[]>;
  // The library's folders, read once above the spaces.
  folders: Watched<Folder[]>;
  // The counts of new items of each subscription and in each folder, of the media the reading
  // space's sidebar has chosen.
  tally: Tally;
  // What moves subscriptions into and out of folders, and makes a folder.
  placer: Placer;
  // How the reading space's sidebar orders folders and subscriptions, which the table follows.
  order: Order;
  // The items told as seen from this page.
  seen: ReadonlySet<string>;
  // Tells that a subscription left, removed here or noticed gone.
  left: (subscriptionId: string) => void;
  // Selects a subscription in the reading space at one of its items, which a link opens there.
  onOpenItem: (subscriptionId: string, itemId: string) => void;
  // What the library holds has changed by a press here: the items are read again.
  onChanged: () => void;
}) {
  const say = useWords();
  const now = useNow();
  const listedFolders = listedOf(folders);
  const listed = listedOf(subscriptions);
  const known = useKnown(listedFolders);
  const all = useMemo(
    () => arranged(listedFolders, listed, tally, order).subscriptions,
    [listedFolders, listed, tally, order],
  );
  const [filter, setFilter] = useState("");
  const inScope = all.filter((subscription) => holds(state.scope, subscription, known));
  const shown = inScope.filter((subscription) => matches(subscription, filter));
  const scopeWaits = waitsForFolders(state.scope, folders);
  const scopeNow = scopeKey(state.scope);
  // The rows ticked, of the scope they were ticked in: another scope starts with none.
  const [ticks, setTicks] = useState({ scope: scopeNow, ids: NONE });
  const tickedIds = ticks.scope === scopeNow ? ticks.ids : NONE;
  const ticked = shown.filter((subscription) => tickedIds.has(subscription.id));
  const [said, setSaid] = useState<Said>();
  const [addingHere, setAdding] = useState(false);
  const layers = usePhoneLayers();
  const unaddressed = useUnaddressed();
  // The form that subscribes is open: beside the table, or on the phone at the step of its own
  // that ＋ took to it.
  const adding = layers === undefined ? addingHere : unaddressed === "subscribe";
  // On the phone, whether rows are being chosen, on the second layer, while it is on show.
  const [selecting, setSelecting] = useState(false);
  const choosing = selecting && state.shown && layers?.layer === 2;
  // 选择, and the first press of the head that stands in its place while rows are chosen: the
  // keyboard goes from one to the other as the choosing starts and ends by a press or a key.
  const selectPress = useRef<HTMLButtonElement>(null);
  const cancelPress = useRef<HTMLButtonElement>(null);
  const handedOver = useRef(false);
  // The address typed in the form that subscribes, kept while the form is closed.
  const typed = useState("");
  const [unplaced, setUnplaced] = useState<{ subscriptionId: string; text: string }>();
  const [again, setAgain] = useState<string>();
  const open = state.open;
  const opened = listed.find((subscription) => subscription.id === open);
  const panelShown = adding || open !== undefined;
  const root = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const spaceHeading = useRef<HTMLHeadingElement>(null);
  const headTick = useRef<HTMLInputElement>(null);
  const addPress = useRef<HTMLButtonElement>(null);
  const holder = useKeyboardHolder(root, heldPartOf);
  // Where the keyboard goes once the panel has closed: a row, or ＋ 订阅.
  const backTo = useRef<string>(undefined);
  // The subscription whose panel's head was given the keyboard as it opened.
  const headed = useRef<string>(undefined);
  const wasShown = useRef(state.shown);

  function changeTicks(change: (ids: ReadonlySet<string>) => ReadonlySet<string>) {
    setTicks((before) => ({
      scope: scopeNow,
      ids: change(before.scope === scopeNow ? before.ids : NONE),
    }));
  }

  function tick(subscriptionId: string) {
    changeTicks((ids) => {
      const next = new Set(ids);
      if (!next.delete(subscriptionId)) {
        next.add(subscriptionId);
      }
      return next;
    });
  }

  function tickAll(on: boolean) {
    changeTicks((ids) => {
      const next = new Set(ids);
      for (const subscription of shown) {
        if (on) {
          next.add(subscription.id);
        } else {
          next.delete(subscription.id);
        }
      }
      return next;
    });
  }

  function untick(subscriptionIds: string[]) {
    changeTicks((ids) => new Set([...ids].filter((id) => !subscriptionIds.includes(id))));
  }

  // Another scope starts with no row ticked and nothing said, and so does coming back to one.
  useEffect(() => {
    setSaid(undefined);
    setTicks({ scope: scopeNow, ids: NONE });
  }, [scopeNow]);

  // On the phone rows are chosen while the list is on show: leaving it, by ‹, back or another tab,
  // ends the choosing, and nothing stays ticked.
  useEffect(() => {
    if (selecting && !choosing) {
      setSelecting(false);
      setTicks({ scope: scopeNow, ids: NONE });
    }
  }, [choosing]);

  function startSelecting() {
    handedOver.current = true;
    setSelecting(true);
  }

  function endChoosing() {
    handedOver.current = true;
    setSelecting(false);
    setTicks({ scope: scopeNow, ids: NONE });
  }

  function stopSelecting() {
    endChoosing();
    setSaid(undefined);
  }

  // Started, the keyboard goes to the head's first press, 取消; ended by a press or a key, to 选择,
  // or where the list holds no subscription any more, to the list's heading.
  useLayoutEffect(() => {
    if (!handedOver.current) {
      return;
    }
    handedOver.current = false;
    (choosing ? cancelPress.current : (selectPress.current ?? spaceHeading.current))?.focus();
  }, [choosing]);

  // Escape ends the choosing, but in a popup, which it closes, and in the question asked before the
  // subscriptions chosen are removed, which it closes first.
  useEffect(() => {
    if (!choosing) {
      return undefined;
    }
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      const target = event.target;
      if (
        event.key !== "Escape" ||
        event.defaultPrevented ||
        (target instanceof Element && target.closest(".popup") !== null)
      ) {
        return;
      }
      event.preventDefault();
      stopSelecting();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [choosing]);

  // The choosing ends once the list holds no subscription to choose, as after every one chosen
  // was removed, resumed from the paused, or moved out of the folder listed; what was said of
  // that stays.
  const noneToChoose =
    subscriptions.loaded.state === "ready" && !scopeWaits && inScope.length === 0;
  useEffect(() => {
    if (choosing && noneToChoose) {
      endChoosing();
    }
  }, [choosing, noneToChoose]);

  // A subscription opened by its address leaves the form, and is shown in the table: the filter is
  // cleared where it would hide it.
  useEffect(() => {
    if (open === undefined) {
      return;
    }
    setAdding(false);
    if (opened !== undefined && state.shown && !matches(opened, filter)) {
      setFilter("");
    }
  }, [open, opened === undefined, state.shown]);

  // And 全部订阅 is chosen where the scope would hide it, which is told once the folders are read:
  // until then the scope stays, also in the browser.
  const foldersRead = folders.loaded.state === "ready";
  useEffect(() => {
    if (
      open !== undefined &&
      opened !== undefined &&
      state.shown &&
      foldersRead &&
      !holds(state.scope, opened, known)
    ) {
      state.select({ kind: "all" });
    }
  }, [open, opened === undefined, state.shown, foldersRead]);

  // The panel's head takes the keyboard as a subscription opens in it, and as the space comes on
  // show with the panel open where the keyboard was left in the space it came from, as by a jump
  // from the reading space; the keyboard goes back where it was asked to once the panel closes,
  // and the presses on those ticked, gone once none is, hand it to the tick in the table's head;
  // where the table is gone, as with the scope's last rows removed, it goes to the space's heading.
  useLayoutEffect(() => {
    const cameOnShow = state.shown && !wasShown.current;
    wasShown.current = state.shown;
    if (open === undefined) {
      headed.current = undefined;
    } else if (
      state.shown &&
      heading.current !== null &&
      (headed.current !== open || (cameOnShow && keyboardLeftBehind()))
    ) {
      headed.current = open;
      heading.current.focus({ preventScroll: true });
    }
    const back = backTo.current;
    if (back !== undefined && !panelShown) {
      backTo.current = undefined;
      const row = root.current?.querySelector<HTMLElement>(
        `[data-subscription="${CSS.escape(back)}"] ${ROW_OPENER}`,
      );
      (back === "add"
        ? addPress.current
        : (row ?? headTick.current ?? spaceHeading.current)
      )?.focus();
    }
    if (holder.current === "batch" && keyboardIsNowhere()) {
      (headTick.current ?? spaceHeading.current)?.focus();
    }
  });

  // The panel closes, the address going back to the scope's; the keyboard goes back to the row
  // of the subscription it showed, or to ＋ 订阅 from the form. On the phone it closes as ‹ does:
  // the window goes to the layer under it.
  function close() {
    backTo.current = open ?? "add";
    if (layers !== undefined) {
      goUp(adding ? layers.home.link : layers.list.link);
      return;
    }
    setAdding(false);
    if (open !== undefined) {
      moveSpace(subscriptionsListAddress(state.scope), "push");
    }
  }

  // A subscription removed leaves, and its panel, where it is open, closes at once, the address
  // going back to the scope's in place of the panel's.
  function leave(subscriptionId: string) {
    left(subscriptionId);
    if (open === subscriptionId) {
      moveSpace(subscriptionsListAddress(state.scope), "replace");
    }
  }

  // The subscription the panel showed is gone: it leaves, and the panel closes, the keyboard going
  // to the row that stood after it, or before it at the end.
  function gone(subscriptionId: string) {
    const at = shown.findIndex((subscription) => subscription.id === subscriptionId);
    const neighbour = shown[at + 1] ?? shown[at - 1];
    leave(subscriptionId);
    backTo.current = neighbour?.id ?? "";
  }

  // Escape closes the panel wherever the keyboard is in the window, while the space is on show, but
  // in a popup or the sidebar laid over the page, which Escape closes, in a question asked, which
  // it closes, and in the filter while it holds words, which it empties first.
  const closing = useRef(close);
  closing.current = close;
  useEffect(() => {
    if (!panelShown || !state.shown) {
      return undefined;
    }
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      const target = event.target;
      if (
        event.key !== "Escape" ||
        event.defaultPrevented ||
        (target instanceof Element && target.closest(".popup, .sidebar") !== null)
      ) {
        return;
      }
      event.preventDefault();
      closing.current();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [panelShown, state.shown]);

  // ＋ 订阅 opens the form; on the phone ＋ takes a step of its own to it.
  function startAdding() {
    setUnplaced(undefined);
    if (layers !== undefined) {
      stepInto("subscribe");
      return;
    }
    setAdding(true);
    if (open !== undefined) {
      moveSpace(subscriptionsListAddress(state.scope), "push");
    }
  }

  // A subscription made from the form is put in the folder selected, if one is, and then opens in
  // the panel, which says where putting it failed; one subscribed to already opens as it is, and
  // the panel says so. One answered after the window left for another space opens in the panel
  // kept for when this space is shown again, and the window stays where it is. On the phone, where
  // the form is opened from no list, it is put in none.
  function subscribed(subscription: Subscription) {
    const isAgain = listed.some((held) => held.id === subscription.id);
    const folderId =
      !isAgain && layers === undefined && state.scope.kind === "folder"
        ? state.scope.folderId
        : undefined;
    setUnplaced(undefined);

    function opening(made: Subscription) {
      subscriptions.answer((before) =>
        before.some((held) => held.id === made.id)
          ? withSubscription(before, made)
          : [made, ...before],
      );
      onChanged();
      setAgain(isAgain ? made.id : undefined);
      setAdding(false);
      moveSpace(
        { page: "subscriptions", place: { kind: "subscription", subscriptionId: made.id } },
        "push",
      );
    }

    if (folderId === undefined) {
      opening(subscription);
      return;
    }
    const name = listedFolders.find((folder) => folder.id === folderId)?.name ?? "";
    placer.place({ folder: folderId, subscriptions: [subscription.id], items: [] }).then(
      () => opening({ ...subscription, folder: folderId }),
      (error: unknown) => {
        opening(subscription);
        setUnplaced({
          subscriptionId: subscription.id,
          text: say(UNPLACED)(name, requestReason(error)),
        });
      },
    );
  }

  const answer = (subscription: Subscription) =>
    subscriptions.answer((before) => withSubscription(before, subscription));
  const { loaded } = subscriptions;

  const allTicked = shown.length > 0 && ticked.length === shown.length;
  const batch = (
    <SubscriptionBatch
      ticked={ticked}
      folders={foldersRead ? listedFolders : undefined}
      placer={placer}
      onAnswer={answer}
      onLeft={leave}
      onDone={untick}
      onSaid={setSaid}
    />
  );

  return (
    <section
      ref={root}
      className="subscriptions-space"
      aria-label={say(SPACE_NAME)}
      data-panel={panelShown ? "open" : undefined}
      data-selecting={choosing || undefined}
    >
      {layers !== undefined && (
        <LayerInSight layer={1}>
          <PhoneHome page="subscriptions" adding={{ name: SUBSCRIBE, add: startAdding }}>
            <SubscriptionsNav
              state={state}
              subscriptions={subscriptions}
              folders={folders}
              tally={tally}
              order={order}
            />
          </PhoneHome>
        </LayerInSight>
      )}
      <LayerInSight layer={2}>
        <div className="feeds-main">
          {choosing ? (
            <div className="layer-bar select-head">
              <button ref={cancelPress} className="quiet" onClick={stopSelecting}>
                {say(CANCEL)}
              </button>
              <span className="select-count">{say(TICKED)(ticked.length)}</span>
              <button
                className="quiet"
                aria-disabled={shown.length === 0}
                onClick={() => shown.length > 0 && tickAll(!allTicked)}
              >
                {say(allTicked ? UNTICK_ALL : TICK_ALL)}
              </button>
            </div>
          ) : (
            <LayerBar to="home">
              {inScope.length > 0 && (
                <button ref={selectPress} className="quiet" onClick={startSelecting}>
                  {say(SELECT)}
                </button>
              )}
            </LayerBar>
          )}
          <div className="feeds-head">
            <h2 ref={spaceHeading} tabIndex={-1}>
              {layers === undefined
                ? say(SPACE_NAME)
                : subscriptionsScopeName(state.scope, listedFolders, say)}
            </h2>
            {layers === undefined && state.scope.kind !== "all" && (
              <span className="feeds-scope" dir="auto">
                {subscriptionsScopeName(state.scope, listedFolders, say)}
              </span>
            )}
            {loaded.state === "ready" && !scopeWaits && (
              <span className="feeds-count">{say(SHOWN)(shown.length, inScope.length)}</span>
            )}
            {layers === undefined && (
              <button
                ref={addPress}
                className="primary feeds-add"
                aria-expanded={adding}
                onClick={startAdding}
              >
                {say(ADD)}
              </button>
            )}
          </div>
          <Opml
            held={listed}
            folders={listedFolders}
            ready={loaded.state === "ready" && foldersRead}
            changed={() => {
              subscriptions.readNow();
              folders.readNow();
              onChanged();
            }}
          />
          <div className="feeds-tools">
            {layers === undefined && ticked.length > 0 && batch}
            <input
              className="feeds-filter"
              type="search"
              placeholder={say(FILTER)}
              aria-label={say(FILTER_NAME)}
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Escape" && filter !== "") {
                  event.preventDefault();
                  setFilter("");
                }
              }}
            />
          </div>
          {/* Stays in the page while it says nothing, so that what it comes to say is read out. */}
          <p className="feeds-said status" role="status">
            {said !== undefined && !said.failed && said.text}
          </p>
          {said?.failed && (
            <p className="feeds-said status failed" role="alert">
              {said.text}
            </p>
          )}
          {(subscriptions.interrupted || folders.interrupted) && (
            <Interruption refusal={subscriptions.refusal ?? folders.refusal} />
          )}
          {(loaded.state === "loading" ||
            (loaded.state === "ready" && scopeWaits && folders.loaded.state === "loading")) && (
            <p className="status">{say(READING)}</p>
          )}
          {loaded.state === "failed" && (
            <p className="status failed">
              {say(SUBSCRIPTIONS_UNREAD)}
              {loaded.reason}
              <button onClick={subscriptions.readNow}>{say(RETRY)}</button>
            </p>
          )}
          {folders.loaded.state === "failed" && (
            <p className="status failed">
              {say(FOLDERS_UNREAD)}
              {folders.loaded.reason}
              <button onClick={folders.readNow}>{say(RETRY)}</button>
            </p>
          )}
          {loaded.state === "ready" &&
            !scopeWaits &&
            (listed.length === 0 ? (
              <>
                <p className="status">{say(NO_SUBSCRIPTIONS)}</p>
                <SubscribingHint />
              </>
            ) : inScope.length === 0 ? (
              <p className="status">
                {state.scope.kind === "all"
                  ? say(NO_SUBSCRIPTIONS)
                  : say(EMPTY_SCOPES[state.scope.kind])}
              </p>
            ) : (
              <>
                {layers === undefined ? (
                  <SubscriptionTable
                    shown={shown}
                    folders={foldersRead ? listedFolders : undefined}
                    ticked={tickedIds}
                    open={open}
                    now={now}
                    headTick={headTick}
                    onTick={tick}
                    onTickAll={tickAll}
                  />
                ) : (
                  <SubscriptionRows
                    shown={shown}
                    folders={foldersRead ? listedFolders : undefined}
                    ticked={tickedIds}
                    selecting={choosing}
                    now={now}
                    onTick={tick}
                  />
                )}
                {shown.length === 0 ? (
                  <p className="status">{say(NONE_MATCH)(filter.trim())}</p>
                ) : (
                  !panelShown &&
                  layers === undefined && <p className="feeds-hint">{say(TABLE_HINT)}</p>
                )}
              </>
            ))}
          {choosing && <SelectBar>{batch}</SelectBar>}
        </div>
      </LayerInSight>
      <LayerInSight layer={[3, "add"]}>
        {adding ? (
          <AddingPanel
            heading={heading}
            none={loaded.state === "ready" && listed.length === 0}
            kept={typed}
            onSubscribed={subscribed}
            onClose={close}
          />
        ) : (
          open !== undefined && (
            <SubscriptionPanel
              key={open}
              subscriptionId={open}
              listed={opened}
              folders={foldersRead ? listedFolders : undefined}
              placer={placer}
              seen={seen}
              resting={!state.shown}
              again={again === open}
              unplaced={unplaced?.subscriptionId === open ? unplaced.text : undefined}
              heading={heading}
              onAnswer={answer}
              onRead={(subscription) =>
                subscriptions.replace((before) => withSubscription(before, subscription))
              }
              onGone={() => gone(open)}
              onClose={close}
              onOpenItem={onOpenItem}
              onChanged={onChanged}
            />
          )
        )}
      </LayerInSight>
    </section>
  );
}
