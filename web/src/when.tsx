import { useEffect, useState } from "react";
import { FORMAT_LANGUAGES, useWords, type Say, type Words } from "./words";

// Times as a reader says them: by minutes and hours near the present, by the day and the time of
// day further off; and the exact time, for the pointer to find on the words.

const MINUTE_MS = 60_000;
const DAY_MS = 24 * 60 * MINUTE_MS;
// Within this many minutes of the present, a time is told by how many minutes ago or ahead it
// is; within this many hours before the present, on the same day, by how many hours ago.
const MINUTES_TOLD = 60;
const HOURS_TOLD = 6;
// How often the words of a time are told again, as the present moves on.
const RETELL_MS = 30_000;

// How each language writes a date, with its own options where it writes one otherwise.
function dateFormats(options: Words<Intl.DateTimeFormatOptions>): Words<Intl.DateTimeFormat> {
  return {
    zh: new Intl.DateTimeFormat(FORMAT_LANGUAGES.zh, options.zh),
    en: new Intl.DateTimeFormat(FORMAT_LANGUAGES.en, options.en),
  };
}

const CLOCK_OPTIONS: Intl.DateTimeFormatOptions = {
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
};
// The time of day: 14:05.
export const CLOCK = dateFormats({ zh: CLOCK_OPTIONS, en: CLOCK_OPTIONS });
// A day of this year: 11月20日, 20 Nov.
export const DAY_OF_THIS_YEAR = dateFormats({
  zh: { month: "long", day: "numeric" },
  en: { day: "numeric", month: "short" },
});
// A day of another year: 2025年3月1日, 1 Mar 2025.
export const DAY_OF_ANOTHER_YEAR = dateFormats({
  zh: { dateStyle: "long" },
  en: { dateStyle: "medium" },
});
const EXACT_OPTIONS: Intl.DateTimeFormatOptions = { dateStyle: "long", timeStyle: "medium" };
const EXACT = dateFormats({ zh: EXACT_OPTIONS, en: EXACT_OPTIONS });
// The days next to today that a language has a word for, by how far they lie from it.
const NEAR_DAYS: Words<ReadonlyMap<number, string>> = {
  zh: new Map([
    [-2, "前天"],
    [-1, "昨天"],
    [0, "今天"],
    [1, "明天"],
    [2, "后天"],
  ]),
  en: new Map([
    [-1, "yesterday"],
    [0, "today"],
    [1, "tomorrow"],
  ]),
};
const JUST_NOW: Words = { zh: "刚刚", en: "just now" };
const IN_A_MOMENT: Words = { zh: "马上", en: "in a moment" };
const MINUTES_AGO: Words<(minutes: number) => string> = {
  zh: (minutes) => `${minutes} 分钟前`,
  en: (minutes) => (minutes === 1 ? "1 minute ago" : `${minutes} minutes ago`),
};
const MINUTES_AHEAD: Words<(minutes: number) => string> = {
  zh: (minutes) => `${minutes} 分钟后`,
  en: (minutes) => (minutes === 1 ? "in 1 minute" : `in ${minutes} minutes`),
};
const HOURS_AGO: Words<(hours: number) => string> = {
  zh: (hours) => `${hours} 小时前`,
  en: (hours) => (hours === 1 ? "1 hour ago" : `${hours} hours ago`),
};

// The number of the day a moment falls on, where the reader is.
function dayNumber(date: Date): number {
  return Math.floor((date.getTime() - date.getTimezoneOffset() * MINUTE_MS) / DAY_MS);
}

function dayText(date: Date, now: Date, say: Say): string {
  return date.getFullYear() === now.getFullYear()
    ? say(DAY_OF_THIS_YEAR).format(date)
    : say(DAY_OF_ANOTHER_YEAR).format(date);
}

