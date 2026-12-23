# Go on Silverblue

Run these commands from the repository root as the desktop user on a
Linux x86-64 host or in its bundled ChatGPT Desktop terminal. The host needs
Python 3, rootless Podman and Buildah. Keep `~/.local/bin` on PATH in both
shells. Desktop needs the shared checkout, shared home and `flatpak-spawn`.

```sh
silverblue/go-toolchains/install
go version
go1.24 version
go1.26 version
```

The installer checks for unmanaged command names, pulls missing official
Bookworm images by immutable platform digest, verifies each compiler offline
and leaves a Buildah working container per pin. This keeps the image referenced
during normal Podman pruning. `buildah rm -a` removes that protection.
Rerun the installer after cleanup or pin changes. It keeps older pins available.
Review `buildah containers` before retiring an obsolete pin by its exact name.

## Selection

1. Use `go1.24` or `go1.26` to select a particular track. The corresponding
   formatters are `gofmt1.24` and `gofmt1.26`.
2. Plain `go` in a checkout with an adopted `pb-tools/go` uses that launcher
   on the host. Review both `pb-tools/go` and `pb-tools/tool-timing` first.
   Run `silverblue/go-toolchains/install --trust-playbook /path/to/checkout`
   from this repository to approve those exact files for that checkout.
   A changed launcher needs fresh review. The playbook manages its own
   images, timing and version policy. Plain `gofmt` uses the machine pins.
3. Otherwise use the active `go.work` or nearest `go.mod`. Select the higher
   of the minimum `go` version and a numeric `toolchain goX.Y.Z` suggestion.
   Use `GOWORK=off` to select the module alone. With no requested version the
   default is 1.26. The initial pins are 1.24.13 and 1.26.12.

An unavailable minor or too-low patch fails with guidance. Ordinary invocations
use `--pull=never` and `GOTOOLCHAIN=local`. To add a track, look up the Linux
amd64 child manifest of the official `docker.io/library/golang:PATCH-bookworm`
index with `skopeo inspect --raw`. Review the digest and add the minor, patch
and digest to `PINS` in `go_tool.py`. Run the installer and checks again.

## Files and execution

Desktop forwards commands to the host with the same working directory.
Use a checkout visible at the same path on both sides. Guest-private paths
such as Desktop's temporary directory may be unavailable. The host runs an
ephemeral container with the checkout mounted read-write at its original
path, including subdirectories. A surrounding Go workspace expands the mount
to the workspace root. Outside Git, run from a module or a dedicated working
directory. Podman's `:z` applies shared SELinux labels to mounted trees.
Use a dedicated development environment for dependencies outside the mount,
private credentials or additional native packages.

The host stores caches under `~/.cache/go-toolchains/<hash-of-root>/`.
Versions share module downloads in one project and use separate build caches.
`go install` writes to the project's cached `bin` directory. For host commands
build into the checkout and run the project's normal installer in the shell.
`go env` paths describe the container. The launcher forwards Go target,
cgo, flag, workspace and concurrency settings listed in `FORWARD`.

## Verification

```sh
python3 -B silverblue/go-toolchains/test_go_tool.py
silverblue/go-toolchains/smoke-test
```

Run the smoke test from both shells. It builds in a disposable module,
checks formatter output and ownership, and deliberately exercises a rejected
Go 1.24 build in a 1.26 workspace. The expected final line is
`Go launcher smoke test passed`.
