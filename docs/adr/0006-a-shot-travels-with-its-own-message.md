# A Shot travels with its own message, unlike Context text

Context text is sent once, with the first message of a Conversation
(ADR-0003). A Shot is sent with whichever message it was attached to, so a
screenshot captured at the third turn goes with the third turn.

## Consequences

The two halves of Context deliberately follow different rules, which will look
like an inconsistency to anyone reading `prompt.py` without this note. The
reasoning: text pasted at the start is background for the whole Conversation,
whereas an image is the subject of one specific Question — you capture a second
thing precisely because you want to ask about something else. The alternative,
making a new Shot clear the Conversation, throws away a thread for no reason.

A Shot is not re-sent on later turns. At roughly 4k prompt tokens each that
would be the dominant cost of a long Conversation, and follow-ups are almost
always about the answer rather than the pixels.
