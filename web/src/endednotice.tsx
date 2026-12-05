import { goToEntrance } from "./account";
import { SIGN_IN_ENDED } from "./commonwords";
import { showNote } from "./notes";
import { useWords, type Words } from "./words";
import "./endednotice.css";

// What the page says where its session ended while a note held text not kept: that the sign-in
// ended, or for one person that infonium now asks to sign in; that the page keeps nothing more,
// and the text is still on the page to copy; a press that shows the note, and one that goes to
// the entrance, the text given up. It is held at the top of the window and leaves the rest of
// the page to be used, the note's text to be selected.

const SIGN_IN_ASKED: Words = {
  zh: "infonium 现在要先登录",
  en: "infonium now asks you to sign in",
};
const KEPT_NO_MORE: Words = {
  zh: "这一页不会再保存任何改动。没保存的笔记还在这一页上，可以选中后复制；离开这一页，它就没了。",
  en: "This page keeps nothing more. The note that is not kept is still on this page, to select and copy; leaving the page loses it.",
};
const SHOW_NOTE: Words = { zh: "显示这篇笔记", en: "Show the note" };
const TO_ENTRANCE: Words = { zh: "去登录", en: "Go to sign in" };

export function EndedNotice({ forAccount, noteId }: { forAccount: boolean; noteId: string }) {
  const say = useWords();
  return (
    <section className="ended-notice" role="alert">
      <p className="ended-notice-heading">{say(forAccount ? SIGN_IN_ENDED : SIGN_IN_ASKED)}</p>
      <p className="ended-notice-line">{say(KEPT_NO_MORE)}</p>
      <div className="ended-notice-actions">
        <button onClick={() => showNote(noteId)}>{say(SHOW_NOTE)}</button>
        <button className="primary" onClick={goToEntrance}>
          {say(TO_ENTRANCE)}
        </button>
      </div>
    </section>
  );
}
