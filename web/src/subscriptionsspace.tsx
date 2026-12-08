import type { Folder, Subscription } from "./client";
import type { Placer } from "./folders";
import { subscriptionLink, type SubscriptionsScope } from "./links";
import type { Watched } from "./loading";
import { byName } from "./nameorder";
import type { Tally } from "./sidebarselection";
import type { SubscriptionsState } from "./spaces";
import { useWords, type Say, type Words } from "./words";
import "./subscriptionsspace.css";

// The subscriptions space, as the shell leaves it to be built: its scopes in the sidebar, and right
// of the sidebar the scope selected, the subscriptions as links, and the subscription the address
// opens. It stands in until the subscriptions space is built, and proves the shell's addresses,
// places and switch.

const SCOPE_NAMES: Record<Exclude<SubscriptionsScope["kind"], "folder">, Words> = {
  all: { zh: "全部订阅", en: "All subscriptions" },
  failed: { zh: "检查失败", en: "Check failed" },
  paused: { zh: "已暂停", en: "Paused" },
  unfiled: { zh: "未分类", en: "Unfiled" },
};
const BY_FOLDER: Words = { zh: "按分类", en: "By folder" };
const FOLDER: Words = { zh: "分类", en: "Folder" };
const SUBSCRIPTIONS_SCOPES: Words = { zh: "订阅的范围", en: "Scopes of subscriptions" };
const STAND_IN: Words = {
  zh: "订阅空间还在搭建。下面是全部订阅，还没有按范围筛选。",
  en: "The subscriptions space is still being built. Below are all the subscriptions, not yet narrowed to the scope.",
};
const OPEN_SUBSCRIPTION: Words<(subscriptionId: string) => string> = {
  zh: (subscriptionId) => `打开的订阅：${subscriptionId}`,
  en: (subscriptionId) => `Open subscription: ${subscriptionId}`,
};
const NOTHING_OPEN: Words = { zh: "没有打开的订阅。", en: "No subscription is open." };
const NO_SUBSCRIPTIONS: Words = { zh: "还没有订阅。", en: "There are no subscriptions yet." };
const SUBSCRIPTIONS_UNREAD: Words = {
  zh: "订阅没有读到：",
  en: "The subscriptions could not be read: ",
};

function sameScope(one: SubscriptionsScope, other: SubscriptionsScope): boolean {
  return (
    one.kind === other.kind &&
    (one.kind !== "folder" || other.kind !== "folder" || one.folderId === other.folderId)
  );
}

function foldersOf(folders: Watched<Folder[]>): Folder[] {
  return folders.loaded.state === "ready"
    ? [...folders.loaded.value].sort((one, other) => byName(one.name, other.name))
    : [];
}

function scopeName(scope: SubscriptionsScope, folders: Folder[], say: Say): string {
  return scope.kind === "folder"
    ? (folders.find((folder) => folder.id === scope.folderId)?.name ?? say(FOLDER))
    : say(SCOPE_NAMES[scope.kind]);
}

// One scope, as a row that selects it, marked while it is selected.
function ScopeRow({
  scope,
  name,
  state,
}: {
  scope: SubscriptionsScope;
  name: string;
  state: SubscriptionsState;
}) {
  return (
    <li>
      <button
        className="subscriptions-scope"
        aria-current={sameScope(scope, state.scope) ? "true" : undefined}
        onClick={() => state.select(scope)}
      >
        {name}
      </button>
    </li>
  );
}

// The subscriptions space's part of the sidebar: its scopes, each folder among them.
export function SubscriptionsNav({
  state,
  folders,
}: {
  // The space's place and how its scope is chosen.
  state: SubscriptionsState;
  // The library's subscriptions, read once above the spaces and polled there.
  subscriptions: Watched<Subscription[]>;
  // The library's folders, read once above the spaces.
  folders: Watched<Folder[]>;
}) {
  const say = useWords();
  return (
    <div className="subscriptions-nav" role="group" aria-label={say(SUBSCRIPTIONS_SCOPES)}>
      <ul>
        {(["all", "failed", "paused"] as const).map((kind) => (
          <ScopeRow key={kind} scope={{ kind }} name={say(SCOPE_NAMES[kind])} state={state} />
        ))}
      </ul>
      <h2>{say(BY_FOLDER)}</h2>
      <ul>
        {foldersOf(folders).map((folder) => (
          <ScopeRow
            key={folder.id}
            scope={{ kind: "folder", folderId: folder.id }}
            name={folder.name}
            state={state}
          />
        ))}
        <ScopeRow scope={{ kind: "unfiled" }} name={say(SCOPE_NAMES.unfiled)} state={state} />
      </ul>
    </div>
  );
}

// Everything of the subscriptions space right of the sidebar: the scope selected, the
// subscriptions as links that open their panels, and the subscription the address opens.
export function SubscriptionsSpace({
  state,
  subscriptions,
  folders,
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
}) {
  const say = useWords();
  const { loaded } = subscriptions;
  return (
    <section className="subscriptions-space">
      <h2>{scopeName(state.scope, foldersOf(folders), say)}</h2>
      <p className="status">{say(STAND_IN)}</p>
      <p>
        {state.open === undefined ? say(NOTHING_OPEN) : say(OPEN_SUBSCRIPTION)(state.open)}
      </p>
      {loaded.state === "failed" && (
        <p className="status failed">
          {say(SUBSCRIPTIONS_UNREAD)}
          {loaded.reason}
        </p>
      )}
      {loaded.state === "ready" &&
        (loaded.value.length === 0 ? (
          <p className="status">{say(NO_SUBSCRIPTIONS)}</p>
        ) : (
          <ul>
            {[...loaded.value]
              .sort((one, other) => byName(one.title, other.title))
              .map((subscription) => (
                <li key={subscription.id}>
                  <a
                    href={subscriptionLink(subscription.id)}
                    aria-current={subscription.id === state.open ? "page" : undefined}
                  >
                    {subscription.title}
                  </a>
                </li>
              ))}
          </ul>
        ))}
    </section>
  );
}
