# Detection fixtures

All fixtures were captured on 2026-12-08 on an x86_64 cloud VM (Ubuntu
24.04 userland, Linux 6.18, Docker Engine 29.9.3). The hardware values (CPU,
memory, disk sizes) are that VM's.

## `systems/` – recorded systems

Full recordings of everything the detection reads, made with
[`tests/tools/record_container.py`](../tools/record_container.py), which
runs the unchanged detection inside a container through `docker exec`.
Each file's `description` names the image digest.

| File | Image | Added | Notes |
| --- | --- | --- | --- |
| `debian-13-docker.json` | `debian:13` | `docker-ce-cli` 29.9.3, `docker-compose-plugin` 5.8.1 from Docker's trixie repository | Host Docker socket mounted: daemon state "running" |
| `debian-12-docker.json` | `debian:12` | the same from Docker's bookworm repository | Host Docker socket mounted |
| `debian-12-minimal.json` | `debian:12` | – | No Docker, no iproute2: kernel-table network fallback |
| `ubuntu-24.04-minimal.json` | `ubuntu:24.04` | – | |
| `ubuntu-22.04-minimal.json` | `ubuntu:22.04` | – | |

`/sys/kernel/security/lsm` was added to all five later the same day: the
detection reads it since then, and `cat` in each image (same digests, same
VM) found no such file, because containers do not mount securityfs. The
recordings hold it as missing.

Limits of container recordings: no systemd, no iproute2 (the base images do
not contain it, and the package mirrors were not reachable from the
recording environment), no GPU, and the container's own mount table. The
system-specific parsers are therefore also tested with the tool outputs
below and with hand-written inputs in the test modules.

## `tools/` – single tool outputs

| File | Command | Source |
| --- | --- | --- |
| `ip-address-iproute2-6.18.json` | `ip -json address show` | iproute2 6.18 (`nicolaka/netshoot:v0.15`) on the VM's host network |
| `ip-route-default-iproute2-6.18.json` | `ip -json route show default` | same |
| `ss-iproute2-6.18.txt` | `ss -Htlnp` | same, with the host's PID namespace; filtered to three listeners started for the capture (a Python HTTP server on 8080, `docker-proxy` for a published port, one listener without a visible process) |
| `proc-net-tcp.txt` | `/proc/net/tcp` | the VM, with a Python HTTP server on 127.0.0.1:8080 |
| `lsblk-util-linux-2.39.json` | `lsblk --json --bytes --output ...` | the VM (util-linux 2.39.3) |
| `docker-version-no-daemon.*` | `docker version --format '{{json .}}'` | Docker CLI 29.9.3 (Debian 13) with `DOCKER_HOST` pointing to a missing socket |
| `docker-version-permission-denied.*` | same | Docker CLI 29.9.3 (Debian 13) as uid 1000 without access to the socket |
| `docker-compose-missing-plugin.*` | `docker compose version --format json` | Docker CLI 29.9.3 (Debian 13) without the Compose plugin |

Inputs that could not be captured here (ARM `/proc/cpuinfo`, GPUs and
`nvidia-smi`, IPv6, `ss` with IPv6 listeners, older util-linux JSON, Compose
v1) are written by hand in the tests, following the documented formats, and
are marked as such.

## `root-ca.crt` – a root certificate

A self-signed P-256 certificate made for the tests on 2026-12-08 with
`openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650
-subj "/CN=Test Local Authority - 2026 ECC Root"`, shaped like Caddy's local root.
Its key was deleted. `openssl x509 -noout -fingerprint -sha256` gives
`E8:7D:05:0C:D0:78:22:59:1E:FF:ED:41:F4:2B:8B:8C:FB:AB:C7:C3:38:13:4F:18:47:32:F4:B4:37:BF:6D:C0`.
