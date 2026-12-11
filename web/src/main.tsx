import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import { App } from "./App";
import { createQueryClient } from "./api/query";
import { AuthProvider } from "./auth/AuthProvider";
import "./styles/fonts.css";
import { ThemeModeProvider } from "./theme/ThemeModeProvider";

/**
 * The one place the app is wired: theme mode, server state (TanStack Query v5, configured once in
 * `api/query.ts`) and the router. No global store — the cart is the Sale screen's own context
 * (frontend.md §6).
 */
const queryClient = createQueryClient();

const container = document.getElementById("root");
if (!container) {
  throw new Error("index.html must carry a #root element");
}

createRoot(container).render(
  <StrictMode>
    <ThemeModeProvider>
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </AuthProvider>
      </QueryClientProvider>
    </ThemeModeProvider>
  </StrictMode>,
);
