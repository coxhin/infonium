import "./brand.css";

// The app's mark, a tile like a seal with three lines of text on it, and its name beside it. The
// mark is not heard: the name says what it says. The window's icon in index.html is the same
// drawing.
export function Brand() {
  return (
    <span className="brand">
      <svg className="brand-mark" viewBox="0 0 20 20" aria-hidden="true">
        <rect width="20" height="20" rx="4.5" />
        <path d="M5.5 6.5h9M5.5 10h9M5.5 13.5h5.5" />
      </svg>
      <span className="brand-name">infonium</span>
    </span>
  );
}
