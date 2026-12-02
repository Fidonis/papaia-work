// Pattern 9 of the kit: every date, time and number the front end shows goes through the kit's
// formatMoment and formatNumber, in the person's language and the installation's time zone
// (`time_zone` of GET /api/v1/frame). Fixed patterns and the kit's month list, no locale data:
// the front end prints the same characters as work-bff and every other module.
// tests/work-web/frame/formats.test.tsx scans the sources for formatting of their own.

import {
  formatMoment,
  formatNumber,
  LANGUAGE_FORMATS,
  type Moment as KitMoment,
  type MomentKind,
} from "@papaia/kit";
import { createContext, useContext, useMemo, type TimeHTMLAttributes } from "react";

import { useI18n, type Locale, type MessageKey } from "../i18n";

/** The installation's time zone until the frame's route table has said it (work-bff's default). */
export const DEFAULT_TIME_ZONE = "Europe/Berlin";

const TimeZoneContext = createContext(DEFAULT_TIME_ZONE);

/** The installation's time zone for everything below (App sets it from the frame). */
export const TimeZoneProvider = TimeZoneContext.Provider;

export type { KitMoment, MomentKind };

/** A time value as the views receive it: an ISO 8601 text, epoch milliseconds or a Date. */
export type TimeValue = Date | string | number;

