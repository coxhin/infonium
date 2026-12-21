import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from "react";
import type { Anchor, Anchors, Turn } from "./client";
import { ADD_TO_NOTE, CANCEL } from "./commonwords";
import { useComingIn, type Motion } from "./comingin";
import {
  Citations,
  citationNumbers,
  LostCitations,
  NUMBERS_APPEARING,
  Spent,
  type Citing,
} from "./citing";
import {
  answerWords,
  canAsk,
  DISCUSSION,
  scopeKey,
  useConversations,
  type Chat,
  type Conversations,
  type Pending,
  type Place,
  type Scope,
} from "./conversations";
import { RisenQuestion, useClosedOutOfSight } from "./menu";
import { ChatEffort, type ModelChoice } from "./modelchoice";
import { NOTE_GUTTER, NoteDown, statementTaking } from "./notedown";
import { plainWords } from "./statementwords";
import type { Seat } from "./seat";
import { ToSettings } from "./tosettings";
import { useOneColumn } from "./windowwidth";
import { useWords, type Words } from "./words";
import "./chat.css";
import "./heard.css";

export type ScopeKind = Scope["kind"];
const SCOPE_NAMES: Record<ScopeKind, Words> = {
  item: { zh: "本文", en: "This item" },
  library: { zh: "整个库", en: "Whole library" },
};
const INVITATIONS: Record<ScopeKind, Words> = {
  item: {
    zh: "可以查证原文，也可以讨论你的想法。原文内容附出处，延伸讨论会单独标明。",
    en: "Check a passage or discuss an idea. Claims about the source carry citations. Discussion is marked separately.",
  },
  library: {
    zh: "可以检索整个库，也可以结合库里的资料讨论。资料内容附出处，延伸讨论会单独标明。",
    en: "Search your library or discuss ideas across sources. Claims about the sources carry citations. Discussion is marked separately.",
  },
};
const PLACEHOLDERS: Record<ScopeKind, Words> = {
  item: { zh: "问这一篇…", en: "Ask about this item…" },
  library: { zh: "问整个库…", en: "Ask the whole library…" },
};
// A citation's quote, and under it the title of the item it lies in.
const QUOTED_FROM: Words<(quote: string, title: string) => string> = {
  zh: (quote, title) => `${quote}\n——《${title}》`,
  en: (quote, title) => `${quote}\n— “${title}”`,
};
const UNSOURCED: Words = {
  zh: "回答没有说这段引文出自哪一篇",
  en: "The answer does not say which item this citation is from.",
};
const NOTE_STATEMENT: Words = {
  zh: `${ADD_TO_NOTE.zh}：这句回答`,
  en: `${ADD_TO_NOTE.en}: this sentence of the answer`,
};
const NOTE_ANSWER: Words = {
  zh: `${ADD_TO_NOTE.zh}：整个回答`,
  en: `${ADD_TO_NOTE.en}: the whole answer`,
};
const SOURCES: Words = { zh: "出处：", en: "Sources: " };
const SENT_ONCE_READ: Words = {
  zh: "对话读完后发出…",
  en: "Sent once the conversation is read…",
};
const ANSWERING: Words = { zh: "正在回答…", en: "Answering…" };
const WRITING: Words = { zh: "正在写…", en: "Writing…" };
// The latest search of the library for an answer, numbered where it is not the first.
const SEARCHED: Words<(count: number, query: string) => string> = {
  zh: (count, query) => `${count === 1 ? "检索" : `第 ${count} 次检索`}：${query}`,
  en: (count, query) => `${count === 1 ? "Search" : `Search ${count}`}: ${query}`,
};
const THREAD: Words<(scope: string) => string> = {
  zh: (scope) => `对话：${scope}`,
  en: (scope) => `Chat: ${scope}`,
};
const READING_CONVERSATION: Words = { zh: "正在读取对话…", en: "Reading the conversation…" };
const CONVERSATION_UNREAD: Words = {
  zh: "读不到对话：",
  en: "The conversation could not be read: ",
};
const READ_AGAIN: Words = { zh: "重新读取", en: "Read again" };
const CLEAR: Words = { zh: "清空", en: "Clear" };
const CONFIRM_CLEARING: Words = { zh: "确认清空", en: "Confirm clearing" };
const CLEAR_ASKED: Words = { zh: "清空这段对话？", en: "Clear this conversation?" };
const CLEARING: Words = { zh: "正在清空…", en: "Clearing…" };
const QUESTION_BOX: Words<(scope: string) => string> = {
  zh: (scope) => `提问：${scope}`,
  en: (scope) => `Ask: ${scope}`,
};
const KEYS: Words = {
  zh: "Enter 发送 · Shift+Enter 换行",
  en: "Enter to send · Shift+Enter for a new line",
};
const SEND: Words = { zh: "发送", en: "Send" };
const ANSWER_AWAITED: Words = { zh: "回答中…", en: "Answering…" };
const SCOPES: Words = { zh: "对话的范围", en: "Chat scope" };
// How near the end, in pixels, the reader must be for the conversation to follow what is
// newest.
const FOLLOWING_SLACK = 24;
// The motion under which a question asked while its thread is on show arrives (chat.css): the
// keyframes of --arrive.
const QUESTION_ARRIVING: Motion = { className: "arriving", keyframes: "rise" };

