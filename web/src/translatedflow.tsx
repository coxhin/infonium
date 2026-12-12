import {
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  type CSSProperties,
  type MouseEvent,
} from "react";
import { percent, type AreaText, type Box } from "./areas";
import { MarkedText } from "./blocks";
import { TRANSLATION_ARRIVING, useComingIn } from "./comingin";
import { leadingRatioOf, type Setting } from "./fitting";
import { acrossWidth, cqw } from "./flowlengths";
import { edgesOf, type Flow } from "./flows";
import type { Colours } from "./pagedrawing";
import { Comparing } from "./pagecomparison";
import { useSelectedBlock, type MarkState, type SelectionDrawing } from "./pagemarking";
import { useWords, type Words } from "./words";

// A flow of a page's translation as it is drawn: its paper, its areas and what a press on it
// does.

// How long a press waits, in milliseconds, to be told from the first of a double press.
const DOUBLE_PRESS = 250;
const EXPAND: Words = { zh: "展开译文", en: "Show the full translation" };
const COLLAPSE: Words = { zh: "收起译文", en: "Collapse the translation" };
const REVEALING: Words = {
  zh: "查看这段的原文",
  en: "Show this paragraph in the source",
};

// Whether a block's translation comes onto the pages in the drawing its areas are first drawn
// in: as it arrives while the pages are watched, or as a setting shows it then (pagesview.tsx
// tells). Its areas then fade in over the paper laid for them, which hides the source's lines at
// once. Areas drawn as their page comes near, or as their view comes back, come in with their
// page, as the page's own print does.
export const Arriving = createContext<(blockNumber: number) => boolean>(() => false);

// A drag that selects words ends in a click too, and a double press begins with one.
function useSinglePress(act: (anchor: HTMLElement, pointerY: number) => void) {
  const turning = useRef<number>(undefined);
  useEffect(() => () => window.clearTimeout(turning.current), []);
  return (event: MouseEvent<HTMLElement>) => {
    event.stopPropagation();
    const { currentTarget: anchor, clientY } = event;
    window.clearTimeout(turning.current);
    if (event.detail > 1) {
      return;
    }
    turning.current = window.setTimeout(() => {
      const selection = getSelection();
      const selects =
        selection !== null &&
        !selection.isCollapsed &&
        selection.containsNode(anchor, true) &&
        selection.toString().trim() !== "";
      if (!selects && anchor.isConnected && anchor.matches('[role="button"]')) {
        act(anchor, clientY);
      }
    }, DOUBLE_PRESS);
  };
}

// One area of a flow: it begins at its own left side and runs to the flow's right, after the
// gap its room leaves above it and the shares of spare room the gap takes. Its text is set at
// its print's size times its flow's step, led as its flow's leading says of its print.
function TranslatedArea({
  text,
  flow,
  index,
  shape,
  spacing,
  colours,
  ragged,
  cited,
  marked,
  drawing,
}: {
  text: AreaText;
  flow: Flow;
  index: number;
  shape: number;
  spacing: number;
  colours: Colours | undefined;
  ragged: boolean;
  // Whether the area holds the translation of the first line pointed at on its page.
  cited: boolean;
  // How the strongest of the highlights that run through the area's block is drawn, if any
  // does; and the selection, which the area is drawn in where it takes text of its block.
  marked: MarkState | undefined;
  drawing: SelectionDrawing;
}) {
  const say = useWords();
  const { check, number } = useContext(Comparing);
  const compared = number === text.blockNumber;
  const pressed = useSinglePress((anchor, pointerY) =>
    check?.({ number: text.blockNumber, anchor, pointerY }),
  );
  const selected = useSelectedBlock(drawing, text.blockNumber);
  const arrives = useContext(Arriving);
  const arriving = useComingIn(TRANSLATION_ARRIVING);
  useLayoutEffect(() => {
    if (arrives(text.blockNumber)) {
      arriving.begin();
    }
  }, []);
  const { area, piece } = text;
  const size = area.vertical ? area.typeset.size : area.typeset.size * shape;
  const ratio = leadingRatioOf(text, spacing);
  const gap = acrossWidth(flow, flow.gaps[index] ?? 0, shape);
  const style = {
    "--size": cqw(size),
    // A piece cut out of a line takes the flow's sides.
    marginInlineStart:
      area.vertical || flow.pieces.has(text.key) ? undefined : cqw(area.room.left - flow.room.left),
    marginBlockStart: `calc(${cqw(gap)} + var(--share) * ${flow.weights[index] ?? 0})`,
    lineHeight: `calc(var(--leading) * ${ratio})`,
    color: colours?.ink,
  } as CSSProperties;
  return (
    <div
      ref={arriving.carrier}
      className={[
        "area",
        marked !== undefined ? "marked" : "",
        selected ? "selected" : "",
        arriving.className,
      ]
        .filter(Boolean)
        .join(" ")}
      data-mark={marked}
      style={style}
      data-block-translated={text.blockNumber}
      data-kind={text.kind}
      data-compared={compared ? "" : undefined}
      role={check ? "button" : undefined}
      tabIndex={check ? 0 : undefined}
      title={check ? say(REVEALING) : undefined}
      aria-expanded={check ? compared : undefined}
      aria-haspopup={check ? "dialog" : undefined}
      onClick={check ? pressed : undefined}
      onKeyDown={
        check
          ? (event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.stopPropagation();
                event.preventDefault();
                check({ number: text.blockNumber, anchor: event.currentTarget });
              }
            }
          : undefined
      }
      data-ragged={ragged ? "" : undefined}
      data-cited={cited ? "" : undefined}
    >
      {text.marker !== undefined && <span className="marker">{text.marker}</span>}
      <MarkedText text={piece.text} marks={piece.marks} />
    </div>
  );
}

