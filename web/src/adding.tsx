import { useRef, useState, type ChangeEvent, type FormEvent, type MouseEvent } from "react";
import { importLink, importUpload, requestReason, type ItemEntry } from "./client";
import type { Placer } from "./folders";
import { reasonOf } from "./loading";
import { fetchRenderer } from "./pages";
import { Sign } from "./signs";
import { PDF_MEDIA_TYPE } from "./views";
import "./adding.css";

// What came of the last import: nothing to tell, one under way, one refused, one not placed in
// the folder selected because the service refused it, or one that the library held already in
// another folder, where it stays.
type Importing =
  | { state: "idle" }
  | { state: "running" }
  | { state: "failed"; reason: string }
  | { state: "unplaced"; reason: string }
  | { state: "elsewhere"; folderId: string };

// Kinds of file the upload dialog offers; what a file really is, the server tells from its bytes.
const UPLOADABLE = "application/pdf,audio/*,video/*,text/html,.html,.htm";
const UPLOAD = "上传 PDF、音频或视频";

// Where an import goes: into the folder selected, or where the service puts it.
export type ImportInto = { folderId: string; name: string } | undefined;

// Of an address imported that the library held already in another folder: that it stays there,
// by the folder's name, with the press that opens the folder.
function ElsewhereSaid({
  folderId,
  placer,
  onOpen,
}: {
  folderId: string;
  placer: Placer;
  onOpen: (folderId: string) => void;
}) {
  const name = placer.folders.find((folder) => folder.id === folderId)?.name;
  const called = name === undefined ? "另一个分类" : `分类“${name}”`;
  return (
    <p className="status" role="status">
      这一篇已经在{called}里，没有移到这里。
      <button className="quiet" onClick={() => onOpen(folderId)}>
        打开{called}
      </button>
    </p>
  );
}

// The press at the field's right end: while the field is empty it uploads a file, and once it
// holds words it imports them. It is one press whatever it does, so that the keyboard stays on it
// as that changes. While an import is under way it says so and does nothing, and neither does the
// second press of a double press on 导入, which would come to the upload that has taken its place.
function AddingPress({
  running,
  typed,
  onUpload,
}: {
  running: boolean;
  typed: boolean;
  onUpload: () => void;
}) {
  if (running) {
    return (
      <button type="button" className="small" aria-disabled="true">
        导入中…
      </button>
    );
  }
  return typed ? (
    <button type="submit" className="small">
      导入
    </button>
  ) : (
    <button
      type="button"
      className="icon small"
      aria-label={UPLOAD}
      title={UPLOAD}
      onClick={(event: MouseEvent) => event.detail < 2 && onUpload()}
    >
      <Sign of="upload" />
    </button>
  );
}

// Adding to the library, by an address typed in the one field or by a file chosen from its end,
// and under the field what came of it and the folder it goes into. It keeps what was typed and
// what came of it while a list that takes no import is on show in its place.
export function Adding({
  shown,
  importInto,
  placer,
  onImported,
  onOpenFolder,
}: {
  // Whether the list on show takes an import.
  shown: boolean;
  importInto: ImportInto;
  placer: Placer;
  onImported: (entry: ItemEntry) => void;
  onOpenFolder: (folderId: string) => void;
}) {
  const [url, setUrl] = useState("");
  const [importing, setImporting] = useState<Importing>({ state: "idle" });
  const file = useRef<HTMLInputElement>(null);
  const running = importing.state === "running";

  // An import into a folder is placed there once the service has answered it; the item is
  // opened either way, and a placing the service refused is said under the form. An address the
  // library held already in another folder stays there, as the form says.
  async function imported(importingItem: Promise<ItemEntry>) {
    const into = importInto;
    setImporting({ state: "running" });
    let entry: ItemEntry;
    try {
      entry = await importingItem;
    } catch (error) {
      setImporting({ state: "failed", reason: reasonOf(error) });
      return;
    }
    if (into === undefined || entry.folder === into.folderId) {
      setImporting({ state: "idle" });
      onImported(entry);
      return;
    }
    if (entry.folder !== null) {
      setImporting({ state: "elsewhere", folderId: entry.folder });
      onImported(entry);
      return;
    }
    try {
      await placer.place({ folder: into.folderId, subscriptions: [], items: [entry.id] });
      setImporting({ state: "idle" });
      onImported(entry);
    } catch (error) {
      setImporting({
        state: "unplaced",
        reason: `已导入，但没有放进分类“${into.name}”：${requestReason(error)}`,
      });
      onImported(entry);
    }
  }

  function importUrl(event: FormEvent) {
    event.preventDefault();
    if (!running) {
      void imported(importLink(url).then((entry) => (setUrl(""), entry)));
    }
  }

  function importFile(event: ChangeEvent<HTMLInputElement>) {
    const chosen = event.target.files?.[0];
    // The same file can be chosen again only once the field has let go of it.
    event.target.value = "";
    if (chosen !== undefined) {
      // A PDF is shown while it is read, by pdf.js, which is fetched as the file is sent rather
      // than after it. A failure is told by the pages.
      if (chosen.type === PDF_MEDIA_TYPE) {
        fetchRenderer().catch(() => undefined);
      }
      void imported(importUpload(chosen));
    }
  }

  if (!shown) {
    return null;
  }
  return (
    <>
      <form className="adding" onSubmit={importUrl}>
        <Sign of="link" />
        <input
          type="url"
          required
          placeholder="粘贴网址：文章、PDF、视频、播客"
          aria-label={
            importInto === undefined ? "要导入的网址" : `要导入到分类“${importInto.name}”的网址`
          }
          value={url}
          onChange={(event) => setUrl(event.target.value)}
        />
        <AddingPress
          running={running}
          typed={url !== ""}
          onUpload={() => file.current?.click()}
        />
        <input ref={file} type="file" hidden accept={UPLOADABLE} onChange={importFile} />
      </form>
      {importInto !== undefined && (
        <p className="into">导入的文章会放进分类“{importInto.name}”。</p>
      )}
      {(importing.state === "failed" || importing.state === "unplaced") && (
        <p className="status failed" role="alert">
          {importing.reason}
        </p>
      )}
      {importing.state === "elsewhere" && (
        <ElsewhereSaid folderId={importing.folderId} placer={placer} onOpen={onOpenFolder} />
      )}
    </>
  );
}