// Where a cited passage is: in the document on show, which the reader shows, or in another
// item, which is then opened at it.
export type Opener = (itemId: string, anchors: Anchors) => void;

function Answer({
  turn,
  scope,
  citing,
  seat,
  onOpen,
}: {
  turn: Turn;
  scope: Scope;
  citing: Citing;
  seat: Seat | undefined;
  onOpen: Opener;
}) {
  const say = useWords();
  const { answer } = turn;
  const forNotes = useMemo(() => answerWords(turn, say), [turn, say]);
  const numberOf = useMemo(() => citationNumbers(answer.statements), [answer]);
  const sourceOf = (anchor: Anchor) =>
    answer.sources.find((source) => source.document === anchor.document_id);
  // The item a citation lies in: the conversation's own, or, in the library's, the item of the
  // source that holds the citation's document.
  const itemOf = (anchor: Anchor) =>
    scope.kind === "item" ? scope.itemId : sourceOf(anchor)?.item;

  function titleOf(anchor: Anchor): string {
    const source = sourceOf(anchor);
    return anchor.document_id === seat?.documentId || source === undefined
      ? anchor.quote
      : say(QUOTED_FROM)(anchor.quote, source.title);
  }

  function point(anchor: Anchor) {
    const source = sourceOf(anchor);
    // A passage of the item on show, even of a document it no longer shows, is looked for in
    // the reader, which says when it is not there. A passage of the item that is opening, whose
    // reader is not on show yet, is shown once it is.
    if (
      seat !== undefined &&
      (anchor.document_id === seat.documentId || source?.item === seat.itemId)
    ) {
      citing.point([anchor]);
    } else if (source === undefined) {
      citing.fail((say) => say(UNSOURCED));
    } else {
      onOpen(source.item, [anchor]);
    }
  }

  return (
    <div className="answer">
      {answer.statements.map((statement, statementIndex) => (
        <p key={statementIndex} className={NOTE_GUTTER}>
          {statement.basis === "discussion" && (
            <span className="discussion-label">{say(DISCUSSION)}</span>
          )}
          {statement.text}
          <Citations
            anchors={statement.anchors}
            numberOf={numberOf}
            citing={citing}
            titleOf={titleOf}
            onPoint={point}
          />
          <LostCitations statement={statement} citesAll={statement.basis === "source"} />
          <NoteDown
            taking={statementTaking(
              forNotes.slice(statementIndex, statementIndex + 1),
              itemOf,
              plainWords,
            )}
            label={say(NOTE_STATEMENT)}
            shape="mark"
          />
        </p>
      ))}
      {scope.kind === "library" && answer.sources.length > 0 && (
        <p className="sources">
          {say(SOURCES)}
          {answer.sources.map((source) => (
            <span key={source.document} title={source.title}>
              {source.title}
            </span>
          ))}
        </p>
      )}
      <div className="answer-foot">
        <Spent spent={answer} effort={answer.reasoning_effort} />
        <NoteDown
          taking={statementTaking(forNotes, itemOf, plainWords)}
          label={say(NOTE_ANSWER)}
        />
      </div>
    </div>
  );
}

