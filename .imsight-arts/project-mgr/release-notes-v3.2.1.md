## Hermes Service Startup

When a managed Hermes service launch or relaunch reaches its 45-second deadline, `houmao-mgr` now reports the last startup step recorded for that attempt. If the step is unknown, the error identifies the outstanding wait for readiness. A verified private provider log is retained through rollback, and the error tells the operator where to open it. [Hermes service reference](https://igamenovoer.github.io/houmao/reference/run-phase/hermes-modes/#service) · [Issue #106](https://github.com/igamenovoer/houmao/issues/106)

At the deadline, Houmao makes a final check for an explicit failure or a service that can verify the expected session. A successful probe completes the launch immediately.

## Installation

```bash
uv tool install 'houmao==3.2.1'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.2.1
```

[Compare v3.2.0 and v3.2.1](https://github.com/igamenovoer/houmao/compare/v3.2.0...v3.2.1)
