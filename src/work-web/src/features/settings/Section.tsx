import type { ReactNode } from "react";

/** A card of the settings page and of the page "Konten und Anmeldungen", with its heading. */
export function Section({ id, title, lead, children }: { id: string; title: string; lead?: string; children: ReactNode }) {
  return (
    <section className="pk-card" aria-labelledby={id}>
      <div className="pk-card-head">
        <h2 id={id}>{title}</h2>
      </div>
      {lead ? <p className="muted">{lead}</p> : null}
      {children}
    </section>
  );
}