function writingNote(pending: Pending): Words {
  if (!pending.sent) {
    return SENT_ONCE_READ;
  }
  return pending.statements.length === 0 ? ANSWERING : WRITING;
}

// The library may be searched many times for one answer, with long queries, so only the
// latest is shown, with how many there were; all of them are the line's title.
function Draft({ pending }: { pending: Pending }) {
  const say = useWords();
  const searches = pending.searches.length;
  const latest = pending.searches[searches - 1];
  return (
    <div className="answer draft" aria-busy="true">
      {latest !== undefined && (
        <p className="searched" title={pending.searches.join("\n")}>
          {say(SEARCHED)(searches, latest)}
        </p>
      )}
      {pending.statements.map((statement, statementIndex) => (
        <p key={statementIndex} className={NOTE_GUTTER}>
          {pending.discussion.includes(statementIndex) && (
            <span className="discussion-label">{say(DISCUSSION)}</span>
          )}
          {statement}
        </p>
      ))}
      <p className="writing">{say(writingNote(pending))}</p>
    </div>
  );
}

function Question({ children }: { children: ReactNode }) {
  return <p className="question">{children}</p>;
}

// The turns of a conversation, followed by the question being answered. It follows what is
// newest unless the reader has scrolled away from the end, and keeps its place while hidden.
// It starts at the place it was left at, and hands each new place back to be kept for when
// its item is opened again.
function Thread({
  chat,
  kind,
  shown,
  startPlace,
  onPlace,
  onRetry,
  children,
}: {
  chat: Chat;
  kind: ScopeKind;
  shown: boolean;
  startPlace: Place;
  onPlace: (place: Place) => void;
  onRetry: () => void;
  children: (turn: Turn) => ReactNode;
}) {
  const say = useWords();
  const scroller = useRef<HTMLDivElement>(null);
  const place = useRef(startPlace);
  const { conversation, pending } = chat;

  function moveTo(next: Place) {
    place.current = next;
    onPlace(next);
  }

  function scrolled() {
    const element = scroller.current;
    if (element !== null && shown) {
      moveTo({
        top: element.scrollTop,
        following:
          element.scrollHeight - element.scrollTop - element.clientHeight <= FOLLOWING_SLACK,
      });
    }
  }

  // A question just sent is followed whatever the reader was looking at. One sent while the
  // thread is on show arrives, with the answer that begins under it; one that is drawn again,
  // as the thread is shown or opened again, is there already.
  const asked = useRef(pending?.question);
  const arriving = useComingIn(QUESTION_ARRIVING);
  useLayoutEffect(() => {
    if (pending !== undefined && pending.statements.length === 0) {
      moveTo({ ...place.current, following: true });
    }
    if (pending !== undefined && pending.question !== asked.current) {
      arriving.begin();
    }
    asked.current = pending?.question;
  }, [pending?.question]);

  useLayoutEffect(() => {
    const element = scroller.current;
    if (element !== null && shown) {
      element.scrollTop = place.current.following ? element.scrollHeight : place.current.top;
    }
  });

  // An answer that has just arrived and is taller than the thread is shown from its question,
  // so that it is read from its start; the thread then stays there. One that arrives while the
  // thread is on show has its numbers appear.
  const heard = useRef(chat.heard);
  const appearing = useComingIn(NUMBERS_APPEARING);
  useLayoutEffect(() => {
    if (chat.heard !== heard.current) {
      appearing.begin();
    }
    const element = scroller.current;
    const arrived = element?.querySelector("article:last-of-type");
    if (
      chat.heard !== heard.current &&
      element !== null &&
      arrived instanceof HTMLElement &&
      shown &&
      place.current.following &&
      arrived.offsetHeight > element.clientHeight
    ) {
      element.scrollTop +=
        arrived.getBoundingClientRect().top - element.getBoundingClientRect().top;
      moveTo({ top: element.scrollTop, following: false });
    }
    heard.current = chat.heard;
  }, [chat.heard]);

  return (
    // The thread takes the focus so that it can be scrolled from the keyboard.
    <div
      className="thread"
      ref={scroller}
      onScroll={scrolled}
      tabIndex={0}
      role="region"
      aria-label={say(THREAD)(say(SCOPE_NAMES[kind]))}
    >
      {conversation.state === "loading" && (
        <p className="status">{say(READING_CONVERSATION)}</p>
      )}
      {conversation.state === "failed" && (
        <p className="status failed">
          {say(CONVERSATION_UNREAD)}
          {conversation.reason}{" "}
          <button className="quiet" onClick={onRetry}>
            {say(READ_AGAIN)}
          </button>
        </p>
      )}
      {conversation.state === "ready" &&
        conversation.value.turns.length === 0 &&
        pending === undefined && <p className="status">{say(INVITATIONS[kind])}</p>}
      {conversation.state === "ready" &&
        conversation.value.turns.map((turn, turnIndex, turns) => {
          const last = turnIndex === turns.length - 1;
          return (
            <article
              key={turnIndex}
              ref={last ? appearing.carrier : undefined}
              className={last ? appearing.className : undefined}
            >
              <Question>{turn.question}</Question>
              {children(turn)}
            </article>
          );
        })}
      {pending !== undefined && (
        <article ref={arriving.carrier} className={arriving.className}>
          <Question>{pending.question}</Question>
          <Draft pending={pending} />
        </article>
      )}
    </div>
  );
}

