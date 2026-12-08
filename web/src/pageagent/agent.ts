import { HELLO, type Hello } from "../pagemessages";

// infonium's one script in a kept page, which the service writes into the page's head: what the
// reader does in the page through it, as the page's origin is not the reader's.

// The attribute by which the page's root names its item (blockholders.PAGE_ATTRIBUTE).
const PAGE_ATTRIBUTE = "data-infonium-page";
// The agent knows nothing of the origin of the frame's parent, which hears its hello alone.
const ANY_ORIGIN = "*";

const hello: Hello = {
  kind: HELLO,
  item: document.documentElement.getAttribute(PAGE_ATTRIBUTE),
};
parent.postMessage(hello, ANY_ORIGIN);
