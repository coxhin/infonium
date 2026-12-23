import { restoreSource, type ReleaseReceipt } from "./client";
import { fileSize } from "./filesize";
import { usePress } from "./pressing";
import { sayDone } from "./readingmarks";
import { useWords } from "./words";

// The reader and any list can release the same original. Only the matching
// revision should change when the request finishes.
type Listener = (itemId: string, document: string, address: string | null) => void;
const listeners = new Set<Listener>();

export function onOriginalChanged(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function originalReleased(itemId: string, document: string, receipt: ReleaseReceipt) {
  listeners.forEach((notify) => notify(itemId, document, receipt.archive_url));
  const size = fileSize(receipt.released_bytes);
  const saved = receipt.released_bytes > 0;
  sayDone({
    zh: (saved ? `为资料库省下了 ${size.zh}。` : "原件已释放。") +
      "只要存档可用，随时都能恢复原件。",
    en: (saved ? `Saved ${size.en} in your library. ` : "Original released. ") +
      "You can restore the original while the capture is available.",
  });
}

export function ArchiveLine({
  itemId,
  document,
  address,
  earlier,
}: {
  itemId: string;
  document: string;
  address: string;
  earlier: boolean;
}) {
  const say = useWords();
  const { press, ask } = usePress();
  const waiting = press.state === "asking";
  function restore() {
    ask(
      () => restoreSource(itemId, document),
      () => {
        listeners.forEach((notify) => notify(itemId, document, null));
        sayDone({ zh: "原件已恢复到资料库。", en: "Original restored to your library." });
      },
    );
  }
  return (
    <div className="archive-line">
      <a href={address} target="_blank" rel="noreferrer">
        {say({ zh: "在 Wayback 查看已释放的原件", en: "Open the released original in Wayback" })}
      </a>
      {!earlier && (
        <button type="button" className="quiet" aria-disabled={waiting} onClick={restore}>
          {waiting
            ? say({ zh: "正在恢复…", en: "Restoring…" })
            : say({ zh: "恢复原件", en: "Restore original" })}
        </button>
      )}
      {press.state === "refused" && <span className="failed" role="alert">{press.reason}</span>}
    </div>
  );
}
