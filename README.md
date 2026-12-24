# Setup Linux or macOS machine for Software Development

## One-Time Setup

```
make conda-env
```

## Start Environment

```
make shell
cd {fedora|mac}
sudo ./setup-all
```

## Silverblue Go development

[Install the shared Go toolchains](silverblue/go-toolchains/README.md) for
host and ChatGPT Desktop terminals. Projects can keep calling `go` and `gofmt`.

## Run AI harness updates now

Run `scripts/update-ai-harnesses --dry-run` to preview the commands, then
`scripts/update-ai-harnesses` to run them as the current user on this machine.
The script starts the services for active Claude, ChatGPT and Antigravity
desktop timers, the Codex CLI runtime, and Claude, Codex and agy headless
preparation or CLI sync timers. It leaves timer schedules unchanged.

The script waits for each service, continues after failures and exits nonzero
if any job fails. It prints the journal command for each failed service.
To sync a newly prepared release, run it on the build host first, then on
each client.

## Deploy staged agent CLIs

On the build host, preview local candidates with
`scripts/deploy-ai-harnesses --dry-run`, then run `scripts/deploy-ai-harnesses`
to activate all available candidates for new launches through `~/.local/bin`.
To deploy a subset, name the CLIs, for example
`scripts/deploy-ai-harnesses claude codex` or `scripts/deploy-ai-harnesses agy`.

The script checks the selected candidate receipts, staged executables and
launcher ownership before activation. It skips missing receipts only when
no names are given and fails if none are available. Each CLI switches
independently. Running sessions and headless services keep their releases.
See [headless harnesses](silverblue/headless-harness/README.md) for client
sync, service cutover and rollback.

## Public examples and test records

Use machine roles such as *build host*, *agent host*, and *desktop* in
documentation, filenames, test fixtures, and commit messages. Keep real
hostnames and SSH destinations in local configuration. The examples use
`image-source` as the SSH alias for an image build host.

Run the local publication check before sharing new configuration or captures.

```sh
scripts/check-public-tree --staged
scripts/check-public-tree --base origin/master --ref HEAD
```

The first command reads the index. The second checks the proposed tip and
each incoming commit tree and subject. Check the outgoing branch name with
`--ref <branch>`. For deployment-specific checks, set `PUBLIC_TREE_TERMS` to
the path of a private file outside the repository containing one literal per
line. Matching is case-insensitive. Reports identify categories and locations
and redact paths containing a match.

Review new binary assets and their metadata before adding a digest to the
check. Review new endpoints and captures by hand as well. The structural
rules recognize common network identifiers and credential formats, and the
private dictionary covers locally known names.
