// Name and instructions of a project, new or existing.

import { useState, type FormEvent, type ReactNode } from "react";

import { Button, Field } from "../../frame/controls";
import { ErrorMessage } from "../../frame/states";
import { useI18n } from "../../i18n";
import type { Failure } from "../../lib/errors";

/** The limits work-bff holds them to. */
export const NAME_MAX = 120;
export const INSTRUCTIONS_MAX = 20_000;

export interface ProjectText {
  name: string;
  instructions: string;
}

export function ProjectForm({
  initial,
  submit,
  busy,
  failure,
  onSubmit,
  children,
}: {
  initial: ProjectText;
  submit: string;
  busy: boolean;
  failure: Failure | null;
  onSubmit: (text: ProjectText) => void;
  /** Controls beside the submit button. */
  children?: ReactNode;
}) {
  const { t } = useI18n();
  const [name, setName] = useState(initial.name);
  const [instructions, setInstructions] = useState(initial.instructions);

  const send = (event: FormEvent) => {
    event.preventDefault();
    if (name.trim()) onSubmit({ name: name.trim(), instructions: instructions.trim() });
  };

  return (
    <form onSubmit={send}>
      <Field label={t("projects.name")} required>
        {(control) => (
          <input {...control} value={name} maxLength={NAME_MAX} onChange={(event) => setName(event.target.value)} />
        )}
      </Field>
      <Field label={t("projects.instructions")} hint={t("projects.instructions.hint")}>
        {(control) => (
          <textarea
            {...control}
            rows={8}
            value={instructions}
            maxLength={INSTRUCTIONS_MAX}
            onChange={(event) => setInstructions(event.target.value)}
          />
        )}
      </Field>
      {failure ? <ErrorMessage failure={failure} /> : null}
      <div className="pk-form-actions">
        <Button variant="primary" type="submit" busy={busy}>
          {submit}
        </Button>
        {children}
      </div>
    </form>
  );
}
