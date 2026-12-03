import { memo, type DragEvent, type ReactNode } from "react";
import type { Folder, Subscription } from "./client";
import { endDrag, startDrag } from "./dragging";
import { FolderNameField, type NameDone } from "./foldername";
import { openingAt, openingOfContextMenu, type Opening } from "./menu";
import { RowMenu } from "./rowmenu";
import { FIXED_NAMES, NEW_ITEMS, keyOf } from "./sidebarselection";
import { Sign } from "./signs";
import { stateWord } from "./subscriptions";
import { useWords, type Say, type Words } from "./words";

// The rows of the sidebar's tree, each drawn again only when its own values change: the fixed
// entries, in the order they stand; a folder, with the subscriptions under it; a subscription.
export const FIXED = [{ kind: "all" }, { kind: "new" }, { kind: "unfiled" }] as const;
// The ids of the subscriptions a folder holds, as one value a row compares cheaply.
export const ID_SEPARATOR = " ";

export function subscriptionKey(subscriptionId: string): string {
  return keyOf({ kind: "subscription", subscriptionId });
}

export function folderKey(folderId: string): string {
  return keyOf({ kind: "folder", folderId });
}

const PARTS_APART: Words = { zh: "，", en: ", " };
const MOVE_SUBSCRIPTION: Words<(title: string) => string> = {
  zh: (title) => `移动订阅“${title}”…`,
  en: (title) => `Move subscription “${title}”…`,
};
const FOLDER_ACTIONS: Words<(name: string) => string> = {
  zh: (name) => `分类“${name}”的操作`,
  en: (name) => `Actions for folder “${name}”`,
};

// What a screen reader hears of a row: its name, how it stands, and its count of new items. A
// folder is named by its own row alone, not by the subscriptions under it.
function heardName(name: string, fresh: number, word: string | undefined, say: Say): string {
  return [name, word, fresh > 0 ? say(NEW_ITEMS)(fresh) : undefined]
    .filter((part) => part !== undefined)
    .join(say(PARTS_APART));
}

// What a row asks of the tree. The tree hands every row the same functions for as long as it
// lives, so that a row whose own values are unchanged is not drawn again when another changes,
// as when the selection moves among 250 rows.
export type RowActions = {
  select: (key: string) => void;
  focus: (key: string) => void;
  openMenu: (key: string, opening: Opening) => void;
  fold: (folderId: string, folding: boolean) => void;
  rename: (folderId: string, name: string) => Promise<void>;
  renamed: (key: string, done: NameDone<void>) => void;
};

// A row's ⋯, which the keyboard reaches by Tab from the row it stands on.
function RowMenuButton({
  rowKey,
  label,
  active,
  open,
  actions,
}: {
  rowKey: string;
  label: string;
  active: boolean;
  open: boolean;
  actions: RowActions;
}) {
  return (
    <RowMenu
      label={label}
      title={label}
      tabIndex={active ? 0 : -1}
      open={open}
      onPress={(event) => {
        event.stopPropagation();
        actions.openMenu(rowKey, openingAt(event.currentTarget));
      }}
    />
  );
}

// A row's count of new items, which a screen reader hears in the row's name.
function RowCount({ count }: { count: number }) {
  return count > 0 ? (
    <span className="new-count" aria-hidden="true">
      {count}
    </span>
  ) : null;
}

// A row of the tree: a sign of what it is, a name and what stands beside that; an item that takes
// the keyboard when it is the one to, selected by a press or by Enter and Space, with its menu,
// where it has one, on the pointer's other button; and, for a folder, the subscriptions under
// it.
function TreeRow({
  rowKey,
  level,
  heard,
  selected,
  tabbable,
  expanded,
  className,
  menu,
  renaming = false,
  dragging,
  under,
  actions,
  children,
}: {
  rowKey: string;
  level: number;
  heard: string;
  selected: boolean;
  tabbable: boolean;
  expanded?: boolean;
  className: string;
  menu: boolean;
  // Whether the row holds the field that changes its name, beside which its ⋯ keeps its room.
  renaming?: boolean;
  dragging?: (event: DragEvent<HTMLLIElement>) => void;
  under?: ReactNode;
  actions: RowActions;
  children: ReactNode;
}) {
  return (
    <li
      role="treeitem"
      data-key={rowKey}
      aria-level={level}
      aria-selected={selected}
      aria-expanded={expanded}
      aria-label={heard}
      tabIndex={tabbable ? 0 : -1}
      className={className}
      draggable={dragging !== undefined}
      onDragStart={dragging}
      onDragEnd={dragging === undefined ? undefined : endDrag}
      onFocus={(event) => event.target === event.currentTarget && actions.focus(rowKey)}
      onContextMenu={
        menu
          ? (event) => {
              event.preventDefault();
              event.stopPropagation();
              actions.openMenu(
                rowKey,
                openingOfContextMenu(event.currentTarget, event.clientX, event.clientY),
              );
            }
          : undefined
      }
    >
      <div
        className={menu && !renaming ? "row has-menu" : "row"}
        onClick={(event) => {
          event.stopPropagation();
          actions.select(rowKey);
        }}
      >
        {children}
      </div>
      {under}
    </li>
  );
}

