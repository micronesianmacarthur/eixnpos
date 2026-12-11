/**
 * Timestamps on screen (frontend.md §5, base.md "Time conventions", spec/README §4).
 *
 * The server sends ISO-8601 **with the shop offset already applied** (`2026-12-06T14:32:05+11:00`),
 * and the client renders the wall-clock it was handed: no `new Date()`, no `toLocaleString`, no
 * timezone conversion, no deriving "today" from the device clock. A staff laptop set to another
 * zone must not move a sale to the previous day, so this module reads the string's own fields and
 * formats them as text.
 */

/** `2026-12-06T14:32:05+11:00`, `2026-12-06T14:32Z`, and a fractional second if one arrives. */
const ISO_PATTERN = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})$/;

const MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
] as const;

export class InvalidTimestampError extends Error {
  constructor(readonly value: string) {
    super(`Not an ISO-8601 timestamp with an offset: ${JSON.stringify(value)}`);
    this.name = "InvalidTimestampError";
  }
}

type TimestampParts = {
  year: string;
  month: number;
  day: string;
  hour: string;
  minute: string;
  second: string;
  offset: string;
};

function parse(iso: string): TimestampParts {
  const match = ISO_PATTERN.exec(iso.trim());
  if (!match) {
    throw new InvalidTimestampError(iso);
  }
  const [, year, month, day, hour, minute, second, offset] = match;
  if (!year || !month || !day || !hour || !minute || !offset) {
    throw new InvalidTimestampError(iso);
  }
  const monthNumber = Number(month);
  if (monthNumber < 1 || monthNumber > 12) {
    throw new InvalidTimestampError(iso);
  }
  return {
    year,
    month: monthNumber,
    // The day is a shop-local calendar day already: keep the digits the server sent.
    day: String(Number(day)),
    hour,
    minute,
    second: second ?? "00",
    offset,
  };
}

/** The offset the server applied — `"+11:00"`, or `"Z"` — for a tooltip that names the shop's zone. */
export function shopOffset(iso: string): string {
  return parse(iso).offset;
}

/** `"6 Dec 2026, 14:32"`, or with seconds `"6 Dec 2026, 14:32:05"`. */
export function formatShopDateTime(iso: string, options: { seconds?: boolean } = {}): string {
  const parts = parse(iso);
  const time = options.seconds ? `${parts.hour}:${parts.minute}:${parts.second}` : `${parts.hour}:${parts.minute}`;
  return `${formatShopDate(iso)}, ${time}`;
}

/** `"6 Dec 2026"`, the shop's calendar day as the server bucketed it. */
export function formatShopDate(iso: string): string {
  const parts = parse(iso);
  const month = MONTHS[parts.month - 1];
  if (!month) {
    throw new InvalidTimestampError(iso);
  }
  return `${parts.day} ${month} ${parts.year}`;
}

/** `"14:32"`, or `"14:32:05"`. A session's clock time, in the shop's zone. */
export function formatShopTime(iso: string, options: { seconds?: boolean } = {}): string {
  const parts = parse(iso);
  return options.seconds ? `${parts.hour}:${parts.minute}:${parts.second}` : `${parts.hour}:${parts.minute}`;
}

/** The shop-local date as `YYYY-MM-DD`, for a date input or a chart axis key — no conversion. */
export function shopDay(iso: string): string {
  const parts = parse(iso);
  const month = String(parts.month).padStart(2, "0");
  const day = parts.day.padStart(2, "0");
  return `${parts.year}-${month}-${day}`;
}
