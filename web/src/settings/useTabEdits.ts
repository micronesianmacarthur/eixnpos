/**
 * The small state machine every settings tab shares: the server's record, the operator's edits
 * on top of it, and whether anything is unsaved.
 *
 * A tab never saves implicitly — leaving a dirty tab asks first (app-settings PRD §9, UI/UX).
 * `edits` is cleared when the mutation's response replaces the record, so the tab returns to
 * "saved" without the screen copying the payload into state by hand.
 */

import { useCallback, useEffect, useMemo, useState } from "react";

export type TabEdits<T> = {
  /** The record with the operator's edits applied; `null` until the read arrives. */
  draft: T | null;
  set: <K extends keyof T>(key: K, value: T[K]) => void;
  /** True while the draft differs from the server's record. */
  dirty: boolean;
  /** Drop the edits (a Refresh, a conflict, or a successful save). */
  clear: () => void;
};

export function useTabEdits<T>(record: T | null): TabEdits<T> {
  const [edits, setEdits] = useState<Partial<T>>({});

  const clear = useCallback(() => setEdits({}), []);
  const set = useCallback(<K extends keyof T>(key: K, value: T[K]) => {
    setEdits((current) => ({ ...current, [key]: value }));
  }, []);

  const draft = useMemo(
    () => (record === null ? null : { ...record, ...edits }),
    [record, edits],
  );

  return { draft, set, dirty: Object.keys(edits).length > 0, clear };
}

/**
 * Tell the page whether the active tab has unsaved changes, and clear the flag when the tab
 * unmounts (so a clean tab's click never inherits the last tab's dirtiness).
 */
export function useDirtyReport(dirty: boolean, onDirtyChange: (dirty: boolean) => void): void {
  useEffect(() => {
    onDirtyChange(dirty);
    return () => onDirtyChange(false);
  }, [dirty, onDirtyChange]);
}
