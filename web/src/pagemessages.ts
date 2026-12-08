// What the reader and the agent of a kept page say to each other. The page stands in a frame of
// the reader's whose sandbox gives it an origin of its own, so the reader cannot reach into it, nor
// it into the reader: the two talk by messages alone. The agent says hello to the frame's parent
// once, as soon as it runs.

// The agent's first word, with the id of the item whose page it stands in, as the page's root
// names it, or none.
export const HELLO = "infonium-page-hello";
export type Hello = { kind: typeof HELLO; item: string | null };
