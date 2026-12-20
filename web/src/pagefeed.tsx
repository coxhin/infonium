import { useEffect, useState, type ReactNode } from "react";
import { lookAtPage, requestReason, type PageLook, type PageRule } from "./client";
import { PagePicker } from "./pagepicker";
import { Moment, toldDay, useNow } from "./when";
import { useWords, type Say, type Words } from "./words";
import "./pagefeed.css";

const PAGE_FEED: Words = { zh: "网页订阅", en: "Page subscription" };
const ARTICLE_LIST: Words = { zh: "文章列表", en: "Article list" };
const FIND_LIST: Words = { zh: "从网页选择文章", en: "Choose articles from the page" };
const PICK: Words = { zh: "点选列表", en: "Choose a list" };
const CUSTOM: Words = { zh: "自定义规则", en: "Edit selectors" };
const DETECT: Words = { zh: "重新识别", en: "Detect again" };
const PREVIEW: Words = { zh: "预览规则", en: "Preview rule" };
const LOOKING: Words = { zh: "正在识别文章列表…", en: "Looking for articles…" };
const RENDERING: Words = { zh: "正在用浏览器加载网页…", en: "Loading the page in a browser…" };
const NO_LIST: Words = {
  zh: "没能自动识别文章列表。可以用浏览器加载动态内容，或手动指定文章。",
  en: "No list was detected. Try loading dynamic content or enter a rule.",
};
const RENDER: Words = {
  zh: "用浏览器加载动态内容",
  en: "Load dynamic content in a browser",
};
const FOUND: Words<(count: number) => string> = {
  zh: (count) => `找到 ${count} 条`,
  en: (count) => `${count} ${count === 1 ? "item" : "items"} found`,
};
const HINT: Words = {
  zh: "用 CSS 选择每篇文章的外层元素。其余字段在文章内查找，留空自动识别。可用标签、.类名、#ID、空格和 >，用 :scope 表示文章元素本身。",
  en: "Choose the element for each article with CSS. Other fields look inside it and are detected if left blank. Use tags, .class, #id, spaces or >. Use :scope for the article itself.",
};
const FIELDS = [
  ["item", { zh: "文章", en: "Article" }, "article.post"],
  ["title", { zh: "标题", en: "Title" }, "h2"],
  ["link", { zh: "链接", en: "Link" }, "a"],
  ["date", { zh: "日期", en: "Date" }, "time"],
  ["summary", { zh: "摘要", en: "Summary" }, "p"],
] as const;

// The fetcher also gives this reason for a saved list which a redesign has removed.
export function pageReason(reason: string, say: Say): string {
  if (reason === "the page may have changed; choose the article list again") {
    return say({
      zh: "没找到符合规则的文章，网页可能已改版。请重新选择文章列表",
      en: "No articles matched. The page may have changed. Choose the article list again",
    });
  }
  if (reason === "use tag, .class or #id with spaces or >, or :scope for the item itself") {
    return say({
      zh: "请检查选择器。支持标签、.类名、#ID、空格、> 和 :scope。",
      en: "Check the selectors. Use tags, .class, #id, spaces, > or :scope.",
    });
  }
  if (reason === "give a public web address") {
    return say({ zh: "请填写公开网页的地址。", en: "Enter a public web address." });
  }
  if (reason === "too many pages are being checked; try again shortly") {
    return say({
      zh: "正在检查的网页太多，请稍后再试。",
      en: "Too many pages are being checked. Try again shortly.",
    });
  }
  if (reason === "the browser could not load the page") {
    return say({ zh: "浏览器没能加载这个网页。", en: "The browser could not load this page." });
  }
  if (reason === "the rendered page is too large") {
    return say({ zh: "浏览器加载后的网页超过了 5 MiB。", en: "The rendered page exceeds 5 MiB." });
  }
  if (reason === "this list is already followed on another subscription") {
    return say({
      zh: "已订阅这个文章列表。请选择其他列表。",
      en: "You already follow this article list. Choose a different list.",
    });
  }
  if (reason === "this page has several lists; choose an existing list") {
    return say({
      zh: "这个网页已有多个订阅。请在订阅设置中选择要调整的列表。",
      en: "You follow several lists on this page. Choose one to edit in subscription settings.",
    });
  }
  if (reason === "the subscription has changed or is being checked; try again") {
    return say({
      zh: "订阅已更改或正在检查，请稍后重新预览。",
      en: "The subscription changed or is being checked. Preview it again shortly.",
    });
  }
  if (reason === "the address did not return an HTML page") {
    return say({ zh: "这个地址没有返回 HTML 网页。", en: "This address did not return an HTML page." });
  }
  return reason;
}

function examples(look: PageLook, now: Date, say: Say) {
  return (
    <div className="page-sample">
      <p className="page-count">
        <strong dir="auto">{look.name}</strong>
        <span>{say(FOUND)(look.count)}</span>
      </p>
      <ol>
        {look.entries.map((entry) => (
          <li key={entry.address}>
            <a href={entry.address} dir="auto" target="_blank" rel="noreferrer noopener">
              {entry.title}
            </a>
            {entry.published !== null && (
              <Moment at={entry.published} told={toldDay(entry.published, now, say)} />
            )}
            {entry.summary && <p dir="auto">{entry.summary}</p>}
          </li>
        ))}
      </ol>
    </div>
  );
}

function forItem(item: string, dynamic: boolean): PageRule {
  return { item, dynamic, picked: false, title: "", link: "", date: "", summary: "" };
}

