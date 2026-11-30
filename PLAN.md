# Desktop runtime compatibility checks

Compare the retained Distrobox environments on evox1 with the three direct
Podman desktop apps. Keep measured behavior, the review decision, and the
method of observation distinguishable.

| Work | Status | Verification |
| --- | --- | --- |
| Inspect the existing inventory and launcher | Complete | Confirmed container names, host font integration and previous hardware and session checks. |
| Build a desktop-user probe | In progress | Check symbol and CJK fallback, agent communication and timezone. Test failure and unavailable cases. |
| Build a host collector and offline comparison | In progress | Capture normalized observations and compare with a saved baseline. Exercise stopped and retired legacy containers. |
| Integrate and run on evox1 | Planned | Capture a baseline, run a repeat comparison, and exercise a disposable Antigravity candidate with and without host fonts. |
| Reconcile inventory and document use | Planned | Record observed differences and outstanding decisions, distinguish exec probes from app behavior, and verify the documented commands. |

Commit the probe, collector, and reviewed baseline/documentation in separate
chunks. Keep account sign-in, Remote Control pairing, and visual inspection
of the actual permission prompt as interactive acceptance checks.
