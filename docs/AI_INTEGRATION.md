# Local MCP integration

Aera can start a local, stdio-based MCP server for one company file:

Run from the Aera checkout (or its editable installation):

```powershell
aera mcp-serve "D:\Accounting\Example.aera"
```

The server runs as the current Windows user, is bound to that company, and
starts with viewer permissions. It exposes company overview, source-backed
accrual reports, and journal-proposal validation. Proposal validation never
posts; Aera's ordinary approval workflow remains required. Cash- and tax-basis
reports are unavailable through this provider until their settlement and tax
adjustment sources are represented.

For an encrypted company, provide its password through an environment variable
before starting the process. The default variable is `AERA_ENCRYPTION_PASSWORD`;
select another variable with `--password-env NAME`. The password is not
accepted as a command-line argument by this command.

Configure an MCP-capable local host to launch this command as a stdio server.
This command does not launch Ollama, install or configure OpenClaw, or make a
remote listener. The Project Atlas adapter and durable multi-user identities
remain separate work. Native company access depends on the supported GnuCash
build and Python bindings being installed; the current checkout does not yet
have the compiled binding extension, so native-backed tools cannot run until
that build blocker is resolved.

## OpenClaw

With the Aera editable install available on the OpenClaw Gateway host, register
the local command and probe it:

```sh
openclaw mcp add aera \
  --command aera \
  --arg mcp-serve \
  --arg "D:\Accounting\Example.aera"
openclaw mcp doctor aera --probe
```

If the Gateway cannot resolve `aera`, use the full path to the Aera console
script for `--command`. For encrypted files, make
`AERA_ENCRYPTION_PASSWORD` available to the Gateway process before probing.
OpenClaw's current stdio server registration and `doctor --probe` behavior is
documented in its [MCP connection guide](https://docs.openclaw.ai/tools/mcp).
