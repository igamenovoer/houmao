Houmao 3.2.0 starts managed agents with a gateway by default. Agents can discover available operations through `houmao-mgr` and recover a CCCC send or reply when its receipt is lost.

## Added

- **Operation discovery.** Use `houmao-mgr agents self --help` offline to explore installed commands. Run `houmao-mgr agents self capabilities` in a managed session to see the operations and plugin instances its signing identity can access. [Manager CLI](https://igamenovoer.github.io/houmao/reference/cli/houmao-mgr/)
- **Managed CCCC chat and deferred Mail.** The optional plugin provides `agents self chat` and `agents self cccc-mail`. Inbox and history show 50-character previews. Use `chat get-body` to export the original bytes, or reconcile a lost write with `agents self operations reconcile OPERATION_ID`. Read and progress updates are silent. [CCCC guide](https://github.com/igamenovoer/houmao/blob/v3.2.0/packages/houmao-cccc/README.md)

## Fixed

- **Kimi Web prompt outcomes.** Task notifications preserve the original prompt identity. A prompt call waits for the native journal to record completion, interruption, or failure. If the host exits first, Houmao reports an uncertain outcome. [Kimi Web](https://igamenovoer.github.io/houmao/reference/run-phase/kimi-web/)

## Upgrade Notes

- Choose the gateway mode at launch. For a bare agent, pass `--no-gateway`. Replace live `gateway attach` and `gateway detach` workflows with a fresh launch in the desired mode. After gateway loss, `relaunch` can retain the signing identity when it verifies the original body and CCCC registration. Use `relaunch --full` to rotate the key. [Gateway lifecycle](https://igamenovoer.github.io/houmao/reference/gateway/operations/lifecycle/)
- Update scripts to use scoped `work submit`, `control prompt`, `control interrupt`, and `email` commands. Raw signed HTTP calls now live under `houmao-mgr internals gateway call`. [Manager CLI](https://igamenovoer.github.io/houmao/reference/cli/houmao-mgr/)
- CCCC users should build the optional `houmao-cccc` 0.4.0 wheel from this tag and install it alongside Houmao 3.2. It requires a protocol 2 receiver with managed chat inbox support. [Plugin installation](https://github.com/igamenovoer/houmao/blob/v3.2.0/packages/houmao-cccc/README.md)

## Installation

```bash
uv tool install 'houmao==3.2.0'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.2.0
```

[Compare v3.1.0 and v3.2.0](https://github.com/igamenovoer/houmao/compare/v3.1.0...v3.2.0)
