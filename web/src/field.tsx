import { useId, type ComponentProps } from "react";
import "./field.css";

// A field with its label over it, and what it takes, if said, under it.
export function Field({
  label,
  hint,
  ...field
}: { label: string; hint?: string } & ComponentProps<"input">) {
  const id = useId();
  const hintId = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input id={id} aria-describedby={hint === undefined ? undefined : hintId} {...field} />
      {hint !== undefined && (
        <p id={hintId} className="field-hint">
          {hint}
        </p>
      )}
    </div>
  );
}
