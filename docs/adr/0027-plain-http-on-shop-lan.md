# ADR 0027 — v1 is plain HTTP on the shop's own network

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../base.md`](../base.md) "Deployment profile", [`0014-single-origin-deployment.md`](0014-single-origin-deployment.md), [`../prd/users.md`](../prd/users.md) §3

## Context

[ADR 0014](0014-single-origin-deployment.md) made the session cookie `Secure` "behind TLS" and left the TLS question conditional. The v1 install has no domain name and no public DNS: one shop host on a private network, the till on that workstation, phones and tablets as read clients on the same WPA2 Wi-Fi.

Three shapes were live: plain HTTP on the LAN, TLS from a certificate the shop's own CA issues (every device must trust it, or the browser warns), or a self-signed certificate that produces the same warning by default.

## Decision

1. **v1 is served over plain HTTP on the shop's private network.** No TLS, no certificate, no reverse proxy.
2. **The session cookie stays `HttpOnly` and `SameSite=Lax` and is not `Secure`**, because there is no TLS for it to require. CSRF tokens, the single origin and the absence of CORS are unchanged ([ADR 0014](0014-single-origin-deployment.md)).
3. **The application is never exposed outside the shop network** — no port forwarding, no public DNS, no tunnel — and it does not run on an open or guest Wi-Fi network. This is a deployment boundary the deployment document states and the owner enforces.
4. **The accepted risk is stated, not hidden**: a password and a session cookie cross the shop's WPA2 network in clear text, so anyone who can join that network can read them. The control is network scope — WPA2-PSK, no guest or open SSID on the same segment — not cryptography.
5. **Leaving the LAN reopens this decision.** Remote access, internet exposure, or a shared/open network makes TLS a precondition, and the likely shape is the shop's own CA with the certificate installed on each device it owns.

## Consequences

- **No certificate to renew and no expiry outage**, which is the failure mode a one-shop install with no operator would actually hit.
- The owner's risk is **bounded by who is on the Wi-Fi**, and that is a fact the shop can control; the document says so instead of implying the app is secure against a hostile network.
- **A later move to TLS is a config change plus a cookie flag**, not a redesign: same origin, same session model. [`0014`](0014-single-origin-deployment.md) already anticipated it.
- The `Secure` flag being off is a visible marker in the deployment configuration. If TLS arrives and that flag is not flipped, the cookie is weaker than the origin; the deployment document names the two settings that move together.
