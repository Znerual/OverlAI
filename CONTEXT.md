# OverlAI

A keyboard-summoned overlay for sending what you were just looking at — or just hearing — to a self-hosted LLM server, and getting an answer back onto the clipboard. Its purpose is to make consulting a local LLM a reflex rather than a task.

## Language

**Overlay**:
The single window OverlAI presents: a Context field, a Question field, a Reply pane, a Copy button, a settings button, and a close button.
_Avoid_: Popup, panel, HUD, modal

**Daemon**:
The resident process that owns the Overlay, holds the Conversation, and serves the clipboard. Starts at login and outlives any individual use.
_Avoid_: Server, background app, service (reserve "service" for the systemd unit)

**Client**:
The short-lived process a Hotkey launches. It does nothing but poke the Daemon's socket and exit.
_Avoid_: Launcher, trigger, stub

**Hotkey**:
Either of the two GNOME custom keybindings that run the Client. Never used alone where which one matters.
_Avoid_: Shortcut, keybind, accelerator

**Summon hotkey**:
The Hotkey that toggles the Overlay between shown and hidden.
_Avoid_: Open shortcut, main hotkey

**Capture hotkey**:
The Hotkey that begins a Capture without showing the Overlay first, then Restores it with the Shot attached. A cancelled Capture leaves nothing on screen: the Overlay never appears.
_Avoid_: Screenshot shortcut, quick capture

**Listen hotkey**:
The Hotkey that begins and ends a Listen without showing the Overlay first, then Restores it with the Transcript attached. Pressed once it starts listening; pressed again it stops and the Overlay appears.
_Avoid_: Record shortcut, mic hotkey

## Overlay lifecycle

**Show** / **Hide**:
Making the Overlay visible or invisible. The Hotkey toggles between these. Hiding preserves the Conversation, both fields and scroll position; Showing preserves all of that too, except that Context is refilled from the clipboard whenever the clipboard holds text OverlAI did not itself put there.
_Avoid_: Open, minimise, dismiss

**Restore**:
Making the Overlay visible again after a Capture. Distinct from Show because it must *not* refill Context text from the clipboard: the user just chose what the Context should be.
_Avoid_: Reopen, un-hide

**Close**:
Hide plus Clear, triggered by Escape or the close button. The user's way of saying "done, forget it."
_Avoid_: Quit, exit (those mean stopping the Daemon)

**Clear**:
Discarding the Conversation and both fields, returning the Overlay to a blank sheet.
_Avoid_: Reset, new chat

**Stale**:
A hidden Conversation untouched for longer than the idle timeout. A Stale Conversation is Cleared on the next Show, so a Hotkey press never resurrects yesterday's thread.
_Avoid_: Expired, old

## Conversation

**Conversation**:
The ordered exchange of messages within one Show/Close cycle. Never persisted to disk and never resumed after a Clear or a Daemon restart.
_Avoid_: Session, history, thread, chat

**Context**:
The material a Question is *about*: Context text, a Shot, a Transcript, Documents, or any combination of them. Distinguished from the Question by authorship — Context is quoted from elsewhere, the Question is written by the user.
_Avoid_: Input, selection, prompt, payload

**Context text**:
The textual half of Context — the contents of the Context field. Auto-filled from the clipboard on Show when the clipboard holds non-empty text that is not a previously copied Reply. Sent wrapped in explicit delimiters, once, with the first message of a Conversation.
_Avoid_: Pasted text, clipboard text

**Shot**:
The image half of Context: one screenshot, held in memory as PNG bytes and never written to disk by us. At most one Shot is attached at a time. Unlike Context text, a Shot travels with the message it was attached to rather than only the first one.
_Avoid_: Screenshot, capture, image, attachment, grab

**Document**:
A file the user added as Context, held as the text read out of it: a PDF's text layer, or a text file as it is. Added with the Add file button or by dropping files on the Overlay, any number at a time. Like a Shot it travels with the message it was attached to; unlike a Shot it then stays in the Conversation's history, because it is text. A dropped or picked image is not a Document: it becomes the Shot.
_Avoid_: File, attachment, upload

**Capture**:
The act of obtaining a Shot: the Overlay is not on screen, GNOME's own screenshot picker opens through the desktop portal, and the Overlay is Restored with the result attached. Reached from the camera button, from within the Overlay, or from the Capture hotkey with the Overlay never shown. A Capture the user cancels changes nothing, and is refused outright while a Reply is streaming.
_Avoid_: Snip, grab, screenshot (as a verb)

**Transcript**:
The spoken half of Context: attributed speech from AudioAgent, held as an ordered list of Turns rather than as text, because a Turn carries the voice print its Speaker was matched to and the Overlay can name it. At most one Transcript is attached at a time. Never written to disk by us.
_Avoid_: Recording, audio, transcription, dictation

