/**
 * The shared list envelope of spec/README.md §6, and the pager's position text.
 *
 * Every paginated route answers `{count, page, page_size, pages, results[]}`; the master-data
 * screens read two of them apiece (suppliers and customers, then each detail's ledgers), so the
 * shape and the position wording live here rather than being retyped per feature. Nothing here
 * computes a business figure: `count` is the server's own total and the position only names which
 * rows of it are on screen.
 */

/** One page of any §6 list. */
export type Page<T> = {
  count: number;
  page: number;
  page_size: number;
  pages: number;
  results: T[];
};

/** The pager's position: `Rows 1–25 of 148` and `Page 1 of 6` (README §6). */
export function pagePosition(
  page: number,
  pageSize: number,
  count: number,
): { rows: string; pages: string } {
  if (count === 0) {
    return { rows: "No rows", pages: "Page 0 of 0" };
  }
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(page * pageSize, count);
  const pages = Math.max(Math.ceil(count / pageSize), 1);
  return {
    rows: first === last ? `Row ${first} of ${count}` : `Rows ${first}–${last} of ${count}`,
    pages: `Page ${Math.min(page, pages)} of ${pages}`,
  };
}
