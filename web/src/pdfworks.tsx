import { useEffect, useMemo, useRef, useState } from "react";
import { assessCollection, isUnanswered, readCollection, type Collection } from "./client";
import { useWatched } from "./loading";
import { MenuItem, Popup, useToggled } from "./menu";
import { notDone, sayDone, sayNotDone } from "./readingmarks";
import { Chevron } from "./signs";
import { useWords, type Words } from "./words";
import "./pdfworks.css";

export type Work = Collection["works"][number];
export type Contents = {
  works: Work[];
  selected: Work | undefined;
  choose: (work: Work | undefined) => void;
};

export type WorkAction = { label: Words; disabled?: boolean; act: () => void };

const IDENTIFY = { zh: "识别 PDF 中的独立篇目", en: "Identify independent works in this PDF" };
const RETRY = { zh: "重新识别 PDF 篇目", en: "Check this PDF for works again" };
const PENDING = { zh: "正在识别篇目…", en: "Identifying works…" };
const SINGLE = { zh: "未发现独立篇目，继续按整份阅读。", en: "No independent works found." };
const HIDE = { zh: "按整份阅读", en: "Read as one work" };
const RESTORE = { zh: "显示篇目目录", en: "Show contents" };
const WHOLE = { zh: "整份 PDF", en: "Whole PDF" };
const SCOPE = { zh: "摘要范围", en: "Digest scope" };
const CONTENTS: Words<(count: number) => string> = {
  zh: (count) => `目录 · ${count} 篇`,
  en: (count) => `Contents · ${count}`,
};
const PAGES: Words<(first: number, last: number) => string> = {
  zh: (first, last) => first === last ? `第 ${first} 页` : `第 ${first}–${last} 页`,
  en: (first, last) => first === last ? `p. ${first}` : `pp. ${first}–${last}`,
};

// A reader follows only the job for the revision on show. A result arriving while
// someone reads a digest leaves that digest selected until they choose a work.
export function usePdfWorks(documentId: string | undefined, model: string | undefined) {
  const { loaded, watchFrom, readNow } = useWatched(
    () => documentId ? readCollection(documentId) : Promise.resolve(null),
    documentId ?? "",
    (value) => value === "pending",
    { unanswered: isUnanswered, resting: documentId === undefined },
  );
  // A manual check can outlive its reader. Leave the next document's messages alone.
  const here = useRef(false);
  useEffect(() => {
    here.current = true;
    return () => { here.current = false; };
  }, []);
  const [hidden, setHidden] = useState(false);
  const [asking, setAsking] = useState(false);
  const [selected, choose] = useState<Work>();
  const result = loaded.state === "ready" ? loaded.value : null;
  const works = result && result !== "pending" ? result.works : undefined;
  const contents = useMemo<Contents | undefined>(
    () => works?.length && !hidden ? { works, selected, choose } : undefined,
    [works, selected, hidden],
  );

  function action(): WorkAction | undefined {
    if (!documentId) return undefined;
    if (works?.length) {
      return { label: hidden ? RESTORE : HIDE, act: () => {
        choose(undefined);
        setHidden(!hidden);
      } };
    }
    const pending = asking || result === "pending";
    return {
      label: pending ? PENDING : works ? RETRY : IDENTIFY,
      disabled: pending || loaded.state === "loading",
      act() {
        setAsking(true);
        assessCollection(documentId, model).then(
          (collection) => {
            if (!here.current) return;
            watchFrom(collection);
            if (!collection.works.length) sayDone(SINGLE);
          },
          (error: unknown) => {
            if (!here.current) return;
            sayNotDone(notDone(error));
            readNow();
          },
        ).finally(() => setAsking(false));
      },
    };
  }
  return { contents, action: action() };
}

export function WorkTitle({ work }: { work: Work }) {
  const say = useWords();
  return (
    <span className="work-title">
      <bdi>{work.title}</bdi>
      {work.first_page != null && work.last_page != null && (
        <span>{say(PAGES)(work.first_page + 1, work.last_page + 1)}</span>
      )}
    </span>
  );
}

// The contents jump to a passage and select its digest. Choosing a digest alone
// leaves the source at the reader's place.
export function WorkMenu({ contents, onOpen }: {
  contents: Contents;
  onOpen?: (work: Work) => void;
}) {
  const say = useWords();
  const toggled = useToggled("left");
  const { works, selected, choose } = contents;
  const title = say(CONTENTS)(works.length);
  const label = onOpen ? title : say(SCOPE);
  const scope = selected ? selected.title : say(WHOLE);
  function pick(work: Work | undefined) {
    toggled.leave(true);
    choose(work);
    if (work) onOpen?.(work);
  }
  return (
    <>
      <button
        className={onOpen ? "quiet pdf-contents" : "quiet digest-scope"}
        aria-label={onOpen ? label : `${label} · ${scope}`}
        title={onOpen ? title : scope}
        aria-haspopup="menu"
        {...toggled.control}
      >
        <span>{onOpen ? title : selected ? say({ zh: "本篇", en: "Work" }) : say({ zh: "整份", en: "All" })}</span>
        <Chevron />
      </button>
      {toggled.opening && (
        <Popup opening={toggled.opening} role="menu" label={label} onLeave={toggled.leave}>
          <p className="menu-heading" aria-hidden="true">{label}</p>
          {!onOpen && (
            <MenuItem checked={!selected} onChoose={() => pick(undefined)}>
              {say(WHOLE)}
            </MenuItem>
          )}
          {works.map((work) => (
            <MenuItem
              key={work.first}
              checked={selected?.first === work.first}
              focusOnOpen={selected?.first === work.first}
              onChoose={() => pick(work)}
            >
              <WorkTitle work={work} />
            </MenuItem>
          ))}
        </Popup>
      )}
    </>
  );
}
