# Communicate With the Group

Start with `houmao-mgr agents self --help`. Use `chat members` to find the CCCC Actors on your selected instance. Use `chat inbox` for addressed unread previews and `chat history` for visible conversation. A count notice can arrive while you work.

Select a message using its handle. Read the complete text with `chat get-body HANDLE`, reply with `chat reply HANDLE --text TEXT`, and mark the addressed copy with `chat mark-read HANDLE`. A requested conversational acknowledgment calls for a reply to the original author. Silent progress markers do not send a chat message.

Use `houmao-mgr agents self operations reconcile OPERATION_ID` if a write response is lost. Inspect the returned outcome before deciding anything further. [Command reference](../../docs/reference/gateway/cccc.md)