function asDate(value: TimeValue): Date | null {
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** The moment of `value` for `lang` in `timeZone`; null for a value that is no time. */
export function momentOf(value: TimeValue | null | undefined, kind: MomentKind, lang: Locale, timeZone: string): KitMoment | null {
  if (value === null || value === undefined || value === "") return null;
  const date = asDate(value);
  return date ? formatMoment(date, kind, lang, timeZone) : null;
}

/**
 * A finite number as the plain decimal text formatNumber reads (it refuses the exponent form).
 * Four places more than shown, so that the kit rounds half up on the decimal digits.
 */
function plainNumber(value: number, decimals: number): string | null {
  if (!Number.isFinite(value) || Math.abs(value) >= 1e21) return null;
  return value.toFixed(Math.min(12, decimals + 4));
}

/** `value` with exactly `decimals` places, grouped in `lang`. */
export function numberText(lang: Locale, value: number, decimals = 0): string {
  const plain = plainNumber(value, decimals);
  return plain === null ? String(value) : formatNumber(plain, lang, decimals);
}

/** `value` with at most `decimals` places: zeros at the end of the fraction are dropped. */
export function decimalText(lang: Locale, value: number, decimals: number): string {
  const text = numberText(lang, value, decimals);
  const mark = LANGUAGE_FORMATS[lang].decimal;
  if (!text.includes(mark)) return text;
  const trimmed = text.replace(/0+$/, "");
  return trimmed.endsWith(mark) ? trimmed.slice(0, -mark.length) : trimmed;
}

/** A calendar date without time of day (a key of a table column): the kit's date pattern. */
export function calendarDateText(lang: Locale, year: number, month: number, day: number): string {
  return formatMoment(new Date(Date.UTC(year, month - 1, day, 12)), "log", lang, "UTC").date;
}

/** A month of a year: German "03.2026", English "Mar 2026" with the kit's month list. */
export function monthText(lang: Locale, year: number, month: number): string {
  const spec = LANGUAGE_FORMATS[lang];
  const yyyy = String(year).padStart(4, "0");
  const name = spec.months?.[month - 1];
  return name ? `${name} ${yyyy}` : `${String(month).padStart(2, "0")}.${yyyy}`;
}

const SIZE_UNITS = ["B", "KB", "MB", "GB"] as const;

export interface Formats {
  lang: Locale;
  timeZone: string;
  /** The moment of a time value (`log`: without weekday), null for a value that is no time. */
  moment: (value: TimeValue | null | undefined, kind?: MomentKind) => KitMoment | null;
  /** Date and time ("07.03.2026, 14:05"); empty for a value that is no time. */
  dateTime: (value: TimeValue | null | undefined) => string;
  /** The date alone ("07.03.2026"). */
  date: (value: TimeValue | null | undefined) => string;
  /** The time of day alone ("14:05"). */
  time: (value: TimeValue | null | undefined) => string;
  /** In a list: the time of day for today, the date before; empty for a value that is no time. */
  listDate: (value: TimeValue | null | undefined, now?: Date) => string;
  /** A number with exactly `decimals` places (default none). */
  number: (value: number, decimals?: number) => string;
  /** A number with at most `decimals` places. */
  decimal: (value: number, decimals: number) => string;
  /** A share (0.125) as a percentage ("12,5 %"), at most `decimals` places. */
  percent: (share: number, decimals?: number, sign?: boolean) => string;
  /** A size in bytes ("1,2 MB"). */
  size: (bytes: number) => string;
  /** Large numbers shortened for an axis ("12 Tsd.", "1,5 Mio."). */
  compact: (value: number) => string;
}

export function makeFormats(lang: Locale, timeZone: string, t: (key: MessageKey, params?: Record<string, string>) => string): Formats {
  const moment = (value: TimeValue | null | undefined, kind: MomentKind = "log") => momentOf(value, kind, lang, timeZone);
  const decimal = (value: number, decimals: number) => decimalText(lang, value, decimals);
  return {
    lang,
    timeZone,
    moment,
    dateTime: (value) => moment(value)?.stamp ?? "",
    date: (value) => moment(value)?.date ?? "",
    time: (value) => moment(value)?.time ?? "",
    listDate: (value, now = new Date()) => {
      const shown = moment(value);
      if (!shown) return "";
      return shown.date === moment(now)?.date ? shown.time : shown.date;
    },
    number: (value, decimals = 0) => numberText(lang, value, decimals),
    decimal,
    percent: (share, decimals = 1, sign = false) => {
      const value = decimal(share * 100, decimals);
      const signed = sign && share * 100 > 0 && value !== decimal(0, decimals) ? `+${value}` : value;
      return t("format.percent", { value: signed });
    },
    size: (bytes) => {
      let value = bytes;
      let unit = 0;
      while (value >= 1024 && unit < SIZE_UNITS.length - 1) {
        value /= 1024;
        unit += 1;
      }
      // Bytes and kilobytes whole, larger sizes with one place.
      return `${decimal(value, unit < 2 ? 0 : 1)} ${SIZE_UNITS[unit]}`;
    },
    compact: (value) => {
      const size = Math.abs(value);
      if (size >= 1e9) return t("format.billions", { value: decimal(value / 1e9, 1) });
      if (size >= 1e6) return t("format.millions", { value: decimal(value / 1e6, 1) });
      if (size >= 1e3) return t("format.thousands", { value: decimal(value / 1e3, 1) });
      return decimal(value, 2);
    },
  };
}

/** The formats of the person's language in the installation's time zone. */
export function useFormats(): Formats {
  const { locale, t } = useI18n();
  const timeZone = useContext(TimeZoneContext);
  return useMemo(() => makeFormats(locale, timeZone, t), [locale, timeZone, t]);
}

type MomentProps = Omit<TimeHTMLAttributes<HTMLTimeElement>, "dateTime" | "children"> & {
  value: TimeValue | null | undefined;
  /** The kind of time value: due dates, reminders and next runs carry the weekday. */
  kind?: MomentKind;
  /**
   * What the `<time>` element shows: date and time (default), the date, the time of day, or for
   * lists the time of day today and the date before.
   */
  show?: "stamp" | "date" | "time" | "list";
  /** Today, for `show="list"`. */
  now?: Date;
};

/**
 * Pattern 9's markup: `<span data-pk-weekday>` before the `<time>` where the kind carries a
 * weekday, `<time datetime>` with the offset of the time zone. Nothing for a value that is no
 * time.
 */
export function Moment({ value, kind = "log", show = "stamp", now, ...rest }: MomentProps) {
  const formats = useFormats();
  const moment = formats.moment(value, kind);
  if (!moment) return null;
  const shown =
    show === "list"
      ? formats.listDate(value, now)
      : show === "date"
        ? moment.date
        : show === "time"
          ? moment.time
          : moment.stamp;
  // A shortened time names the whole moment as its title.
  const title = rest.title ?? (show === "stamp" ? undefined : moment.text);
  return (
    <>
      {moment.weekday !== null ? (
        <>
          <span data-pk-weekday="">{moment.weekday}</span>
          {moment.weekdaySeparator}
        </>
      ) : null}
      <time {...rest} title={title} dateTime={moment.iso}>
        {shown}
      </time>
    </>
  );
}

/** A number in `<data value>` (pattern 9), with exactly `decimals` places. */
export function Num({ value, decimals = 0, className }: { value: number; decimals?: number; className?: string }) {
  const formats = useFormats();
  return (
    <data className={className} value={String(value)}>
      {formats.number(value, decimals)}
    </data>
  );
}
