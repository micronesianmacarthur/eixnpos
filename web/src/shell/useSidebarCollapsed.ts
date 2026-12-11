import { useCallback, useState } from "react";

/**
 * The collapsed rail is remembered per device (base.md "Navigation", frontend.md §6) — the second
 * and last thing this app keeps in local storage, beside the theme.
 */
const COLLAPSED_STORAGE_KEY = "eixnpos.sidebar.collapsed";

function readStored(): boolean {
  try {
    return window.localStorage.getItem(COLLAPSED_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

function writeStored(collapsed: boolean): void {
  try {
    window.localStorage.setItem(COLLAPSED_STORAGE_KEY, String(collapsed));
  } catch {
    // A browser without storage keeps the state for this page view only.
  }
}

export function useSidebarCollapsed(): [boolean, () => void] {
  const [collapsed, setCollapsed] = useState(readStored);

  const toggle = useCallback(() => {
    setCollapsed((current) => {
      writeStored(!current);
      return !current;
    });
  }, []);

  return [collapsed, toggle];
}
