import { useEffect, useRef, useState } from "react";
import {
  listFolders,
  makeFolder,
  Refused,
  requestReason,
  subscribe,
  type Folder,
  type Subscription,
} from "./client";
import { useWords, type Say } from "./words";

type Entry = { address: string; folder: string | null; title: string };
const LIMIT = 8 * 1024 * 1024;

// DOMParser takes a string. Read the XML declaration while the bytes still carry
// their encoding, including UTF-16 files whose first markup reveals the byte order.
function xmlText(buffer: ArrayBuffer, say: Say): string {
  const bytes = new Uint8Array(buffer);
  let signature: string | undefined;
  if (bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf) {
    signature = "utf-8";
  } else if ((bytes[0] === 0xfe && bytes[1] === 0xff) || (bytes[0] === 0 && bytes[1] === 0x3c)) {
    signature = "utf-16be";
  } else if ((bytes[0] === 0xff && bytes[1] === 0xfe) || (bytes[0] === 0x3c && bytes[1] === 0)) {
    signature = "utf-16le";
  }

  function declaredIn(text: string): string | undefined {
    if (!/^<\?xml\s/.test(text)) return undefined;
    const end = text.indexOf("?>");
    if (end < 0) return undefined;
    return /\sencoding\s*=\s*(['"])([a-z][a-z0-9._-]*)\1/i.exec(text.slice(0, end))?.[2];
  }
  try {
    if (signature !== undefined) {
      const text = new TextDecoder(signature, { fatal: true }).decode(bytes);
      const declared = declaredIn(text);
      const eitherOrder = declared?.toLowerCase() === "utf-16" && signature.startsWith("utf-16");
      if (declared && !eitherOrder && new TextDecoder(declared).encoding !== signature) {
        throw new Error();
      }
      return text;
    }
    // Other common XML encodings share the ASCII bytes of the declaration. Decode
    // only that prefix to learn the encoding before interpreting the rest of the file.
    let declared: string | undefined;
    if (bytes[0] === 0x3c && bytes[1] === 0x3f) {
      const end = bytes.indexOf(0x3e);
      if (end >= 0) {
        declared = declaredIn(new TextDecoder("ascii").decode(bytes.subarray(0, end + 1)));
      }
    }
    return new TextDecoder(declared ?? "utf-8", { fatal: true }).decode(bytes);
  } catch {
    throw new Error(say({
      zh: "无法按文件的文字编码读取 OPML。请另存为 UTF-8 后再导入。",
      en: "The OPML text encoding could not be read. Save the file as UTF-8 and import it again.",
    }));
  }
}

function entries(xml: string, say: Say): Entry[] {
  const invalid = say({ zh: "请选择有效的 OPML 订阅文件。", en: "Choose a valid OPML subscription file." });
  if (/<!DOCTYPE/i.test(xml)) throw new Error(invalid);
  const doc = new DOMParser().parseFromString(xml, "application/xml");
  const root = doc.documentElement;
  const body = Array.from(root.children).find((child) => child.localName === "body");
  if (root.localName !== "opml" || !body || doc.getElementsByTagName("parsererror").length) {
    throw new Error(invalid);
  }

  // The sidebar has one level of folders. A nested feed belongs to its outermost named group.
  const found: Entry[] = [];
  const pending: { node: Element; folder: string | null }[] = [];
  function descend(node: Element, folder: string | null) {
    for (let index = node.children.length - 1; index >= 0; index--) {
      const child = node.children.item(index)!;
      if (child.localName === "outline") pending.push({ node: child, folder });
    }
  }
  descend(body, null);
  while (pending.length > 0) {
    const { node, folder } = pending.pop()!;
    const title = node.getAttribute("text")?.trim() || node.getAttribute("title")?.trim() || "";
    const address = node.getAttribute("xmlUrl");
    if (address !== null || /^(rss|atom)$/i.test(node.getAttribute("type") ?? "")) {
      found.push({ address: address?.trim() ?? "", title, folder });
      descend(node, folder);
    } else {
      descend(node, folder ?? (title || null));
    }
  }
  return found;
}

function download(held: Subscription[], folders: Folder[]) {
  const doc = document.implementation.createDocument(null, "opml");
  const root = doc.documentElement;
  root.setAttribute("version", "2.0");
  const head = root.appendChild(doc.createElement("head"));
  head.appendChild(doc.createElement("title")).textContent = "infonium";
  const body = root.appendChild(doc.createElement("body"));
  const groups = new Map<string, Element>();
  for (const folder of folders) {
    const outline = doc.createElement("outline");
    outline.setAttribute("text", folder.name);
    groups.set(folder.id, outline);
  }
  for (const feed of held) {
    const group = (feed.folder && groups.get(feed.folder)) || body;
    if (group !== body && !group.parentNode) body.appendChild(group);
    const outline = group.appendChild(doc.createElement("outline"));
    outline.setAttribute("type", "rss");
    outline.setAttribute("text", feed.title || feed.feed);
    outline.setAttribute("xmlUrl", feed.feed);
    if (feed.site) outline.setAttribute("htmlUrl", feed.site);
  }
  const blob = new Blob([new XMLSerializer().serializeToString(doc)], { type: "text/x-opml;charset=utf-8" });
  const link = document.createElement("a");
  link.download = "infonium.opml";
  link.href = URL.createObjectURL(blob);
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

async function folderFor(name: string, known: Map<string, string>): Promise<string> {
  const existing = known.get(name);
  if (existing !== undefined) return existing;
  let folder: Folder;
  try {
    folder = await makeFolder(name);
  } catch (error) {
    if (!(error instanceof Refused) || error.status !== 409) throw error;
    const concurrent = (await listFolders()).find((other) => other.name === name);
    if (!concurrent) throw error;
    folder = concurrent;
  }
  known.set(name, folder.id);
  return folder.id;
}

export function Opml({
  held,
  folders,
  ready,
  changed,
}: {
  held: Subscription[];
  folders: Folder[];
  ready: boolean;
  changed: () => void;
}) {
  const say = useWords();
  const file = useRef<HTMLInputElement>(null);
  const active = useRef(false);
  const mounted = useRef(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [errors, setErrors] = useState<string[]>([]);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  async function importFile(selected: File) {
    if (active.current) return;
    active.current = true;
    setBusy(true);
    setErrors([]);
    setMessage("");
    const problems: string[] = [];
    let attempted = false;
    try {
      if (selected.size > LIMIT) {
        throw new Error(say({ zh: "OPML 文件最多为 8 MiB。", en: "An OPML file can be up to 8 MiB." }));
      }
      const feeds = entries(xmlText(await selected.arrayBuffer(), say), say);
      if (!feeds.length) throw new Error(say({ zh: "文件里没有订阅源。", en: "The file contains no feeds." }));
      const names = new Map(folders.map((f) => [f.name, f.id]));
      const addresses = new Set(held.flatMap((f) => [f.address, f.feed]));
      const ids = new Set(held.map((f) => f.id));
      let added = 0;
      let existing = 0;
      for (const [index, feed] of feeds.entries()) {
        if (!mounted.current) return;
        setMessage(say({ zh: `正在导入 ${index + 1}/${feeds.length}`, en: `Importing ${index + 1} of ${feeds.length}` }));
        if (addresses.has(feed.address)) {
          existing++;
          continue;
        }
        try {
          if (!feed.address) throw new Error(say({ zh: "缺少订阅地址", en: "Missing feed address" }));
          attempted = true;
          const folder = feed.folder === null ? null : await folderFor(feed.folder, names);
          if (!mounted.current) return;
          const result = await subscribe(feed.address, 0, "reads", folder);
          if (ids.has(result.id)) existing++;
          else added++;
          ids.add(result.id);
          for (const address of [result.address, result.feed, feed.address]) addresses.add(address);
        } catch (error) {
          if (error instanceof Refused && error.status === 401) throw error;
          problems.push(`${feed.title || feed.address || "#"} · ${requestReason(error)}`);
        }
      }
      if (mounted.current) setMessage(say({
        zh: `已添加 ${added} 个，已有 ${existing} 个，失败 ${problems.length} 个。`,
        en: `Added ${added}, already subscribed ${existing}, failed ${problems.length}.`,
      }));
    } catch (error) {
      problems.push(requestReason(error));
      if (mounted.current) setMessage("");
    } finally {
      active.current = false;
      if (mounted.current) {
        setErrors(problems);
        setBusy(false);
        if (attempted) changed();
      }
    }
  }

  return (
    <div className="feeds-opml">
      <div className="feeds-tools">
        <button type="button" disabled={!ready || busy} onClick={() => file.current?.click()}>
          {say({ zh: "导入 OPML", en: "Import OPML" })}
        </button>
        <input
          hidden
          ref={file}
          type="file"
          accept=".opml,.xml,text/xml,application/xml,text/x-opml"
          onChange={(event) => {
            const selected = event.target.files?.[0];
            event.target.value = "";
            if (selected) void importFile(selected);
          }}
        />
        <button type="button" disabled={!ready || busy} onClick={() => download(held, folders)}>
          {say({ zh: "导出全部订阅", en: "Export all feeds" })}
        </button>
      </div>
      <p className="feeds-said status" role="status">{message}</p>
      {errors.length > 0 && <ul className="status failed" aria-live="polite">
        {errors.map((error, index) => <li key={index}>{error}</li>)}
      </ul>}
    </div>
  );
}
