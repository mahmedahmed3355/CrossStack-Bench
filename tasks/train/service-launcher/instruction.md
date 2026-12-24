The service in `/app/service` is fine, but the scripts in `/app/deploy` that run it are not. Fix them so they match
`docs/SPEC.md`.

1. `start.sh` says "started" at once, even if the service is still loading or could not start. After a crash of the machine
   it says "already running" when nothing runs, and when two people call it at the same moment, there are two copies that
   fight for the port.
2. `stop.sh` cuts off requests that are still running, and afterwards worker processes are left behind.
3. When the service crashes, it stays down until somebody notices. `supervise.sh` was meant to take care of that, but it only
   starts the service once. It must not try forever if the service cannot run.

You may change the scripts in /app/deploy and add files there, but not `launcher.env`: every machine has another one. Do not change
`service/` or `docs/`.
