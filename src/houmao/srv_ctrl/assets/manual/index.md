# Houmao Operator Manual

Use this manual to choose a Houmao workflow and verify its result. The manager launches and controls workers through their supported native interfaces. Use each command's `--help` for its arguments and options.

## Command Help and Usage Errors

Open command help before choosing a target or connecting to a service. Run `houmao-mgr agents self --help` for installed commands and `houmao-mgr agents single work submit --help` for attributed work. Inside a managed runtime, `houmao-mgr agents self capabilities` returns authorized operations and instance bindings. For raw signed HTTP, use `houmao-mgr internals gateway call --help`.

Put `--print-json` before the command or after the final subcommand's arguments. Set `HOUMAO_CLI_PRINT_STYLE=json` to use JSON by default. The last explicit print flag takes precedence over the environment. On a usage error the command exits nonzero and writes one JSON object to stderr. The `error` object contains `code` (`usage_error`), `reason`, `message`, `command_path`, `parameters`, and a copyable `help_command`. The parameters list contains recognized argument and option names when available. Submitted argument values stay private.

## Common Requests

- Launch a reviewer for this repository. `houmao-mgr manual start first-agent`
- Find the workers and profiles I already have. `houmao-mgr manual start existing-project`
- Ask a worker to do something and check its result. `houmao-mgr manual operate turns`
- Leave a durable note for a worker. `houmao-mgr manual communicate mail`
- Have a builder and reviewer work together. `houmao-mgr manual coordinate team`

## Catalogs

- `houmao-mgr manual start` covers first use, existing projects, and selecting the right target.
- `houmao-mgr manual prepare` covers credentials, reusable definitions, and launch choices.
- `houmao-mgr manual operate` covers inspection, work submission, lifecycle, and memory.
- `houmao-mgr manual communicate` covers mail, mailbox bindings, gateways, and wakeups.
- `houmao-mgr manual coordinate` covers operator-directed teams, workspaces, and recurring loops.
