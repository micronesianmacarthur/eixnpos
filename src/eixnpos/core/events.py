"""The `session_posted` signal (docs/spec/core.md §4).

`close` emits it inside the posting transaction, after the session row is posted;
`app_settings` listens to freeze localisation (docs/spec/app-settings.md §2). The
contract below is the whole design — there is no event bus behind it:

- **Synchronous and in-transaction.** Receivers run inline, in the emitting thread,
  inside the transaction that posts the session. Their writes commit or roll back with
  the post, which is what makes the localisation freeze atomic with it (ADR 0007).
- **No error isolation.** A receiver that raises propagates to the sender and rolls the
  post back (core.md K3). The alternative — a posted session with a half-frozen
  configuration — is the worse failure, so nothing here catches or wraps receiver errors.
- **No serialisation.** The payload is the live session object, not a dict or an
  envelope: `sender` is the session and `session=` repeats it, matching the documented
  receiver signature `on_session_posted(sender, session, **kw)`. Signals never cross a
  process boundary, so nothing is queued or encoded.
- **No sender knowledge in the receiver.** A receiver knows the fact, never the app that
  emitted it (docs/spec/README.md §2.1 rule 1).

One signal, and one receiver in v1: adding a second receiver is a document change, not a
quiet addition (core.md §4).
"""

from django.dispatch import Signal

__all__ = ["session_posted"]

session_posted = Signal()
