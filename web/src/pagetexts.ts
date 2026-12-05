import { layoutOf, type AreaText, type Layout } from "./areas";

// What a page is told of its translation: the areas set over it, and what the document tells of
// every page, from which the page's columns, its body print and its leadings are worked out; and
// the tag of the language the translation is in, whose face it is set in.
export type PageTexts = {
  areas: AreaText[];
  layout: Layout;
  unspaced: boolean;
  lang: string | undefined;
};

export const NO_PAGE_TEXTS: PageTexts = {
  areas: [],
  layout: layoutOf([]),
  unspaced: false,
  lang: undefined,
};

// What each page of a document was last given, by the document's layout: a page whose areas
// are the very ones it was given before is given the same again, so that it is not set again
// when a translation under way is read again and its blocks are the same.
const pagesGiven = new WeakMap<Layout, Map<number, PageTexts>>();

export function pageTextsOf(
  onPages: Map<number, AreaText[]>,
  layout: Layout,
  unspaced: boolean,
  lang: string | undefined,
): Map<number, PageTexts> {
  const before = pagesGiven.get(layout);
  const given = new Map<number, PageTexts>();
  onPages.forEach((areas, page) => {
    const kept = before?.get(page);
    const same =
      kept !== undefined &&
      kept.unspaced === unspaced &&
      kept.lang === lang &&
      kept.areas.length === areas.length &&
      kept.areas.every((area, index) => area === areas[index]);
    given.set(page, same ? kept : { areas, layout, unspaced, lang });
  });
  pagesGiven.set(layout, given);
  return given;
}