// A flow of areas set as one run of text over the paper of its room. Pressing a cut flow or
// focusing it shows its text whole. The original of one paragraph can be
// checked independently of the others, without disturbing the fitting.
export function TranslatedFlow({
  flow,
  setting,
  open,
  onTurn,
  onFocused,
  ragged,
  shape,
  spacing,
  colours,
  cited,
  markedBlocks,
  drawing,
}: {
  flow: Flow;
  setting: Setting;
  open: boolean;
  onTurn: (flow: Flow) => void;
  // Told when the flow takes the keyboard's focus, and when it gives it up while it stays on
  // show.
  onFocused: (flow: Flow | undefined) => void;
  ragged: ReadonlySet<string>;
  shape: number;
  spacing: number;
  colours: ReadonlyMap<string, Colours>;
  cited: string | undefined;
  markedBlocks: ReadonlyMap<number, MarkState>;
  drawing: SelectionDrawing;
}) {
  const pressed = useSinglePress(() => onTurn(flow));
  const { room } = flow;
  const paper = colours.get(flow.key)?.paper;
  const place: Box = flow.vertical
    ? { ...room, left: room.left - setting.growth, width: room.width + setting.growth }
    : { ...room, height: room.height + setting.growth };
  // The paper is laid in the colour of the page's, and its edge in a part of the body's size.
  const paperStyle = (box: Box) => ({
    left: percent(box.left),
    top: percent(box.top),
    width: percent(box.width),
    height: percent(box.height),
    "--body": cqw(acrossWidth(flow, flow.print.size, shape)),
    backgroundColor: paper,
    "--paper": paper,
  });
  const edges = edgesOf(flow, setting.growth);
  const style = {
    ...paperStyle(place),
    "--edge-top": edges.top ? undefined : 0,
    "--edge-foot": edges.foot ? undefined : 0,
    "--leading": setting.leading,
    "--step": setting.step,
    "--share": cqw(acrossWidth(flow, setting.share, shape)),
  } as CSSProperties;
  // In single-page comparison each paragraph has its own press. Give the cut
  // mark its own button too, so the reader can still expand and fold the column.
  const say = useWords();
  const { check } = useContext(Comparing);
  const pressable = setting.cut && !check;
  return (
    <>
      <div
        className={flow.vertical ? "flow vertical" : "flow"}
        style={style}
        data-leading={setting.leading.toFixed(2)}
        data-step={setting.step.toFixed(2)}
        data-cut={setting.cut ? "" : undefined}
        data-open={open ? "" : undefined}
        data-bare={edges.top && edges.foot ? undefined : ""}
        tabIndex={pressable ? 0 : undefined}
        role={pressable ? "button" : undefined}
        aria-pressed={pressable ? open : undefined}
        onClick={pressable ? pressed : undefined}
        onKeyDown={
          pressable
            ? (event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  onTurn(flow);
                }
              }
            : undefined
        }
        onFocus={() => onFocused(flow)}
        onBlur={(event) => {
          // A flow taken off the page loses the focus too; only one still on show gave it up.
          const left = event.currentTarget;
          queueMicrotask(() => {
            if (left.isConnected) {
              onFocused(undefined);
            }
          });
        }}
      >
        {setting.cut && check && (
          <button
            className="cut-mark"
            aria-label={say(open ? COLLAPSE : EXPAND)}
            aria-expanded={open}
            onClick={() => onTurn(flow)}
          >
            {open ? "▴" : "…▾"}
          </button>
        )}
        {flow.texts.map((text, index) => (
          <TranslatedArea
            key={text.key}
            text={text}
            flow={flow}
            index={index}
            shape={shape}
            spacing={spacing}
            colours={colours.get(text.key)}
            ragged={ragged.has(text.key)}
            cited={cited === text.key}
            marked={markedBlocks.get(text.blockNumber)}
            drawing={drawing}
          />
        ))}
      </div>
      {flow.tails.map((tail, index) => (
        <div
          key={index}
          className="paper"
          aria-hidden
          style={paperStyle(tail) as CSSProperties}
        />
      ))}
    </>
  );
}