**Turn**:
One stretch of speech in a Transcript: a Speaker, what they said, when they said it, and which Role it arrived on. Borrowed from AudioAgent's language deliberately, with the same meaning.
_Avoid_: Line, segment, utterance

**Speaker**:
The person a Turn is attributed to. Either a name AudioAgent has resolved, or unresolved — `Unknown`, or a minted label like `SPEAKER_03`. An unresolved Speaker is the only one the Overlay offers to name.
_Avoid_: Voice, participant, person

**Role**:
Which side a Turn arrived from — the microphone or the system output. AudioAgent's word. Shown only where the Speaker is unresolved, since a name is more use than a side.
_Avoid_: Channel, track, source

**Listen**:
The act of obtaining a Transcript: the Overlay is not on screen, AudioAgent is asked to listen, and a second press stops it and Restores the Overlay with the Transcript attached. Reached from the microphone button or from the Listen hotkey. Unlike a Capture, a Listen reaches *backwards*: it begins with the Pre-roll, audio AudioAgent had already buffered before the request existed.
_Avoid_: Record, capture (reserved for Shots), dictate

**Pre-roll**:
How far back a Listen reaches — the audio already buffered when it began. Shared by every Preset.
_Avoid_: Lookback, backfill, history, buffer

**Question**:
The user's own instruction — the contents of the Question field. What distinguishes it from Context is authorship: the Question is written by the user, the Context is quoted from elsewhere.
_Avoid_: Prompt, query, message

**Reply**:
The model's answer to a Question, as Markdown. Streamed into the Reply pane as it arrives.
_Avoid_: Response, completion, output, answer

**Thinking**:
Reasoning content a hybrid-reasoning model emits before its Reply. Never displayed and never copied; suppressed at the request level by default.
_Avoid_: Reasoning, chain of thought, scratchpad

## Configuration

**Preset**:
One way of asking, under a name no other Preset shares: a Backend, the API token for it, the Model and Quant chosen from what that Backend offers, and the request settings — temperature, max tokens, system prompt, Thinking on/off. There are any number of Presets and exactly one is selected; every Question goes to the selected Preset, including a follow-up after a switch mid-Conversation. Where to listen and the Appearance are not part of any Preset.
_Avoid_: Profile, config, options, backend (the Backend is only the server)

**Backend**:
The OpenAI-compatible server a Preset points at, addressed by its base URL. Several Presets may share one Backend, each carrying its own token.
_Avoid_: Server, provider, endpoint (reserved for AudioAgent's address), connection

**Appearance**:
The settings that govern how the Overlay looks: Scheme, Glass, and the two font sizes. Shared by every Preset, because it changes nothing about what is sent to the Model.
_Avoid_: Theme, style, look

**Scheme**:
Whether the Overlay renders dark, light, or follows the desktop's own setting. Following is the default, and a change to the desktop's setting reaches a resident Overlay immediately.
_Avoid_: Theme, mode, dark mode

**Glass**:
The Overlay's translucency: a see-through frame with Panels held at a higher opacity behind the text. One setting drives both, and in a light Scheme it refuses to go as thin as it will in a dark one.
_Avoid_: Transparency, opacity, blur (there is no blur)

**Panel**:
One of the regions holding text — Context, Question, Transcript, Reply. What distinguishes a Panel from the frame around it is that a Panel must stay readable over anything the Glass reveals.
_Avoid_: Box, field, card

**Model**:
A base model offered by a Backend, identified without its quantization suffix (`qwen3.8-27b`). Embedding models are not Models: they cannot answer a Question.
_Avoid_: LLM, backend

**Vision model**:
A Model that can read a Shot, which LM Studio reports as `type=vlm`. Attaching a Shot to a Model that is not one is refused before the request is sent, rather than silently answered from the text alone.
_Avoid_: Multimodal model, VLM, image model

**Quant**:
The quantization variant of a Model, the suffix after `@` in a server model id (`q6_k_xl`). Chosen separately from the Model; some Models have none.
_Avoid_: Variant, precision, quantisation (use the short form)

## The audio side

**AudioAgent**:
The separate always-on service that owns the microphone, the models and the Speakers. OverlAI is only its client: it holds no audio, loads no models, and stores no voice prints. Never a Backend, and never called one.
_Avoid_: The audio server, the transcription backend

**Centroid**:
AudioAgent's persistent voice print for one Speaker. OverlAI never holds or stores one; it only passes the id back when naming a Speaker, so that naming is permanent and applies wherever that voice was heard before.
_Avoid_: Embedding, voiceprint, fingerprint

**Standby**:
AudioAgent buffering audio with nothing being transcribed. AudioAgent's word, and a precondition rather than a thing OverlAI does: without it there is no Pre-roll.
_Avoid_: Idle, listening (reserve "listening" for an open Listen)
