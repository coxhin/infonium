import { useId } from "react";
import { Adding } from "./adding";
import type { Browsing } from "./browsing";
import type { ItemEntry, Subscription } from "./client";
import { Interruption } from "./interruption";
import { readScopeAddress } from "./links";
import { LayerBar } from "./phone";
import type { Selection } from "./sidebarselection";
import { Sign } from "./signs";
import { moveSpace } from "./spaces";
import { turnInto, useUnaddressed } from "./stepping";
import { SubscribeForm, SubscribingHint } from "./subscriptions";
import { useWords, type Words } from "./words";
import "./importlayer.css";

const IMPORT: Words = { zh: "导入", en: "Import" };
const SUBSCRIBE: Words = { zh: "订阅", en: "Subscribe" };
const IMPORT_HINT: Words = {
  zh: "粘贴一篇文章、PDF、视频或播客的网址，或上传一个文件。",
  en: "Paste the address of an article, a PDF, a video or a podcast, or upload a file.",
};
const SUBSCRIBE_INSTEAD: Words = {
  zh: "订阅一个网站、播客或频道",
  en: "Subscribe to a site, a podcast or a channel",
};

// The reading tab's layer of its own on the phone, which its ＋ opens above the first: the import,
// by an address or a file, as a list of the reading space takes it, and under it the way to the
// form that subscribes, which shows in the import's place. What was imported opens, a layer
// further in; a subscription made is selected, and its list opens. Neither is put in a folder:
// the layer is opened from no list.
export function ImportLayer({
  browsing,
  onImported,
}: {
  browsing: Browsing;
  onImported: (entry: ItemEntry) => void;
}) {
  const say = useWords();
  const titleId = useId();
  const subscribing = useUnaddressed() === "subscribe";
  const { subscriptions } = browsing;

  function opened(selection: Selection) {
    browsing.select(selection);
    moveSpace(readScopeAddress(selection), "push");
  }

  function subscribed(subscription: Subscription) {
    void browsing.subscribed(subscription, false);
    moveSpace(
      readScopeAddress({ kind: "subscription", subscriptionId: subscription.id }),
      "push",
    );
  }

  return (
    <section className="import-layer" aria-labelledby={titleId}>
      <LayerBar to="home" />
      <h2 id={titleId} className="layer-title" tabIndex={-1}>
        {say(subscribing ? SUBSCRIBE : IMPORT)}
      </h2>
      {subscribing ? (
        <div className="import-body">
          <SubscribeForm onSubscribed={subscribed} />
          {subscriptions.interrupted && <Interruption refusal={subscriptions.refusal} />}
          {subscriptions.loaded.state === "ready" && subscriptions.loaded.value.length === 0 && (
            <SubscribingHint />
          )}
        </div>
      ) : (
        <div className="import-body">
          <p className="import-hint">{say(IMPORT_HINT)}</p>
          <Adding
            shown
            importInto={undefined}
            placer={browsing.placer}
            onImported={onImported}
            onOpenFolder={(folderId) => opened({ kind: "folder", folderId })}
          />
          <button className="bare import-subscribe" onClick={() => turnInto("subscribe")}>
            {say(SUBSCRIBE_INSTEAD)}
            <Sign of="onward" />
          </button>
        </div>
      )}
    </section>
  );
}