// 清空, asked for twice: in the press's place, or in one column in an action sheet over it.
function Forget({
  chat,
  scope,
  conversations,
  questionBox,
}: {
  chat: Chat;
  scope: Scope;
  conversations: Conversations;
  questionBox: RefObject<HTMLTextAreaElement | null>;
}) {
  const say = useWords();
  const forgetButton = useRef<HTMLButtonElement>(null);
  const cancelled = useRef(false);
  const oneColumn = useOneColumn();
  const empty = chat.conversation.state !== "ready" || chat.conversation.value.turns.length === 0;

  // The control that was pressed goes away, so the focus is put where the reader goes on.
  useLayoutEffect(() => {
    if (cancelled.current && chat.forgetting === "idle") {
      cancelled.current = false;
      forgetButton.current?.focus();
    }
  }, [chat.forgetting]);

  function cancel() {
    cancelled.current = true;
    conversations.setForgetting(scope, "idle");
  }

  function confirm() {
    questionBox.current?.focus();
    conversations.forget(scope);
  }

  switch (chat.forgetting) {
    case "idle":
    case "confirming":
      if (chat.forgetting === "idle" || oneColumn) {
        return (
          <>
            <button
              ref={forgetButton}
              className="quiet"
              disabled={empty || chat.pending !== undefined}
              onClick={() => conversations.setForgetting(scope, "confirming")}
            >
              {say(CLEAR)}
            </button>
            {chat.forgetting === "confirming" && (
              <RisenQuestion
                opener={forgetButton}
                label={say(CONFIRM_CLEARING)}
                onLeave={(refocus) =>
                  refocus ? cancel() : conversations.setForgetting(scope, "idle")
                }
              >
                <p>{say(CLEAR_ASKED)}</p>
                <div className="choices">
                  <button className="danger" onClick={confirm}>
                    {say(CLEAR)}
                  </button>
                </div>
              </RisenQuestion>
            )}
          </>
        );
      }
      return (
        <span
          className="confirm"
          role="group"
          aria-label={say(CONFIRM_CLEARING)}
          onKeyDown={(event) => event.key === "Escape" && cancel()}
        >
          {say(CLEAR_ASKED)}
          <button className="danger" onClick={confirm}>
            {say(CLEAR)}
          </button>
          <button className="quiet" autoFocus onClick={cancel}>
            {say(CANCEL)}
          </button>
        </span>
      );
    case "underway":
      return <span className="confirm">{say(CLEARING)}</span>;
  }
}

