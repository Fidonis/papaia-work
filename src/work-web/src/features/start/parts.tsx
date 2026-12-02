// Pieces every widget is built from: its head, its body and what the start page lends it.

import { createContext, useContext, type ReactNode } from "react";

import type { Widget, WidgetOf, WidgetType } from "../../api/types";
import { Icon } from "../../frame/Icon";
import { useI18n } from "../../i18n";
import { kindOf } from "./kinds";

export interface WidgetProps<K extends WidgetType> {
  widget: WidgetOf<K>;
  /** The id of the heading; the frame is labelled by it. */
  titleId: string;
  editing: boolean;
  /** Moving, settings and removing while the page is edited; null otherwise. */
  tools: ReactNode;
  /** A change of the widget's own settings outside editing (a note, a chosen analysis). */
  onChange: (patch: Partial<WidgetOf<K>>) => void;
}

/** The title the person gave the widget, else `fallback`, else its kind's title. */
export function useWidgetTitle(widget: Widget, fallback?: string): string {
  const { t } = useI18n();
  return widget.title || fallback || t(kindOf(widget).title);
}

export function WidgetHead({
  widget,
  titleId,
  title,
  meta,
  action,
  tools,
}: {
  widget: Widget;
  titleId: string;
  title: string;
  /** A short note beside the title, e.g. the number of unread mails. */
  meta?: ReactNode;
  /** A link of the widget (hidden while editing). */
  action?: ReactNode;
  tools: ReactNode;
}) {
  return (
    <header className="widget-head">
      <Icon name={kindOf(widget).icon} size="sm" className="widget-icon" />
      <h2 id={titleId} className="ellipsis" title={title}>
        {title}
      </h2>
      {meta ? <span className="widget-meta">{meta}</span> : null}
      <span className="spacer" />
      {tools ?? action ?? null}
    </header>
  );
}

/** The content; while the page is edited it takes no clicks or focus. */
export function WidgetBody({
  editing,
  className,
  children,
}: {
  editing: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div className={className ? `pk-card-body widget-body ${className}` : "pk-card-body widget-body"} inert={editing}>
      {children}
    </div>
  );
}

/** A quiet line for empty, missing or failed content. */
export function WidgetNote({ children }: { children: ReactNode }) {
  return <div className="widget-note">{children}</div>;
}

interface StartPage {
  /** Moves the focus into the prompt box at the top of the start page. */
  focusComposer: () => void;
}

const StartContext = createContext<StartPage>({ focusComposer: () => undefined });

export const StartProvider = StartContext.Provider;

export function useStartPage(): StartPage {
  return useContext(StartContext);
}
