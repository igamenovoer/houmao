# Stock Gateway Communication Smoke

A 210-second run used four real Kimi headless agents with the explicitly selected `cloud-api` / `deepseek-flash` model configuration. Stock CCCC v0.4.85 ran behind the authenticated shared gateway. The local ARM64 executable SHA-256 was `6a19d55d5a71168c2f7fadd5cc195467bd56302e4f8f0b7df0a613c040321308`.

This was a communication test with the GDN prefill brief as context. The agents performed no kernel compilation or benchmarks. Their initial four greetings each addressed the other three peers, covering all 12 directed routes. All 12 copies were explicitly retrieved and silently acknowledged during the active turns. The tester then submitted one recorded follow-up through an authenticated client to exercise automatic notification after the initial inboxes had drained.

The retained native ledger contains five messages. The shared service records 13 addressed copies, 13 retrievals and 13 acknowledgments. Each peer saved a status-only progress result. Native histories contain five messages for the sender and recipient of the follow-up and four for the other two peers. One confirmed accepted count notice appeared in the native main journal. It measured 271 UTF-8 bytes and contained no greeting body marker.

All four agent cleanup receipts were retained, and the isolated gateway and daemon stopped. Detailed native journals, service metadata, release/cutoff records and client results remain in the private run evidence. Credentials and private model environment contents are excluded from this report.

The first report collector assumed the Web runtime's manifest journal field and failed on the headless manifest. The collector now discovers the selected main journal under the captured fixture home, and the report was recovered from the retained run without replaying agent actions. Three initial prompt calls returned completion and one returned `FixtureError`. The successful message, retrieval and ACK evidence remains attributable independently of that prompt-call result.

No processing or complete model-presentation observations were recorded. Those outcomes remain unknown. This smoke qualifies the observed communication paths and bounded count notice only. It supplies no kernel correctness, speedup, team selection or full twenty-minute CUDA experiment result.
