import type { ReactNode } from "react";
import type {
  ArticleLook,
  FollowableLook,
  Following,
  LatestEntry,
  PdfLook,
  RecordingLook,
} from "./client";
import { SECONDS_IN_MINUTE, clockTime } from "./clocktime";
import { DAY_OF_ANOTHER_YEAR, DAY_OF_THIS_YEAR, Moment, toldDay, useNow } from "./when";
import { FORMAT_LANGUAGES, useWords, type Say, type Words } from "./words";
import "./lookcards.css";

// What a look tells of an address, as the add panel shows it: a web article by a preview of its
// words, a PDF or a recording by its name and what its server or its page says of it, and a feed
// by what it follows, its name and its latest entries, each with the press that reads it. No
// picture a page names is shown: the browser would ask the page's host for it before anything
// is read, past infonium's judgment of where it may fetch from.

const ARTICLE: Words = { zh: "网页文章", en: "Web article" };
const PDF: Words = { zh: "PDF", en: "PDF" };
const RECORDING: Words = { zh: "录音或视频", en: "Recording" };
const FOLLOWING_NAMES: Record<Following, Words> = {
  site: { zh: "可订阅的网站", en: "Site with a feed" },
  podcast: { zh: "播客", en: "Podcast" },
  channel: { zh: "YouTube 频道", en: "YouTube channel" },
  playlist: { zh: "YouTube 播放列表", en: "YouTube playlist" },
};
// How many words a page holds as its address serves it, as a reader counts them in its script.
const WORDS_HELD: Words<(count: string) => string> = {
  zh: (count) => `约 ${count} 字`,
  en: (count) => `about ${count} words`,
};
// How long a recording runs, in whole minutes from one minute on.
const MINUTES_LONG: Words<(minutes: number) => string> = {
  zh: (minutes) => `${minutes} 分钟`,
  en: (minutes) => (minutes === 1 ? "1 minute" : `${minutes} minutes`),
};
const LATEST_ON: Words = { zh: "最新的一条：", en: "Latest: " };
const NO_ENTRIES: Words = { zh: "这个订阅源现在没有条目。", en: "The feed lists no entries now." };
const ENTRIES: Words = { zh: "最近的条目", en: "Latest entries" };
// What the feed found beside a page or a recording follows, as a line under it says.
const FOLLOWABLE_BESIDE: Record<Following, Words> = {
  site: { zh: "这个网站也能订阅", en: "This site can be subscribed to too" },
  podcast: { zh: "这档播客也能订阅", en: "This podcast can be subscribed to too" },
  channel: { zh: "这个频道也能订阅", en: "This channel can be subscribed to too" },
  playlist: { zh: "这个播放列表也能订阅", en: "This playlist can be subscribed to too" },
};
const PARTS_APART = " · ";
// Sizes are told in the units a computer's files are, of a thousand bytes and of a million.
const BYTES_IN_KILOBYTE = 1000;
const BYTES_IN_MEGABYTE = 1000 ** 2;

function unitFormats(unit: "kilobyte" | "megabyte"): Words<Intl.NumberFormat> {
  const options: Intl.NumberFormatOptions = { style: "unit", unit, maximumFractionDigits: 1 };
  return {
    zh: new Intl.NumberFormat(FORMAT_LANGUAGES.zh, options),
    en: new Intl.NumberFormat(FORMAT_LANGUAGES.en, options),
  };
}

const KILOBYTES = unitFormats("kilobyte");
const MEGABYTES = unitFormats("megabyte");
const COUNTS: Words<Intl.NumberFormat> = {
  zh: new Intl.NumberFormat(FORMAT_LANGUAGES.zh),
  en: new Intl.NumberFormat(FORMAT_LANGUAGES.en),
};

function sizeText(bytes: number, say: Say): string {
  return bytes < BYTES_IN_MEGABYTE
    ? say(KILOBYTES).format(bytes / BYTES_IN_KILOBYTE)
    : say(MEGABYTES).format(bytes / BYTES_IN_MEGABYTE);
}

function lengthText(seconds: number, say: Say): string {
  const minutes = Math.round(seconds / SECONDS_IN_MINUTE);
  return minutes < 1 ? clockTime(seconds) : say(MINUTES_LONG)(minutes);
}

// The day a page says it was published, a day without a time, as the reader's calendar has it.
function publishedText(published: string, now: Date, say: Say): string {
  const [year = 0, month = 1, day = 1] = published.split("-").map(Number);
  const date = new Date(year, month - 1, day);
  return year === now.getFullYear()
    ? say(DAY_OF_THIS_YEAR).format(date)
    : say(DAY_OF_ANOTHER_YEAR).format(date);
}

