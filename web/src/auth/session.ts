import { apiFetch } from "../api/client";

/** The role vocabulary `users.md` and `base.md` "Navigation" both use. */
export type Role = "CASHIER" | "MANAGER" | "ADMIN";

/** What `GET /api/auth/me` answers (users.md §4, `MeSerializer`). */
export type SessionUser = {
  id: number;
  username: string;
  display_name: string;
  role: Role;
  must_change_password: boolean;
};

/** One query key per resource; the session is the shell's only resource today. */
export const SESSION_QUERY_KEY = ["session"] as const;

export function fetchSession(): Promise<SessionUser> {
  return apiFetch<SessionUser>("/auth/me");
}

export function signOut(): Promise<void> {
  return apiFetch<void>("/auth/logout", { method: "POST" });
}
