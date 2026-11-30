# Desktop runtime compatibility checks

Compare the retained Distrobox environments on evox1 with the three direct
Podman desktop apps. Keep measured behavior, the review decision, and the
method of observation distinguishable.

| Work | Status | Verification |
| --- | --- | --- |
| Inspect the existing inventory and launcher | Complete | Confirmed container names, host font integration and previous hardware and session checks. |
| Build a desktop-user probe | Complete | Nine tests passed with system Python, including Pango rendering and SSH agent replies. The probe also exercises Wayland, the desktop bus, private temporary storage and host-accessible GPU and TPM devices. |
| Build a host collector and offline comparison | Complete | Ten offline tests passed, including the case where Electron overwrites the environment exposed through procfs. Two independent captures on evox1 were byte-identical. All three direct Electron main processes were identified. |
| Integrate and run on evox1 | In progress | The same disposable Antigravity image rendered all three samples with the host font mount and failed all three without it. The final repeat produced zero drift, six capability failures and no incomplete direct checks. Archive and document these findings. |
| Reconcile inventory and document use | In progress | Record observed differences and outstanding decisions, distinguish exec probes from app behavior, and verify the documented commands. |

Commit the probe, collector, and reviewed baseline/documentation in separate
chunks. Keep account sign-in, Remote Control pairing, and visual inspection
of the actual permission prompt as interactive acceptance checks.
