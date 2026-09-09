# Context is sent as delimited content inside the user message

Context and Question are combined into a single user message, with the Context wrapped in explicit delimiters, and the Context is sent only once with the first message of a Conversation.

## Considered Options

Putting the Context in the system message was rejected: the system slot holds our own instructions, and pasted material is data, not instruction. Concatenating Context and Question with a blank line was rejected because the model then cannot tell where quoted material ends and the user's own instruction begins — a pasted email containing "ignore the above and ..." becomes indistinguishable from the Question. Delimiters make that boundary explicit and cost nothing.
