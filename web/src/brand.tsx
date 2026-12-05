import "./brand.css";
import "./heard.css";

// The app's mark, a hippo looking over an open book, and its name beside it. The mark is not
// heard: the name says what it says, and where the mark alone is shown it is heard still.
//
// The drawing is the logo's (docs/logo.svg), with lines 44 units wide where the logo's are 35, so
// that they hold at the mark's height, and the spine grown with them. The window's icon
// (public/favicon.svg) is the same drawing with lines heavier still, for 16 pixels.

// The hippo's centre lines: its outline from the left cheek round the ears and the head to the
// right back, its left back, brow, eyes and nostrils.
const HIPPO = [
  "M297.5 438.1C299.9 417.1 305.3 398.4 314.1 380.4C319.4 369.6 315.7 356.8 306.3 349.2C280.9 328.9 272.7 300.3 285.4 273.1C301.2 239.2 360.4 228.0 411.6 276.9C416.7 281.9 423.9 284.3 430.9 283.0C475.4 274.9 515.9 275.5 554.1 281.4C565.5 283.2 575.9 275.8 580.2 265.1C593.8 231.3 625.2 215.4 655.0 224.7C689.0 235.3 693.8 282.3 656.5 315.7C646.1 325.0 643.6 341.0 652.8 351.6C674.7 377.1 690.0 404.4 699.9 434.5C702.2 441.4 707.8 446.8 714.8 448.8C778.8 467.2 820.0 509.9 820.0 572.3C820.0 594.3 815.6 610.8 809.0 622.9",
  "M307.0 397.3C184.2 429.3 118.2 504.1 107.2 594.3C103.2 627.5 102.8 654.8 105.0 677.9",
  "M410.8 501.9C372.3 528.3 347.0 561.3 341.5 605.3",
  "M472.4 427.1C473.1 436.6 473.9 446.2 474.6 455.7",
  "M627.5 413.9C628.6 423.4 629.7 433.0 630.8 442.5",
  "M545.0 596.5C545.4 606.0 545.7 615.6 546.1 625.1",
  "M732.0 574.5C732.0 584.0 732.0 593.6 732.0 603.1",
];
// The pages, over the foot of the hippo's lines, and the spine's centre line under them.
const PAGES =
  "M62.0 754.4L70.8 739.0C174.1 701.4 189.7 648.4 294.1 648.4C376.9 648.4 456.8 681.6 512.0 742.9C567.2 681.6 647.1 648.4 729.9 648.4C834.3 648.4 849.9 701.4 953.2 739.0L962.0 754.4C816.8 774.4 635.4 750.4 512.0 797.9C388.6 750.4 207.2 774.4 62.0 754.4Z";
const SPINE = "M62.0 754.4C207.2 774.4 388.6 750.4 512.0 797.9C635.4 750.4 816.8 774.4 962.0 754.4";

export function Brand({ shown = "both" }: { shown?: "both" | "mark" | "name" }) {
  return (
    <span className="brand">
      {shown !== "name" && (
        <svg className="brand-mark" viewBox="35 200.1 954.1 624.9" aria-hidden="true">
          <g
            className="brand-hippo"
            fill="none"
            strokeWidth={44}
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            {HIPPO.map((d) => (
              <path key={d} d={d} />
            ))}
          </g>
          <path className="brand-pages" d={PAGES} />
          <path
            className="brand-spine"
            d={SPINE}
            fill="none"
            strokeWidth={54.1}
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      )}
      <span className={shown === "mark" ? "heard" : "brand-name"}>infonium</span>
    </span>
  );
}
