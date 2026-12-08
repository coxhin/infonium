import type { Folder, Subscription } from "./client";
import type { SubscriptionsScope } from "./links";
import { grouped, type Order, type Tally } from "./sidebarselection";

// The scopes of the subscriptions space: which subscriptions each holds, how many, and in which
// order the space lists them.

// How a subscription stands, as its row in the table says it: a check under way, paused, its last
// check failed, or well. A paused one is paused whatever its last check came to, as it is checked
// only when asked.
export type Standing = "checking" | "paused" | "failed" | "fine";

export function standingOf(subscription: Subscription): Standing {
  if (subscription.poll.kind === "underway") {
    return "checking";
  }
  if (subscription.follows === "paused") {
    return "paused";
  }
  return subscription.poll.kind === "failed" ? "failed" : "fine";
}

// Whether a subscription's checks fail: its last check failed, or one runs again after checks
// that failed, so that it stays in 检查失败 while it is checked again. A paused one is in 已暂停.
export function isFailing(subscription: Subscription): boolean {
  const { poll } = subscription;
  return (
    subscription.follows !== "paused" &&
    (poll.kind === "failed" || (poll.kind === "underway" && poll.failures > 0))
  );
}

export function isPaused(subscription: Subscription): boolean {
  return subscription.follows === "paused";
}

// The folder a subscription is in, of those there are; none where it is in no folder, or in one
// that is gone.
function folderOf(subscription: Subscription, known: ReadonlySet<string>): string | null {
  return subscription.folder !== null && known.has(subscription.folder)
    ? subscription.folder
    : null;
}

export function holds(
  scope: SubscriptionsScope,
  subscription: Subscription,
  known: ReadonlySet<string>,
): boolean {
  switch (scope.kind) {
    case "all":
      return true;
    case "failed":
      return isFailing(subscription);
    case "paused":
      return isPaused(subscription);
    case "unfiled":
      return folderOf(subscription, known) === null;
    case "folder":
      return folderOf(subscription, known) === scope.folderId;
  }
}

export function sameScope(one: SubscriptionsScope, other: SubscriptionsScope): boolean {
  return (
    one.kind === other.kind &&
    (one.kind !== "folder" || other.kind !== "folder" || one.folderId === other.folderId)
  );
}

export function scopeKey(scope: SubscriptionsScope): string {
  return scope.kind === "folder" ? `folder:${scope.folderId}` : scope.kind;
}

// Every subscription and every folder, in the order the reading space's sidebar stands them: the
// folders in its order, each with its subscriptions, and then those in no folder. The space shows
// all of them, whatever media the reading space has chosen.
export type Arranged = {
  folders: Folder[];
  subscriptions: Subscription[];
};

const SHOWING_ALL = { folder: () => true, subscription: () => true };

export function arranged(
  folders: Folder[],
  subscriptions: Subscription[],
  tally: Tally,
  order: Order,
): Arranged {
  const { branches, unfiled } = grouped(folders, subscriptions, tally, order, SHOWING_ALL);
  return {
    folders: branches.map((branch) => branch.folder),
    subscriptions: [...branches.flatMap((branch) => branch.subscriptions), ...unfiled],
  };
}

// An address as the table shows it, without the scheme that every one has.
export function shownAddress(address: string): string {
  return address.replace(/^https?:\/\//i, "");
}

// Whether a subscription is among those a filter typed narrows the table to: its name, its
// address or its site's holds the words typed, in any case.
export function matches(subscription: Subscription, filter: string): boolean {
  const sought = filter.trim().toLocaleLowerCase();
  return (
    sought === "" ||
    [subscription.title, subscription.address, subscription.feed, subscription.site ?? ""].some(
      (text) => text.toLocaleLowerCase().includes(sought),
    )
  );
}
