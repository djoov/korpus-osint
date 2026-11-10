import { type FormEvent, useState } from "react";

import { type CaseFields, TEXT_MAX, TITLE_MAX } from "../api/cases";

interface Props {
  initial?: CaseFields;
  submitLabel: string;
  onSubmit: (fields: CaseFields) => Promise<void>;
  onCancel?: () => void;
}

const EMPTY: CaseFields = { title: "", description: null, objective: null, scope: null };

function blankToNull(value: string): string | null {
  const trimmed = value.trim();
  return trimmed === "" ? null : trimmed;
}

export function CaseForm({ initial = EMPTY, submitLabel, onSubmit, onCancel }: Props) {
  const [title, setTitle] = useState(initial.title);
  const [description, setDescription] = useState(initial.description ?? "");
  const [objective, setObjective] = useState(initial.objective ?? "");
  const [scope, setScope] = useState(initial.scope ?? "");
  const [submitting, setSubmitting] = useState(false);

  const titleMissing = title.trim() === "";

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (titleMissing || submitting) return;
    setSubmitting(true);
    try {
      await onSubmit({
        title: title.trim(),
        description: blankToNull(description),
        objective: blankToNull(objective),
        scope: blankToNull(scope),
      });
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form className="case-form" onSubmit={handleSubmit}>
      <label>
        Title <span aria-hidden="true">*</span>
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          maxLength={TITLE_MAX}
          required
          autoFocus
        />
      </label>
      <label>
        Objective
        <span className="hint">What should this investigation answer?</span>
        <textarea
          value={objective}
          onChange={(e) => setObjective(e.target.value)}
          maxLength={TEXT_MAX}
          rows={2}
        />
      </label>
      <label>
        Scope
        <span className="hint">Boundaries: period, places, topics that are in or out.</span>
        <textarea
          value={scope}
          onChange={(e) => setScope(e.target.value)}
          maxLength={TEXT_MAX}
          rows={2}
        />
      </label>
      <label>
        Description
        <textarea
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          maxLength={TEXT_MAX}
          rows={4}
        />
      </label>
      <div className="actions">
        <button type="submit" disabled={titleMissing || submitting}>
          {submitting ? "Saving…" : submitLabel}
        </button>
        {onCancel && (
          <button type="button" className="secondary" onClick={onCancel} disabled={submitting}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}
