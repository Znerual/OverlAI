# The Overlay is translucent without blur, and Panels resist it

The Overlay's frame is translucent, but the three Panels holding text sit at a
higher opacity behind it, and in a light Scheme the whole thing clamps to a
higher minimum than it will in a dark one.

## Considered Options

The obvious implementation — one alpha applied to the whole window — was
rejected because of a constraint that is invisible in the code: **GNOME 46
offers no backdrop-blur API to ordinary applications**, and no blur extension
is installed. Every translucent HUD worth copying (macOS, Windows Acrylic,
GNOME's own shell surfaces) blurs what shows through, which is what keeps text
legible over an unknown backdrop. Without blur, whatever is behind the window
arrives at full detail and contrast.

So the translucency is spent where it reads as glass and costs nothing — the
frame, header and margins — while the Panels stay near-solid. The user asked
for both a transparent background and *higher* contrast text; this is the only
arrangement that delivers both rather than trading one for the other.

The light clamp exists for the same reason: light glass over a white page has
no edges. Dark glass survives almost any backdrop, light glass does not, so
the slider means "how glassy" in both Schemes but bottoms out sooner in light.

## Consequences

Since [ADR-0012](0012-raven-draws-every-window.md) the Panels are Raven glass
(frosted by default) rather than CSS colours. The glass tints and rims what
shows through, but GNOME still offers no blur, so the opacity split below
still applies.


There are two opacity values in play, derived from one setting. A future
reader finding the slider not reaching what it says in light mode should look
here rather than "fixing" the clamp. If a blur extension is ever assumed, this
whole arrangement can be simplified — but it would then depend on an extension
the user may uninstall.
