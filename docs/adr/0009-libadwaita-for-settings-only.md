# libadwaita styles the settings window, and only the settings window

**Superseded by [ADR-0012](0012-raven-draws-every-window.md)**: Raven now draws
both windows. What still holds is the settings window's behaviour: changes
apply instantly, fields that trigger work commit on focus-out, and deleting a
Preset asks first and offers an Undo.

The settings window is an `Adw.PreferencesWindow`; the Overlay stays plain GTK4
with hand-written CSS.

## Considered Options

Adopting libadwaita everywhere would give the modern GNOME look for free, but
Adw paints its own opaque backgrounds and is opinionated about window
structure — precisely where the Overlay needs a bespoke translucent frame
(ADR-0008). Fighting it there would cost more than writing the CSS.

The reverse, hand-rolling the settings window too, means rebuilding preference
rows, groups and their dark-mode handling by hand for a form whose only
ambition is to look ordinary.

The two windows have different jobs, so they get different tools.

## Consequences

The settings window follows GNOME's convention and applies changes instantly,
with no Save or Cancel — a window that looked native and behaved otherwise
would be worse than either. Text fields that trigger work, the base URL and
token, commit on focus-out rather than per keystroke, so a half-typed URL does
not refetch the model list on every character.

No single setting is destructive enough to want a Cancel; the one field
worth fearing, the API token, is also the one nobody edits by accident.
Deleting a whole Preset is the exception — it takes a token and a system
prompt with it — so it asks first, and offers an Undo afterwards.
