# Copy the Reply as both text/html and text/plain

The Reply is Markdown. Pasted into Word or Google Docs as plain text it arrives full of literal `**` and `*`; converted to rich text it would arrive in a code editor stripped of the Markdown the user wanted. Instead of choosing, the Daemon converts the Reply to HTML with `markdown-it-py` and offers the clipboard both representations at once (`Gdk.ContentProvider.new_union`). Word, LibreOffice, Slack and Google Docs take `text/html` and render real formatting; editors and terminals take `text/plain` and receive the raw Markdown untouched. One Copy action, no user-facing toggle.

## Consequences

The model's structural choices become document structure downstream: a `#` heading pastes into Word as a real Word heading, not as bold text. This is intended but occasionally surprising.

Wayland's clipboard is owner-based, so copied content is only available while the owning process lives. Killing the Daemon empties the clipboard of anything OverlAI put there — normal behavior for any application, but worth knowing before debugging it as a bug.
