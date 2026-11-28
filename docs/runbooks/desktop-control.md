# Runbook: desktop control left on (JarvisDesktopControlLong)

1. Dashboard Emergency screen lists the grants with who granted them and why. Revoke what you no longer need (or "Revoke all").
2. `GET /v1/audit?type=desktop.action` lists every action taken under the grant. Unexpected actions: activate the emergency stop and follow [audit-chain-broken](audit-chain-broken.md) if the trail looks wrong.
