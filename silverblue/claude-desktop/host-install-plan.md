# Desktop apps on the host: evidence and rollout

Status on 2026-12-29: implemented for Claude, ChatGPT and Antigravity. One
desktop runs Claude and Antigravity on the host. [How it works](../lib/README.md#host-runtime)

## Evidence

The [host trial](README.md#host-trial) ran Claude 19.39161.7 on a Fedora 45
Silverblue desktop. Sign-in, dictation and Chinese input worked, and the app's
terminal found the same `git` as a host terminal. Dictation and Chinese input
also worked in the deployed Antigravity.

On the build host, all three installers deployed and ran their apps in a headless
GNOME session with empty profiles:

| | Claude | ChatGPT | Antigravity |
|---|---|---|---|
| Version | 20.3155.2 | 26.1218.102019 | 2.43.1-4643048328658944 |
| Linked libraries | all found | all found, with the bundled OpenSSL 3 | all found |
| Window, sandboxed renderers | yes | yes | yes |
| Link reaches the running app | yes | yes | yes |
| `--deploy` refuses while open | yes | yes | yes |
| `--deploy --force` closes, replaces, reopens | yes | yes | yes |
| Copy | 0.7 GB | 2.0 GB, including Chrome | 0.6 GB |

## Not yet tested on the host

- ChatGPT while signed in, including Chinese input.
- ChatGPT's Remote Control with a real TPM key, and browser control through the
  Chrome extension.
- Notifications, MCP servers, hooks and OpenCL. The container set
  `RUSTICL_ENABLE`; the host uses whatever the desktop session sets.
- Quitting from the tray menu. The headless session has no tray, so SIGTERM was
  used.
- Automatic updates of an idle Claude. The signed-in trial kept
  `cowork-linux-helper` and `disclaimer` running, and the idle check treats
  those as active work, so updates may wait until Claude is closed.

## Rollout

1. Switch one desktop. Build a new ChatGPT image first: older ones fail the
   library check.
2. Check the list above, then update, roll back, and let the timer update an
   idle app.
3. Switch the remaining desktops.
4. After two weeks without needing `--container`, consider removing it with the
   container-only workarounds, the trial script, and the libraries the host
   install doesn't use (about 1.1 GB of the Claude image).
