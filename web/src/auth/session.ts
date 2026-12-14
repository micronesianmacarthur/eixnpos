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

/** What `POST /api/auth/login` answers (users.md §4) — the session, the flag and the landing. */
export type SignInResult = {
  user: SessionUser;
  must_change_password: boolean;
  landing: string;
};

/**
 * Sign-in. The caller holds the username and the secret exactly as typed (frontend.md §7 exempts
 * both from the uppercase rule), and the API answers one generic 401 for every credential cause.
 */
export function signIn(username: string, secret: string): Promise<SignInResult> {
  return apiFetch<SignInResult>("/auth/login", { method: "POST", body: { username, secret } });
}

/**
 * `POST /api/auth/password` — the one write a flagged account may make (users §3.6). Answers the
 * updated identity, so the shell's cached session clears its `must_change_password` in one step.
 */
export function changePassword(current: string, newPassword: string): Promise<SessionUser> {
  return apiFetch<SessionUser>("/auth/password", {
    method: "POST",
    body: { current, new: newPassword },
  });
}

/**
 * `POST /api/auth/pin` — the owner's own PIN change (users §3.7). The confirmation is the account's
 * *password*, not the PIN; the answer is the identity, exactly like the password change, and never
 * the PIN itself.
 */
export function changePin(currentPassword: string, newPin: string): Promise<SessionUser> {
  return apiFetch<SessionUser>("/auth/pin", {
    method: "POST",
    body: { current_password: currentPassword, new_pin: newPin },
  });
}

export function signOut(): Promise<void> {
  return apiFetch<void>("/auth/logout", { method: "POST" });
}
