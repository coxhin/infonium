import { pageLink } from "./client";

// The frame a kept page is shown in, so that the app hears what happens in it. The page keeps
// infonium's origin there, so that the app can reach into it, and may run no scripts. Safari's
// engine, which browsers on an iPhone have too, runs no listener on a document that may run no
// scripts, not even one the app put there, and so tells the app nothing of it: no press, no
// selection, and not that the page has been parsed. In such an engine alone the frame allows
// scripts, and the page is asked for as one that is heard, whose own sandbox then allows them
// too. That none of its scripts runs is left there to the policy it is served with and carries,
// and to the service, which takes them out of it. Whether an engine is such a one is tried on an
// empty frame, once, so that a Safari that hears as the others do gets the frame they get.

const OWN_ORIGIN = "allow-same-origin";
const SCRIPTS = "allow-scripts";
const TRIAL = "infonium-trial";

let heard: boolean | undefined;

function hearsWithoutScripts(): boolean {
  if (heard === undefined) {
    const frame = document.createElement("iframe");
    frame.setAttribute("sandbox", OWN_ORIGIN);
    frame.hidden = true;
    document.body.append(frame);
    const page = frame.contentDocument;
    // Where it cannot be tried, the page gets the frame that allows less.
    let told = page === null;
    page?.addEventListener(TRIAL, () => {
      told = true;
    });
    page?.dispatchEvent(new Event(TRIAL));
    frame.remove();
    heard = told;
  }
  return heard;
}

// Where the frame gets an item's page from, and what it allows the page. The two go together: a
// page runs no scripts that its frame or the headers it is served with do not allow.
export function pageFrame(itemId: string): { src: string; sandbox: string } {
  return hearsWithoutScripts()
    ? { src: pageLink(itemId, false), sandbox: OWN_ORIGIN }
    : { src: pageLink(itemId, true), sandbox: `${OWN_ORIGIN} ${SCRIPTS}` };
}
