import { useEffect, useRef, type ReactNode } from "react";
import type { Anchors, ItemDocument, ItemEntry, PagePlace } from "./client";
import { ORIGINAL } from "./commonwords";
import { itemTitle } from "./entry";
import { reasonOf } from "./loading";
import type { Marking } from "./marking";
import { PagesView } from "./pagesview";
import { Reader, showPassage, usePassageKept, type Playing } from "./reader";
import type { Setting } from "./setting";
import type { TranslationState } from "./translation";
import { WebpageView } from "./webpage";
import { isOneColumn } from "./windowwidth";
import type { Words } from "./words";
import type { ZoomKind } from "./zoom";

export const PDF_MEDIA_TYPE = "application/pdf";
const HTML_MEDIA_TYPE = "text/html";

// One act of pointing at a passage: made anew at every click, so that pointing at the same
// passage again leads there again. The passage is given by its anchors, one for each block it
// runs through. Each view works out where the passage lies in what it shows.
export type Pointed = { anchors: Anchors; workOpening?: boolean };

// The views there are. A view to come is named here, given an entry, and offered in viewsOf.
export type ViewName = "pages" | "text" | "webpage";

// What the reader tells every view: the item and its document, whether that is an earlier
// reading of it, what the switch is set to, the translation as far as it has come, the passage
// pointed at, the reader's highlights and how a selection is handed over, the recording's
// playing where there is one, and whether this view is the one on show.
export type ViewContext = {
  entry: ItemEntry;
  itemDocument: ItemDocument;
  earlier: boolean;
  setting: Setting;
  translation: TranslationState;
  pointed: Pointed | undefined;
  marking: Marking;
  playing: Playing | undefined;
  figurePlace?: PagePlace;
  onShowFigure: (place: PagePlace) => void;
  onShow: boolean;
  onLost: (reason: string) => void;
  // How many pages there are, once the view that shows them knows.
  onCounted: (pages: number) => void;
};

// A way the reader shows a source: named, called by its label, and drawn by its component, at a
// size the reader sets, but for a web page kept as it was, which has its own. One that shows the
// translation is the only kind for which a translation is asked for.
export type View = {
  name: ViewName;
  label: Words;
  showsTranslation: boolean;
  size?: ZoomKind;
  Draw: (context: ViewContext) => ReactNode;
};

// The document read from the source, in the words the switch asks for, with the reader's
// highlights drawn and a selection in it handed over. A passage pointed at is shown whole and
// brought into view at its start where it is on show once this view is on show, and is kept
// there while the translation arrives around it; where only the translation is asked for, it is
// shown again once its blocks' translation stands in place of their source, which it was shown in
// while the translation was on its way: it glows there, but is not brought into view again, for
// the reader may have scrolled away from it meanwhile. In one column the display choices keep
// the paragraph the reader was at when changing language, while the passage glows in its new words.
type ShownFor = { pointed: Pointed | undefined; onShow: boolean; setting: Setting };

function TextView({
  entry,
  itemDocument,
  earlier,
  setting,
  translation,
  pointed,
  marking,
  playing,
  onShow,
  onLost,
  onShowFigure,
}: ViewContext) {
  const remember = usePassageKept(pointed?.anchors[0], onShow, setting);
  const inTranslation =
    setting === "translation" &&
    pointed !== undefined &&
    pointed.anchors.every((anchor) => translation.blocks.has(anchor.block_number));
  const shownBefore = useRef<ShownFor>(undefined);
  useEffect(() => {
    const before = shownBefore.current;
    const bring =
      before === undefined ||
      before.pointed !== pointed ||
      before.onShow !== onShow ||
      (!isOneColumn() && before.setting !== setting);
    shownBefore.current = { pointed, onShow, setting };
    if (onShow && pointed !== undefined) {
      try {
        showPassage(pointed.anchors, bring);
        remember();
      } catch (error) {
        onLost(reasonOf(error));
      }
    }
  }, [pointed, onShow, setting, inTranslation]);
  return (
    <Reader
      entry={entry}
      title={itemTitle(entry)}
      itemDocument={itemDocument}
      earlier={earlier}
      setting={setting}
      translation={translation}
      pointed={pointed?.anchors}
      marking={marking}
      playing={playing}
      onShowFigure={onShowFigure}
      onShow={onShow}
    />
  );
}

const PAGES: View = {
  name: "pages",
  label: ORIGINAL,
  showsTranslation: true,
  size: "pages",
  Draw: PagesView,
};
const TEXT: View = {
  name: "text",
  label: { zh: "文本", en: "Text" },
  showsTranslation: true,
  size: "text",
  Draw: TextView,
};
const WEBPAGE: View = {
  name: "webpage",
  label: ORIGINAL,
  showsTranslation: true,
  Draw: WebpageView,
};

// The views of a source, as its document says what the source is, the first being the one
// the reader opens on. Every source has its text; a PDF also has its pages, and a web article
// the page it was read from.
export function viewsOf(itemDocument: ItemDocument): View[] {
  if (itemDocument.archive_url) return [TEXT];
  switch (itemDocument.media_type) {
    case PDF_MEDIA_TYPE:
      return [PAGES, TEXT];
    case HTML_MEDIA_TYPE:
      return [TEXT, WEBPAGE];
    default:
      return [TEXT];
  }
}