// How long ago or how soon, where that is less than an hour or a few hours ago; otherwise
// nothing.
function apartText(date: Date, now: Date, say: Say): string | undefined {
  const apart = date.getTime() - now.getTime();
  const minutes = Math.round(Math.abs(apart) / MINUTE_MS);
  if (minutes < 1) {
    return say(apart < 0 ? JUST_NOW : IN_A_MOMENT);
  }
  if (minutes < MINUTES_TOLD) {
    return say(apart < 0 ? MINUTES_AGO : MINUTES_AHEAD)(minutes);
  }
  const hours = Math.floor(minutes / MINUTES_TOLD);
  return apart < 0 && hours <= HOURS_TOLD && dayNumber(date) === dayNumber(now)
    ? say(HOURS_AGO)(hours)
    : undefined;
}

// A moment with its time of day: 10 分钟前, 3 小时前, 明天 08:30, 11月20日 14:05; in English
// 10 minutes ago, tomorrow 08:30, 20 Nov 14:05.
function toldMoment(date: Date, now: Date, say: Say): string {
  const apart = apartText(date, now, say);
  if (apart !== undefined) {
    return apart;
  }
  const near = say(NEAR_DAYS).get(dayNumber(date) - dayNumber(now));
  return `${near ?? dayText(date, now, say)} ${say(CLOCK).format(date)}`;
}

// A moment that has come, as when a poll was made. The service's clock and the browser's may
// differ by a little, so a moment the service says has come is never told as ahead.
export function toldPast(at: string, now: Date, say: Say): string {
  return toldMoment(new Date(Math.min(Date.parse(at), now.getTime())), now, say);
}

// A moment to come, as when a poll is due; one that is overdue is told as coming now.
export function toldAhead(at: string, now: Date, say: Say): string {
  return toldMoment(new Date(Math.max(Date.parse(at), now.getTime())), now, say);
}

// A calendar day carries no time or zone. Parsing it as UTC would move it to
// yesterday for readers west of Greenwich and invent a time on hover.
function calendarDay(at: string): Date | undefined {
  return /^\d{4}-\d{2}-\d{2}$/.test(at) ? new Date(at + "T12:00:00") : undefined;
}

// The day a thing came out, with its time of day only while that is recent: 3 小时前,
// 昨天 14:05, 11月20日, 2025年3月1日; in English 3 hours ago, yesterday 14:05, 20 Nov, 1 Mar 2025.
export function toldDay(at: string, now: Date, say: Say): string {
  const day = calendarDay(at);
  if (day !== undefined) {
    return dayText(day, now, say);
  }
  const date = new Date(Math.min(Date.parse(at), now.getTime()));
  const apart = apartText(date, now, say);
  if (apart !== undefined) {
    return apart;
  }
  const near = say(NEAR_DAYS).get(dayNumber(date) - dayNumber(now));
  return near === undefined ? dayText(date, now, say) : `${near} ${say(CLOCK).format(date)}`;
}

// Give memoised item rows the two strings separately so an unchanged date
// does not redraw a row every time the list checks the clock.
export function publicationProps(at: string | null | undefined, now: Date | undefined, say: Say) {
  return at == null || now === undefined ? {} : { published: at, publishedText: toldDay(at, now, say) };
}

export function exactTime(at: string, say: Say): string {
  const day = calendarDay(at);
  return day === undefined ? say(EXACT).format(new Date(at)) : say(DAY_OF_ANOTHER_YEAR).format(day);
}

// The present, as the component is drawn; it is drawn again every half minute at least, so that
// what is told of a time stays true.
export function useNow(): Date {
  const [, setTold] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setTold((before) => before + 1), RETELL_MS);
    return () => clearInterval(timer);
  }, []);
  return new Date();
}

// A time as a reader says it, with the exact time on hover.
export function Moment({ at, told }: { at: string; told: string }) {
  const say = useWords();
  return (
    <time dateTime={at} title={exactTime(at, say)}>
      {told}
    </time>
  );
}