type Query = { rule: PageRule | null; dynamic: boolean };
type Answer = { look: PageLook } | { error: string };
type Tool = "pick" | "custom";

// Mount a fresh preview for each address. Only a rule returned by the service for the
// current preview can be saved. Editing a selector immediately withdraws the old offer.
export function PageFeed({
  address,
  initial,
  suggest = false,
  onOffer,
  busy,
  actions,
}: {
  address: string;
  initial?: PageRule;
  suggest?: boolean;
  onOffer?: (rule: PageRule | undefined) => void;
  busy: boolean;
  actions: (look: PageLook, rule: PageRule) => ReactNode;
}) {
  const say = useWords();
  const now = useNow();
  const [query, setQuery] = useState<Query>({ rule: initial ?? null, dynamic: !!initial?.dynamic });
  const [answer, setAnswer] = useState<Answer>();
  const [tool, setTool] = useState<Tool>();
  const [expanded, setExpanded] = useState(!suggest || !!initial);
  const [edited, setEdited] = useState<PageRule>();
  const { dynamic } = query;
  const look = answer && "look" in answer ? answer.look : undefined;
  const error = answer && "error" in answer ? answer.error : undefined;
  const rule = look?.rule;
  const draft = edited ?? rule ?? query.rule ?? forItem("", dynamic);
  const waiting = answer === undefined;

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    lookAtPage(address, query.rule, query.dynamic, signal).then(
      (look) => {
        if (signal.aborted) return;
        setAnswer({ look });
        onOffer?.(look.subscribed === null ? look.rule ?? undefined : undefined);
      },
      (failed: unknown) => !signal.aborted && setAnswer({ error: requestReason(failed) }),
    );
    return () => controller.abort();
  }, [address, query, onOffer]);

  function preview(rule: PageRule | null, render = dynamic) {
    setEdited(undefined);
    onOffer?.(undefined);
    setAnswer(undefined);
    setExpanded(true);
    setQuery({ rule, dynamic: render });
  }

  // A single article usually has no list. Keep that case small in the add panel.
  if (!expanded && !rule) {
    return waiting ? (
      <p className="add-waiting" role="status">{say(LOOKING)}</p>
    ) : (
      <button type="button" className="page-offer" disabled={busy} onClick={() => setExpanded(true)}>
        {say(FIND_LIST)}
      </button>
    );
  }

  const picking = tool === "pick";
  const custom = tool === "custom";
  const disabled = busy || waiting;
  return (
    <section className="page-feed" aria-label={say(PAGE_FEED)}>
      <div className="page-tools">
        <strong>{say(initial && !suggest ? ARTICLE_LIST : PAGE_FEED)}</strong>
        <button
          type="button"
          disabled={disabled}
          aria-expanded={picking}
          onClick={() => {
            setEdited(undefined);
            setTool(picking ? undefined : "pick");
            if (!picking && !look) preview(null);
          }}
        >
          {say(PICK)}
        </button>
        <button
          type="button"
          disabled={disabled}
          aria-expanded={custom}
          onClick={() => {
            setEdited(undefined);
            setTool(custom ? undefined : "custom");
          }}
        >
          {say(CUSTOM)}
        </button>
      </div>
      <label className="page-render">
        <input
          type="checkbox"
          checked={dynamic}
          disabled={busy}
          onChange={(event) => {
            const enabled = event.target.checked;
            // Keep a chosen rule across renders. An automatic search should
            // discover the list again in the new version of the page.
            const chosen = edited ?? query.rule;
            preview(chosen?.item ? { ...chosen, dynamic: enabled } : null, enabled);
          }}
        />
        {say(RENDER)}
      </label>
      {picking && look && (
        <PagePicker
          groups={look.groups}
          disabled={disabled}
          selected={rule?.item}
          onPick={(item) => {
            setTool(undefined);
            preview({ ...forItem(item, dynamic), picked: true });
          }}
        />
      )}
      {custom && (
        <div className="page-fields">
          <p>{say(HINT)}</p>
          {FIELDS.map(([field, label, example]) => (
            <label key={field}>
              {say(label)}
              <input
                type="text"
                dir="ltr"
                autoComplete="off"
                autoCapitalize="off"
                spellCheck={false}
                maxLength={256}
                placeholder={example}
                disabled={disabled}
                value={draft[field] ?? ""}
                onChange={(event) => {
                  onOffer?.(undefined);
                  setEdited({
                    ...draft,
                    picked: field === "item" ? false : draft.picked,
                    [field]: event.target.value,
                  });
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.nativeEvent.isComposing) {
                    event.preventDefault();
                    if (draft.item.trim()) preview(draft);
                  }
                }}
              />
            </label>
          ))}
          <div className="page-buttons">
            <button
              type="button"
              disabled={disabled || !draft.item.trim()}
              onClick={() => preview(draft)}
            >
              {say(PREVIEW)}
            </button>
          </div>
        </div>
      )}
      {waiting && <p role="status">{say(dynamic ? RENDERING : LOOKING)}</p>}
      {!edited && error && <p className="status failed" role="alert">{pageReason(error, say)}</p>}
      {!edited && look && !rule && !picking && <p role="status">{say(NO_LIST)}</p>}
      {(error || edited || query.rule) && !waiting && (
        <button type="button" className="page-offer" disabled={busy} onClick={() => preview(null)}>
          {say(DETECT)}
        </button>
      )}
      {!edited && look && rule && (
        <>
          {examples(look, now, say)}
          {actions(look, rule)}
        </>
      )}
    </section>
  );
}
