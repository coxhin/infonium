import { useEffect, useState, type DragEvent } from "react";
import { requestReason } from "./client";
import { draggedOver, endDrag, type Dragged } from "./dragging";
import { FolderGone, type Placer } from "./folders";
import { selectionOfKey } from "./sidebarselection";
import type { Words } from "./words";

// A drag of the page's over the sidebar: where what is dragged would go, why the service refused
// the last drop, and the handlers of the sidebar's element.
export type SidebarDrop = {
  // The folder what is dragged would go into, none where it would leave its folder, and nothing
  // where no drag is over the sidebar.
  over: string | null | undefined;
  // Why the service refused the last drop, said at the sidebar's head, which stays in view
  // whether the folder dropped on does or not.
  refusal: Words | undefined;
  onDragOver: (event: DragEvent<HTMLElement>) => void;
  onDragLeave: (event: DragEvent<HTMLElement>) => void;
  onDrop: (event: DragEvent<HTMLElement>) => void;
};

// The rows a drop is refused on: 稍后读, 归档 and 回收站, where an item is put by its ⋯ alone, and a
// drop that moved it out of its folder would be taken for marking it or trashing it.
const REFUSING: ReadonlySet<string> = new Set(["later", "archive", "trash"]);

// Where what is dragged over the sidebar goes: into the folder it is over, a subscription under a
// folder counting as that folder, and anywhere else out of its folder, but a row that refuses it;
// nowhere where it is already.
function dropOf(
  event: DragEvent<HTMLElement>,
): { dragged: Dragged; folderId: string | null } | undefined {
  const dragged = draggedOver(event);
  if (dragged === undefined || !(event.target instanceof Element)) {
    return undefined;
  }
  const rowKey = event.target.closest<HTMLElement>("li[data-key]")?.dataset.key ?? "";
  const row = selectionOfKey(rowKey);
  if (row !== undefined && REFUSING.has(row.kind)) {
    return undefined;
  }
  const over = selectionOfKey(event.target.closest<HTMLElement>("li.folder")?.dataset.key ?? "");
  const folderId = over?.kind === "folder" ? over.folderId : null;
  return dragged.folder === folderId ? undefined : { dragged, folderId };
}

// Why a drop was refused, out of its folder or into the one named: a folder gone is named in the
// refusal itself.
function refusalOf(error: unknown, folderName: string | undefined): Words {
  if (error instanceof FolderGone) {
    return { zh: `没有移动：${error.message}`, en: `Not moved: ${error.message}` };
  }
  const reason = requestReason(error);
  return folderName === undefined
    ? { zh: `没有移出分类：${reason}`, en: `Not moved out of its folder: ${reason}` }
    : { zh: `没有移到“${folderName}”：${reason}`, en: `Not moved to “${folderName}”: ${reason}` };
}

// A subscription or an item dragged onto the sidebar: dropped on a folder, it goes into that
// folder; dropped anywhere else, out of the folder it is in.
export function useSidebarDrop(placer: Placer): SidebarDrop {
  const [over, setOver] = useState<string | null>();
  const [refusal, setRefusal] = useState<Words>();

  // A drag that ends anywhere leaves nothing marked.
  useEffect(() => {
    const ended = () => setOver(undefined);
    addEventListener("dragend", ended);
    addEventListener("drop", ended);
    return () => {
      removeEventListener("dragend", ended);
      removeEventListener("drop", ended);
    };
  }, []);

  function onDragOver(event: DragEvent<HTMLElement>) {
    const drop = dropOf(event);
    setOver(drop?.folderId);
    if (drop !== undefined) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
    }
  }

  function onDragLeave(event: DragEvent<HTMLElement>) {
    const next = event.relatedTarget;
    if (!(next instanceof Node && event.currentTarget.contains(next))) {
      setOver(undefined);
    }
  }

  function onDrop(event: DragEvent<HTMLElement>) {
    const drop = dropOf(event);
    setOver(undefined);
    endDrag();
    if (drop === undefined) {
      return;
    }
    event.preventDefault();
    const { dragged, folderId } = drop;
    const folderName =
      folderId === null
        ? undefined
        : (placer.folders.find((folder) => folder.id === folderId)?.name ?? "");
    setRefusal(undefined);
    placer
      .place({
        folder: folderId,
        subscriptions: dragged.kind === "subscription" ? [dragged.id] : [],
        items: dragged.kind === "item" ? [dragged.id] : [],
      })
      .catch((error: unknown) => setRefusal(refusalOf(error, folderName)));
  }

  return { over, refusal, onDragOver, onDragLeave, onDrop };
}
