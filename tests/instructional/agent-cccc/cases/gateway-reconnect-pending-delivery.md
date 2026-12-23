# Catch Up After Subscription Loss

Run the burst command. It disconnects only the receiver’s plugin, submits the first message while the subscription is down, then reconnects under the same binding. Verify that the first message appears alongside the other five and that its sender sees progress limited to the addressed registration. The service must preserve notice coverage and acknowledgment state across reconnection. Exercise service restarts and late settlements separately with the [stock recovery tests](../../../integration/cccc/test_stock_recovery.py).

Use the [bundle instructions](../README.md) for setup and cleanup.