function Kind({ children }: { children: string }) {
  return <span className="look-kind">{children}</span>;
}

// The parts of a line of what a look says of a thing, those it has, one after another.
function Parts({ parts }: { parts: (ReactNode | undefined)[] }) {
  const given = parts.filter((part) => part !== undefined && part !== "");
  if (given.length === 0) {
    return null;
  }
  return (
    <p className="look-meta">
      {given.map((part, at) => (
        <span key={at}>
          {at > 0 && PARTS_APART}
          {part}
        </span>
      ))}
    </p>
  );
}

function LookHead({ kind, host }: { kind: string; host: string }) {
  return (
    <p className="look-head">
      <Kind>{kind}</Kind>
      <span className="look-host" dir="auto">
        {host}
      </span>
    </p>
  );
}

// A web article: its site, what it is called, when, how long where its words were counted, and
// how it begins.
export function ArticlePreview({ look }: { look: ArticleLook }) {
  const say = useWords();
  const now = useNow();
  return (
    <div className="look-card">
      <LookHead kind={say(ARTICLE)} host={look.host} />
      <h3 className="look-title" dir="auto">
        {look.title}
      </h3>
      <Parts
        parts={[
          look.site ?? undefined,
          look.published === null ? undefined : publishedText(look.published, now, say),
          look.words === null || look.words === 0
            ? undefined
            : say(WORDS_HELD)(say(COUNTS).format(look.words)),
        ]}
      />
      {look.lead !== "" && (
        <p className="look-lead" dir="auto">
          {look.lead}
        </p>
      )}
    </div>
  );
}

// A PDF or a recording: its name, and what its server or its page says of its size, its length
// and what it belongs to.
export function FilePreview({ look }: { look: PdfLook | RecordingLook }) {
  const say = useWords();
  const recording = look.kind === "recording" ? look : undefined;
  return (
    <div className="look-card">
      <LookHead kind={say(recording === undefined ? PDF : RECORDING)} host={look.host} />
      <h3 className="look-title" dir="auto">
        {look.name}
      </h3>
      <Parts
        parts={[
          recording?.channel ?? undefined,
          recording?.duration == null ? undefined : lengthText(recording.duration, say),
          look.size === null ? undefined : sizeText(look.size, say),
        ]}
      />
    </div>
  );
}

// The day of a feed's latest entry that says when it was published, as the feed's line says it;
// none where no entry says.
function latestOf(entries: LatestEntry[], now: Date, say: Say): ReactNode | undefined {
  const published = entries.find((entry) => entry.published !== null)?.published;
  return published == null ? undefined : (
    <>
      {say(LATEST_ON)}
      <Moment at={published} told={toldDay(published, now, say)} />
    </>
  );
}

// A feed: what it follows, its site, its name and its latest entries, the newest first, each by
// its title and day, with the press that reads it.
export function FollowablePreview({
  followable,
  entryPress,
}: {
  followable: FollowableLook;
  entryPress: (entry: LatestEntry) => ReactNode;
}) {
  const say = useWords();
  const now = useNow();
  return (
    <div className="look-card">
      <LookHead kind={say(FOLLOWING_NAMES[followable.following])} host={followable.host} />
      <h3 className="look-title" dir="auto">
        {followable.name}
      </h3>
      <Parts parts={[latestOf(followable.entries, now, say)]} />
      {followable.entries.length === 0 ? (
        <p className="look-meta">{say(NO_ENTRIES)}</p>
      ) : (
        <ul className="look-entries" aria-label={say(ENTRIES)}>
          {followable.entries.map((entry) => (
            <li key={entry.address}>
              <div className="look-entry-text">
                <a href={entry.address} target="_blank" rel="noreferrer" dir="auto">
                  {entry.title}
                </a>
                {entry.published !== null && (
                  <p className="look-meta">
                    <Moment at={entry.published} told={toldDay(entry.published, now, say)} />
                  </p>
                )}
              </div>
              {entryPress(entry)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// The feed of the site of a page looked at, or the list, show or channel of a recording, as a line
// under it: that it can be subscribed to, its name and its latest day, with the press that
// subscribes.
export function SiteFollowing({
  followable,
  press,
}: {
  followable: FollowableLook;
  press: ReactNode;
}) {
  const say = useWords();
  const now = useNow();
  return (
    <div className="look-card look-site">
      <div className="look-text">
        <h3 className="look-site-title">{say(FOLLOWABLE_BESIDE[followable.following])}</h3>
        <Parts
          parts={[<bdi key="name">{followable.name}</bdi>, latestOf(followable.entries, now, say)]}
        />
      </div>
      {press}
    </div>
  );
}
