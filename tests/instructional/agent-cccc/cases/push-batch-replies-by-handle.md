# Check Push Batching and Reply Ancestry

Run [Read CCCC Chat During a Busy Turn](gateway-queue-wait-and-read.md) for a coalesced push notice and bounded reads. Run the [two-agent round trip](two-agent-chat-round-trip.md) to check that the agent selects a message, replies by its handle, and preserves its native CCCC parent.

The burst verifies the count after out-of-order acknowledgment. The round trip records one selected message’s retrieval, acknowledgment, and exact-parent reply.
