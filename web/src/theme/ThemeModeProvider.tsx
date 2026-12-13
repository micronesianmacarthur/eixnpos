import CssBaseline from "@mui/material/CssBaseline";
import { ThemeProvider } from "@mui/material/styles";
import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type PropsWithChildren,
} from "react";

import { buildTheme, type ThemeMode } from "./index";

/**
 * Light by default, dark on request, and the choice lives on the device (ADR 0011, frontend.md §6):
 * nothing about the theme is sent to the server, and clearing site data restores the light default.
 */
const THEME_STORAGE_KEY = "eixnpos.theme";

function readStoredMode(): ThemeMode {
  try {
    return window.localStorage.getItem(THEME_STORAGE_KEY) === "dark" ? "dark" : "light";
  } catch {
    // A browser with storage disabled still gets a working theme; it just cannot remember it.
    return "light";
  }
}

function writeStoredMode(mode: ThemeMode): void {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, mode);
  } catch {
    // See above: remembering the choice is a convenience, not a requirement.
  }
}

type ThemeModeContextValue = {
  mode: ThemeMode;
  toggle: () => void;
  /**
   * Set the device's mode explicitly. The Interface tab's shop default uses this when a manager
   * saves one: the default applies to this device immediately and is remembered here, while a
   * device that has already chosen keeps its own value (PRD app-settings §5).
   */
  setMode: (mode: ThemeMode) => void;
};

const ThemeModeContext = createContext<ThemeModeContextValue | null>(null);

export function ThemeModeProvider({ children }: PropsWithChildren) {
  const [mode, setModeState] = useState<ThemeMode>(readStoredMode);

  const setMode = useCallback((next: ThemeMode) => {
    setModeState(next);
    writeStoredMode(next);
  }, []);

  const toggle = useCallback(() => {
    setModeState((current) => {
      const next: ThemeMode = current === "dark" ? "light" : "dark";
      writeStoredMode(next);
      return next;
    });
  }, []);

  const theme = useMemo(() => buildTheme(mode), [mode]);
  const value = useMemo<ThemeModeContextValue>(
    () => ({ mode, toggle, setMode }),
    [mode, toggle, setMode],
  );

  return (
    <ThemeModeContext.Provider value={value}>
      <ThemeProvider theme={theme}>
        <CssBaseline />
        {children}
      </ThemeProvider>
    </ThemeModeContext.Provider>
  );
}

export function useThemeMode(): ThemeModeContextValue {
  const value = useContext(ThemeModeContext);
  if (!value) {
    throw new Error("useThemeMode must be used inside ThemeModeProvider");
  }
  return value;
}