export const FixedRow = memo(function FixedRow({
  kind,
  fresh,
  selected,
  tabbable,
  actions,
}: {
  kind: (typeof FIXED)[number]["kind"];
  fresh: number;
  selected: boolean;
  tabbable: boolean;
  actions: RowActions;
}) {
  const say = useWords();
  const name = say(FIXED_NAMES[kind]);
  return (
    <TreeRow
      rowKey={kind}
      level={1}
      heard={heardName(name, fresh, undefined, say)}
      selected={selected}
      tabbable={tabbable}
      className={kind === "unfiled" ? "fixed last-fixed" : "fixed"}
      menu={false}
      actions={actions}
    >
      <Sign of={kind} />
      <span className="name">{name}</span>
      <RowCount count={fresh} />
      <span className="row-menu-room" />
    </TreeRow>
  );
});

export const SubscriptionRow = memo(function SubscriptionRow({
  subscription,
  level,
  fresh,
  selected,
  tabbable,
  menuOpen,
  actions,
}: {
  subscription: Subscription;
  level: number;
  fresh: number;
  selected: boolean;
  tabbable: boolean;
  menuOpen: boolean;
  actions: RowActions;
}) {
  const say = useWords();
  const key = subscriptionKey(subscription.id);
  const word = stateWord(subscription, say);
  return (
    <TreeRow
      rowKey={key}
      level={level}
      heard={heardName(subscription.title, fresh, word, say)}
      selected={selected}
      tabbable={tabbable}
      className="subscription"
      menu
      dragging={(event) => {
        event.stopPropagation();
        startDrag(event, {
          kind: "subscription",
          id: subscription.id,
          folder: subscription.folder,
        });
      }}
      actions={actions}
    >
      <Sign of="subscription" />
      <span className="name" dir="auto" title={subscription.title}>
        {subscription.title}
      </span>
      {word !== undefined && (
        <small className={subscription.poll.kind === "failed" ? "failed" : undefined}>{word}</small>
      )}
      <RowCount count={fresh} />
      <RowMenuButton
        rowKey={key}
        label={say(MOVE_SUBSCRIPTION)(subscription.title)}
        active={tabbable}
        open={menuOpen}
        actions={actions}
      />
    </TreeRow>
  );
});

// A folder's row and, unfolded, the rows of the subscriptions under it. Of those, it is told
// only the one selected, the one that takes Tab and the one whose menu is open, where they are
// among its own, so that a selection elsewhere leaves it as it is.
export const FolderRow = memo(function FolderRow({
  folder,
  folded,
  fresh,
  selected,
  tabbable,
  dropping,
  renaming,
  menuOpen,
  inside,
  subscriptionsById,
  freshOfSubscription,
  selectedInside,
  tabbableInside,
  menuInside,
  actions,
}: {
  folder: Folder;
  folded: boolean;
  fresh: number;
  selected: boolean;
  tabbable: boolean;
  dropping: boolean;
  renaming: boolean;
  menuOpen: boolean;
  // The ids of the subscriptions under it, in order.
  inside: string;
  subscriptionsById: ReadonlyMap<string, Subscription>;
  freshOfSubscription: ReadonlyMap<string, number>;
  selectedInside: string | undefined;
  tabbableInside: string | undefined;
  menuInside: string | undefined;
  actions: RowActions;
}) {
  const say = useWords();
  const key = folderKey(folder.id);
  const ids = inside === "" ? [] : inside.split(ID_SEPARATOR);
  return (
    <TreeRow
      rowKey={key}
      level={1}
      heard={heardName(folder.name, fresh, undefined, say)}
      selected={selected}
      tabbable={tabbable}
      expanded={!folded}
      className={dropping ? "folder dropping" : "folder"}
      menu
      renaming={renaming}
      actions={actions}
      under={
        !folded &&
        ids.length > 0 && (
          <ul role="group">
            {ids.map((id) => {
              const subscription = subscriptionsById.get(id);
              const rowKey = subscriptionKey(id);
              return (
                subscription !== undefined && (
                  <SubscriptionRow
                    key={rowKey}
                    subscription={subscription}
                    level={2}
                    fresh={freshOfSubscription.get(id) ?? 0}
                    selected={rowKey === selectedInside}
                    tabbable={rowKey === tabbableInside}
                    menuOpen={rowKey === menuInside}
                    actions={actions}
                  />
                )
              );
            })}
          </ul>
        )
      }
    >
      {/* The stylesheet draws what it shows, and turns it to point down while the folder is
          unfolded. */}
      <span
        className="twisty"
        aria-hidden="true"
        onClick={(event) => {
          event.stopPropagation();
          actions.fold(folder.id, !folded);
        }}
      />
      <Sign of="folder" />
      {renaming ? (
        <FolderNameField
          asked={{ kind: "rename", folder }}
          onSend={(name) => actions.rename(folder.id, name)}
          onDone={(done) => actions.renamed(key, done)}
        />
      ) : (
        <span className="name" dir="auto" title={folder.name}>
          {folder.name}
        </span>
      )}
      <RowCount count={fresh} />
      <RowMenuButton
        rowKey={key}
        label={say(FOLDER_ACTIONS)(folder.name)}
        active={tabbable}
        open={menuOpen}
        actions={actions}
      />
    </TreeRow>
  );
});
