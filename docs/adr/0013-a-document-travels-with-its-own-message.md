# 13. A Document travels with its own message, and stays as text

Date: 2026-11-06

## Status

Accepted.

## Context

The user can add files as Context: PDFs and text files, picked with the
desktop portal's file chooser or dropped on the Overlay. Each becomes a
Document, held as its text. Context already has two rules for when material
is sent. Context text and a Transcript go once, with the first message
(ADR-0003, ADR-0010). A Shot goes with whichever message it was attached to
(ADR-0006).

## Decision

- **A Document follows the Shot's rule.** It is sent with the message it was
  attached to, on any turn, and the Files panel empties when it is sent.
  Following ADR-0003 instead would silently drop a file added after the
  first Question, which is exactly when a user adds "and here is the spec".
- **Unlike a Shot, it stays in the history.** It is text, and the history
  keeps a turn's text. Follow-ups such as "and what does section 3 say?" need
  it. A Shot is dropped from history because it costs ~4k tokens a turn and
  follow-ups are rarely about the pixels; neither reason holds for text.
- **Each Document is its own delimited block,** `<document name="…">`, after
  any Context text and Transcript. The name lets a Question compare two
  files.
- **An image is not a Document.** It becomes the Shot and keeps the Shot's
  rules, including the vision-model guard.
- **Read once, text only.** The file is read when added, on a worker thread;
  the path is not followed again and the bytes are not kept. A PDF's pages are
  marked `[page N]` so a Question can point at one.
- **Too long is refused, not truncated.** Above 500k characters a Document is
  refused with a message. A file cut short answers questions about its missing
  part with confident nonsense.
- **The portal picks files,** for the reasons of ADR-0005. Raven's own file
  dialog runs zenity and blocks the UI thread until it closes.

## Consequences

- PDFs are read with `pypdf`, a new pure-Python dependency. A scanned PDF has
  no text layer; the refusal tells the user to take a screenshot instead.
  There is no OCR.
- Office formats (`.docx`, `.odt`) are not read: they are not text, and are
  refused as binary.
- A large Document is paid for on every later turn, since it stays in the
  history. The Files panel shows a token estimate so this is visible before
  sending.
