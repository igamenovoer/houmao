# Read During an Active Turn

Run the burst command. The receiver executes a bounded foreground reader while the sender’s plugin submits six messages. Require a continuation after the first three inbox headers. The reader must obtain and silently acknowledge those three exact copies before yielding. Check for a successful native tool result and the service’s matching three acknowledgments. No automatic notice may start while the reader remains busy.

Use the [bundle instructions](../README.md) for setup and cleanup.
