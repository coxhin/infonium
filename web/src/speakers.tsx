import { useState, type FormEvent } from "react";
import { nameSpeaker, type Block } from "./client";
import { reasonOf } from "./loading";

export type SpeakerNames = Readonly<Record<string, string>>;

export function speakerAt(blocks: Block[], number: number, names: SpeakerNames): string | undefined {
  const block = blocks[number];
  const previous = blocks[number - 1];
  return block?.kind === "paragraph" && block.speaker && Object.keys(names).length > 1 &&
    !(previous?.kind === "paragraph" && previous.speaker === block.speaker)
    ? names[block.speaker]
    : undefined;
}

function VoiceName({ documentId, speakerId, name, onNamed }: {
  documentId: string;
  speakerId: string;
  name: string;
  onNamed: (names: SpeakerNames) => void;
}) {
  const [draft, setDraft] = useState(name);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string>();
  async function save(event: FormEvent) {
    event.preventDefault();
    if (saving || !draft.trim()) return;
    setSaving(true);
    setError(undefined);
    try {
      const document = await nameSpeaker(documentId, speakerId, draft.trim());
      // Only this voice changed; merging keeps another form's newer local name.
      const saved = document.speakers[speakerId];
      if (saved === undefined) throw new Error("保存的说话人不在文稿中");
      onNamed({ [speakerId]: saved });
    } catch (failure) {
      setError(reasonOf(failure));
    } finally {
      setSaving(false);
    }
  }
  return (
    <form onSubmit={save}>
      <label>
        <span>{name}</span>
        <input
          aria-label={`修改 ${name} 的名字`}
          value={draft}
          maxLength={120}
          required
          disabled={saving}
          onChange={(event) => setDraft(event.target.value)}
        />
      </label>
      <button disabled={saving || !draft.trim() || draft.trim() === name}>
        {saving ? "保存中…" : "保存"}
      </button>
      {error && <span role="alert">{error}</span>}
    </form>
  );
}

export function SpeakerEditor({ documentId, names, onNamed }: {
  documentId: string;
  names: SpeakerNames;
  onNamed: (names: SpeakerNames) => void;
}) {
  if (Object.keys(names).length < 2) return null;
  return (
    <details className="speaker-editor">
      <summary>说话人 · 修改名字</summary>
      <p>修改会用于整份文稿和之后生成的摘要、回答。</p>
      {Object.entries(names).map(([speakerId, name]) => (
        <VoiceName
          key={`${documentId}:${speakerId}`}
          documentId={documentId}
          speakerId={speakerId}
          name={name}
          onNamed={onNamed}
        />
      ))}
    </details>
  );
}

export function SpeakerLabel({ name }: { name: string | undefined }) {
  return name === undefined ? null : (
    <span className="speaker-label" role="note" aria-label={`说话人：${name}`} data-speaker-label={name} />
  );
}
