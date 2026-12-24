// Tables and lists in the kit's markup: pattern 1 (`div.pk-table-scroll` with a name, sort
// buttons in the header and `aria-sort`, from 50 rows on pages with the range "1–50 von 120",
// row actions in the last column) and the component list (`ul.pk-list` of `li.pk-list-row`
// with symbol, primary and meta line and a trailing badge or action).

import { useEffect, useRef, useState, type ReactNode } from "react";

import { useI18n } from "../i18n";
import { Button, Notice } from "./controls";
import { useFormats } from "./formats";
import { Icon, type SymbolName } from "./Icon";

/** Rows per page of a table (pattern 1: pages from 50 rows on). */
export const PAGE_ROWS = 50;

/** The scroll container of a table: focusable, with a name. */
export function TableScroll({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="pk-table-scroll" tabIndex={0} role="region" aria-label={label}>
      {children}
    </div>
  );
}

export type SortDirection = "ascending" | "descending";

export interface Sorting<K extends string> {
  key: K;
  direction: SortDirection;
}

/** The sorting of a table: a click on the sorted column turns it, on another sorts by that. */
export function useSorting<K extends string>(initial: Sorting<K>) {
  const [sorting, setSorting] = useState(initial);
  const sortBy = (key: K) =>
    setSorting((current) =>
      current.key === key
        ? { key, direction: current.direction === "ascending" ? "descending" : "ascending" }
        : { key, direction: "ascending" },
    );
  return { sorting, sortBy };
}

/** A header cell; with `onSort` a sort button, `aria-sort` on the sorted column. */
export function HeadCell({
  children,
  numeric = false,
  sort,
  sortLabel,
  onSort,
}: {
  children: ReactNode;
  numeric?: boolean;
  /** The direction, where the table is sorted by this column. */
  sort?: SortDirection | null;
  sortLabel?: string;
  onSort?: () => void;
}) {
  return (
    <th scope="col" className={numeric ? "pk-num" : undefined} aria-sort={sort ?? undefined}>
      {onSort ? (
        <button type="button" aria-label={sortLabel} onClick={onSort}>
          {children}
        </button>
      ) : (
        children
      )}
    </th>
  );
}

/** The header of the row actions column: no visible text. */
export function ActionsHead() {
  const { t } = useI18n();
  return (
    <th scope="col">
      <span className="pk-sr-only">{t("table.moreActions")}</span>
    </th>
  );
}

/** The rows of the current page; `page` starts at 0. */
export function pageOf<T>(rows: readonly T[], page: number, size = PAGE_ROWS): T[] {
  return rows.slice(page * size, page * size + size);
}

/**
 * The pager below a table with more rows than one page: the range in the kit's wording and
 * "Vorherige Seite", "Nächste Seite". Nothing while everything fits on one page.
 */
export function Pager({
  page,
  total,
  size = PAGE_ROWS,
  onPage,
}: {
  page: number;
  total: number;
  size?: number;
  onPage: (page: number) => void;
}) {
  const { t } = useI18n();
  const formats = useFormats();
  if (total <= size) return null;
  const from = page * size + 1;
  const to = Math.min(total, from + size - 1);
  const last = Math.ceil(total / size) - 1;
  return (
    <nav className="pk-pager" aria-label={t("table.pages")}>
      <p data-pk-range="">
        {t("table.range", { from: formats.number(from), to: formats.number(to), total: formats.number(total) })}
      </p>
      <button type="button" className="pk-btn" data-pk-variant="ghost" disabled={page <= 0} onClick={() => onPage(page - 1)}>
        {t("table.previous")}
      </button>
      <button type="button" className="pk-btn" data-pk-variant="ghost" disabled={page >= last} onClick={() => onPage(page + 1)}>
        {t("table.next")}
      </button>
    </nav>
  );
}

/** The state of a list read page by page, as TanStack's infinite queries give it. */
interface Paged {
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  isFetchNextPageError: boolean;
  fetchNextPage: () => unknown;
  refetch: () => unknown;
}

/**
 * The next page of a list read page by page: loaded when the end of the list comes into view
 * while scrolling, and by the button, which the keyboard reaches. Nothing after the last page.
 * After a failed page only the person asks again, and the list is read from its start, since
 * the row it went on from may be gone.
 */
export function LoadMore({ query }: { query: Paged }) {
  const { t } = useI18n();
  const end = useRef<HTMLDivElement>(null);
  const { hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage, refetch } = query;
  const waiting = hasNextPage && !isFetchingNextPage && !isFetchNextPageError;

  useEffect(() => {
    const element = end.current;
    if (!waiting || !element || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) void fetchNextPage();
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [waiting, fetchNextPage]);

  if (isFetchNextPageError) {
    return (
      <Notice
        tone="error"
        action={
          <Button variant="ghost" size="sm" onClick={() => void refetch()}>
            {t("app.retry")}
          </Button>
        }
      >
        {t("conversations.moreFailed")}
      </Notice>
    );
  }
  if (!hasNextPage) return null;
  return (
    <div ref={end} className="load-more">
      {/* Not disabled while loading: the keyboard's focus stays on it. */}
      <Button
        aria-busy={isFetchingNextPage || undefined}
        onClick={() => {
          if (!isFetchingNextPage) void fetchNextPage();
        }}
      >
        {isFetchingNextPage ? t("app.loading") : t("conversations.more")}
      </Button>
    </div>
  );
}

/** A list of rows; `compact` for long lists. */
export function List({
  label,
  density,
  children,
}: {
  label: string;
  density?: "comfortable" | "compact";
  children: ReactNode;
}) {
  return (
    <ul className="pk-list" aria-label={label} data-pk-density={density}>
      {children}
    </ul>
  );
}

/**
 * A row of a list: symbol, the primary line (a link with `pk-list-link` makes the whole row one
 * link: `linked`), the meta line, and a badge or one action at the end.
 */
export function ListRow({
  symbol,
  primary,
  meta,
  trail,
  linked = false,
  className,
  children,
}: {
  symbol?: SymbolName;
  primary: ReactNode;
  meta?: ReactNode;
  trail?: ReactNode;
  linked?: boolean;
  /** Own classes of the row beside `pk-list-row` (a state the kit has no mark for). */
  className?: string;
  /** More of the body below the meta line (a group of choices of the row). */
  children?: ReactNode;
}) {
  return (
    <li className={className ? `pk-list-row ${className}` : "pk-list-row"} data-pk-linked={linked ? "" : undefined}>
      {symbol ? (
        <span className="pk-list-symbol">
          <Icon name={symbol} />
        </span>
      ) : null}
      <div className="pk-list-body">
        <p className="pk-list-primary">{primary}</p>
        {meta ? <p className="pk-list-meta">{meta}</p> : null}
        {children}
      </div>
      {trail ? <span className="pk-list-trail">{trail}</span> : null}
    </li>
  );
}
