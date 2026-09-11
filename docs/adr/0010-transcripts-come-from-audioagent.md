# 10. Transcripts come from AudioAgent, which OverlAI is only a client of

Date: 2026-09-10

## Status

Accepted

## Context

Context could be text or a Shot. It should also be able to be speech — both
sides of a conversation, attributed to named speakers — because the question
worth asking is often about what was *just said*.

A working implementation of that already existed in a sister project,
AudioAgent: per-source capture of the microphone and the system output monitor,
Silero VAD, faster-whisper `large-v3-turbo`, pyannote
`speaker-diarization-community-1`, and persistent voice prints with cosine
matching, so speakers arrive already named.

The question was whether OverlAI should run any of that itself. Measured on the
development machine, it should not:

- The GPU is an **8151 MiB** card. AudioAgent's resident model set is
  **3388 MiB**. Loading a second copy alongside it failed outright with
  `RuntimeError: CUDA failed with error out of memory`. Reuse is not a
  preference here; a second copy does not fit.
- Vendoring means OverlAI acquires torch, CTranslate2, pyannote, a
  `pytorch-cu130` index, an `HF_TOKEN` gate, multi-gigabyte model downloads,
  and two `dlopen` shims reconciling CTranslate2's cu12 cuBLAS against torch
  cu13. OverlAI's runtime dependencies are `httpx` and `markdown-it-py`.
- The voice prints have to live in exactly one place. Two stores that both
  learn from audio would disagree about who is who.

## Decision

OverlAI is a client. AudioAgent captures, transcribes, attributes and archives;
OverlAI asks for a Transcript over HTTP and displays it.

- Transport is HTTP to `http://localhost:8110` by default, configurable in the
  Preset. **Localhost is the only sensible value**: AudioAgent can only capture
  the machine it runs on, so a remote endpoint would transcribe the wrong room.
  It binds `0.0.0.0:8110`, which does not make it remote-appropriate. The port
  was 8010 until ports 8000-8050 were reserved for development work; a
  resident service does not belong in a range people bind ad hoc.
- A Listen is two calls: `POST /api/listen/start` with the Pre-roll wanted,
  then `POST /api/listen/{id}/stop`, which blocks while the audio is
  transcribed and returns the Turns. The wait is bounded by the Listen cap.
- Naming an unresolved Speaker is `POST /api/rename` naming the *Turn*, with
  `rename_all` false, so AudioAgent resolves that Turn's voice print and
  renames it. Naming the label instead would rename every voice that ever went
  unrecognised together. OverlAI never touches `speakers_db_v2.json`: one
  writer.
- AudioAgent is installed by OverlAI's installer as an optional step, pinned to
  a tag, and run as a systemd user unit. When it is absent or unreachable, the
  Listen control is disabled and the rest of OverlAI is unaffected.

## Consequences

- The Transcript feature has a hard dependency on a second service being up.
  `GET /api/status` is polled to decide whether to offer it at all, so the
  failure is a disabled button rather than an error after the fact. The poll
  runs at Daemon start and again on every Show and Restore, and the control
  starts insensitive rather than sensitive: the state before the first answer
  is "unknown", and offering a Listen then would be the error-after-the-fact
  this bullet exists to avoid.
- Nobody starts AudioAgent by hand. `overlai.service` declares
  `Wants=audioagent.service`, so starting OverlAI starts AudioAgent, and a
  machine where the installer skipped AudioAgent is unaffected — `Wants` on a
  missing unit is a no-op, which `Requires` would not be.
- The Hugging Face token stays AudioAgent's concern. The installer only checks
  that *some* token exists — `$HF_TOKEN`, or the one `huggingface-cli login`
  cached — and writes `.env` only from an explicit `$HF_TOKEN`. Copying the
  cached token would give AudioAgent a second source of it that could go
  stale.
- OverlAI's dependency list is unchanged: it already had `httpx`.
- A Transcript is held as structured Turns, not text, because naming a Speaker
  needs the centroid id per Turn. The consequence is that a Transcript is not
  hand-editable in the Overlay the way Context text is — corrections belong in
  AudioAgent's own UI, which owns the archive.
- Naming a Speaker from the Overlay is permanent: it renames a voice print
  that may already carry hundreds of matches, so every later recognition of
  that voice uses the new name. It reaches the entries of the Transcript's own
  session too. It does *not* rewrite entries already stored in other sessions,
  which keep the label they were written with. The Overlay has to say the
  first part out loud, because nothing about clicking a label suggests it.
- Transcripts are archived on AudioAgent's side and ephemeral on ours. This
  asymmetry is deliberate — a Conversation has never survived a Clear, and a
  meeting you asked about should still exist tomorrow.
