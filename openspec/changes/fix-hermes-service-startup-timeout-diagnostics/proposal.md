# Proposal

## Why

Fresh Hermes agents now share a prepared installation, but a stalled service in v3.2.0 gives the operator only `Native service startup timed out`. The error omits the last startup step, and fresh-launch rollback can delete the private log the operator needs to investigate. [Issue #106](https://github.com/igamenovoer/houmao/issues/106) · [Live verification](../../../.imsight-arts/project-mgr/agent-driven-testing/reports/20261127T100200Z-agent-hermes.md)

## What Changes

- Track the last startup step entered by the individual Hermes service, from profile activation through publication of readiness.
- When the service's 45-second wait expires, tell the execution-owner operator how long Houmao waited and which step the supervisor last reported. If the step is unavailable, identify the readiness signal the manager was waiting for.
- If this launch has a verified private provider log, retain it through rollback and include its owner-local path in the timeout error. The log contents stay in the private file.
- Continue to decide readiness from the service descriptor and a successful probe of the expected native session. A specific startup failure still reaches the operator through the existing failure record.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `hermes-agent-runtime` gains a testable contract for timeout diagnostics on managed Hermes service launch and explicit relaunch. [Current Hermes runtime specification](../../specs/hermes-agent-runtime/spec.md)

## Impact

The change affects the Hermes ACP adapter, the service supervisor, and the manager's timeout handling in the execution-owner context. It uses the runtime's existing private diagnostic retention and the existing manager error surfaces. [ACP startup](../../../src/houmao/agents/realm_controller/backends/hermes_acp_service.py) · [Service runtime](../../../src/houmao/agents/realm_controller/backends/service_runtime.py) · [Startup rollback](../../../src/houmao/agents/realm_controller/startup_rollback.py)

The Hermes operator reference will explain the error. Regression coverage will force the per-service deadline and open the advertised file after fresh-launch cleanup. [Hermes service reference](../../../docs/reference/run-phase/hermes-modes.md#service)