function Composer({
  chat,
  scope,
  conversations,
  questionBox,
}: {
  chat: Chat;
  scope: Scope;
  conversations: Conversations;
  questionBox: RefObject<HTMLTextAreaElement | null>;
}) {
  const say = useWords();
  function keyed(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter while an input method is composing picks a candidate; it sends nothing.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      conversations.ask(scope);
    }
  }

  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault();
        conversations.ask(scope);
      }}
    >
      {chat.problem !== undefined && (
        <p className="status failed" role="alert">
          {chat.problem(say)}
          <ToSettings reason={chat.problem(say)} />
        </p>
      )}
      <textarea
        ref={questionBox}
        aria-label={say(QUESTION_BOX)(say(SCOPE_NAMES[scope.kind]))}
        placeholder={say(PLACEHOLDERS[scope.kind])}
        rows={3}
        value={chat.typed}
        onChange={(event) => conversations.type(scope, event.target.value)}
        onKeyDown={keyed}
      />
      <div className="send">
        <small>{say(KEYS)}</small>
        <button disabled={!canAsk(chat)}>
          {say(chat.pending === undefined ? SEND : ANSWER_AWAITED)}
        </button>
      </div>
    </form>
  );
}

// One conversation: its turns, the control that clears them, and the box that asks.
function ChatScope({
  scope,
  shown,
  conversations,
  citing,
  seat,
  onOpen,
}: {
  scope: Scope;
  shown: boolean;
  conversations: Conversations;
  citing: Citing;
  seat: Seat | undefined;
  onOpen: Opener;
}) {
  const chat = conversations.chatOf(scope);
  const questionBox = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (shown) {
      conversations.read(scope);
    }
  }, [shown, scopeKey(scope)]);

  return (
    <div className="chat-scope" hidden={!shown}>
      <Thread
        chat={chat}
        kind={scope.kind}
        shown={shown}
        startPlace={conversations.placeOf(scope)}
        onPlace={(place) => conversations.keepPlace(scope, place)}
        onRetry={() => conversations.read(scope)}
      >
        {(turn) => (
          <Answer turn={turn} scope={scope} citing={citing} seat={seat} onOpen={onOpen} />
        )}
      </Thread>
      {/* An answer that has arrived is told to a screen reader once, not as it grows. */}
      <p className="heard" role="status">
        {chat.heard}
      </p>
      <div className="forget">
        <Forget
          chat={chat}
          scope={scope}
          conversations={conversations}
          questionBox={questionBox}
        />
      </div>
      <Composer
        chat={chat}
        scope={scope}
        conversations={conversations}
        questionBox={questionBox}
      />
    </div>
  );
}

// The chat about the item on show or about the whole library. With no item on show, only the
// library can be asked, whatever was chosen.
export function ChatPanel({
  choice,
  itemId,
  seat,
  scope,
  onScope,
  shown,
  citing,
  onOpen,
}: {
  // The answering model and its available reasoning levels.
  choice: ModelChoice;
  itemId: string | undefined;
  seat: Seat | undefined;
  scope: ScopeKind;
  onScope: (scope: ScopeKind) => void;
  shown: boolean;
  citing: Citing;
  onOpen: Opener;
}) {
  const say = useWords();
  const conversations = useConversations(choice.chosen);
  const kind: ScopeKind = itemId === undefined ? "library" : scope;
  // The question whether to clear goes in every conversation, also in that of an item no longer
  // open, which would otherwise ask it again as the item is opened.
  useClosedOutOfSight(conversations.cancelForgetting);

  return (
    <div className="chat">
      <div className="chat-toolbar">
        <div className="scopes seg" role="group" aria-label={say(SCOPES)}>
          {(Object.keys(SCOPE_NAMES) as ScopeKind[]).map((name) => (
            <button
              key={name}
              aria-pressed={kind === name}
              disabled={name === "item" && itemId === undefined}
              onClick={() => onScope(name)}
            >
              {say(SCOPE_NAMES[name])}
            </button>
          ))}
        </div>
        <ChatEffort choice={choice} />
      </div>
      {itemId !== undefined && (
        <ChatScope
          key={itemId}
          scope={{ kind: "item", itemId }}
          shown={shown && kind === "item"}
          conversations={conversations}
          citing={citing}
          seat={seat}
          onOpen={onOpen}
        />
      )}
      <ChatScope
        scope={{ kind: "library" }}
        shown={shown && kind === "library"}
        conversations={conversations}
        citing={citing}
        seat={seat}
        onOpen={onOpen}
      />
    </div>
  );
}
