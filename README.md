# oci-load-balancer-backend-sets

Audits an OCI load balancer's backend sets and listeners, and names what fails under load rather than under a health check.

A backend set can be green in the console and still be one failure away from an outage: a single usable backend, a health check that times out as often as it runs, a TCP check on an HTTPS backend, a listener in the clear. This tool reads an inventory of the load balancer and reports those, worst first. It does not call the OCI APIs; the inventory is a JSON file.

## What it reports

```
$ python -m lbset.cli samples/inventory.json --policy samples/policy.json --fail-on high
edge-lb: 3 backend set(s), 3 listener(s)

SUBJECT          SEVERITY CODE   MESSAGE
----------------------------------------
internal-api     high     LB001  the set has no backends at all
internal-api     high     LB008  listener internal on port 9000 is plain HTTP
web-primary      high     LB008  listener http-redirect on port 80 is plain HTTP
web-standby      high     LB001  every backend is a backup or drained, so no traffic lands
web-standby      high     LB005  the health check timeout of 30000 ms is not shorter than its 30000 ms interval, so checks overlap
web-standby      high     LB009  every backend is marked backup
web-standby      medium   LB004  the health check runs every 30000 ms, slower than the 10000 ms the policy allows
web-standby      medium   LB007  a TCP health check cannot see an HTTPS backend that answers TCP and fails the request
web-primary      low      LB003  10.0.10.13:8080 has weight zero, which drains it
web-standby      low      LB006  a failing backend is retried 4 times before it is taken out

10 finding(s): 6 high, 2 medium, 2 low
```

Exit codes: `0` nothing at or above `--fail-on`, `2` something is, `1` the inventory could not be read.

## Rules

| Code | Severity | What it catches |
| --- | --- | --- |
| LB001 | high | A backend set with no backends, or only backups and drained backends |
| LB002 | medium | One usable backend, so one failure is an outage |
| LB003 | low | A backend at weight zero, which quietly drains it |
| LB004 | medium | A health check slower than the policy allows |
| LB005 | high | A timeout that is not shorter than the interval, so checks overlap |
| LB006 | low | More retries than the policy allows, so a dead backend stays in rotation |
| LB007 | medium | A TCP health check on a backend port in the HTTPS list |
| LB008 | high | A listener with no TLS |
| LB009 | high | Every backend marked backup |
| LB010 | low | The same address in two backend sets |

The thresholds live in `--policy` (`max_health_interval_ms`, `min_retries`, `require_tls_on_listeners`, `https_ports`), so a team that terminates TLS elsewhere can say so instead of ignoring the finding.

## The inventory

```json
{
  "name": "edge-lb",
  "shape": "flexible",
  "backend_sets": [
    {"name": "web-primary", "policy": "WEIGHTED_ROUND_ROBIN",
     "health_checker": {"protocol": "HTTP", "port": 8080, "interval_ms": 10000, "timeout_ms": 3000, "retries": 2, "url_path": "/healthz"},
     "backends": [{"ip": "10.0.10.11", "port": 8080, "weight": 50}]}
  ],
  "listeners": [{"name": "https-public", "port": 443, "protocol": "HTTPS", "backend_set": "web-primary", "ssl": true}]
}
```

The reader is strict on purpose: an unknown policy, a port outside 1 to 65535, a weight outside 0 to 100, a health check with no retries, a listener pointing at a backend set that does not exist, or a duplicate set name stops the run with the reason. A quiet report on an inventory nobody validated would be worse than no report.

## Run it

```
python -m lbset.cli samples/inventory.json --policy samples/policy.json
python -m lbset.cli samples/inventory.json --json
make check
```

## Terraform

`terraform/` builds the shape the audit expects: a load balancer, a weighted primary backend set with a cookie session and a fast HTTP health check, its backends, and a standby set whose backends are marked backup so they only take traffic when primary is out.

```
cd terraform
terraform init -backend=false
terraform validate
terraform test
```

`terraform test` runs ten cases against a mocked provider: the two-set plan, a standby backend marked backup, and eight refusals (a single primary backend, a backend port of zero, an unknown shape, bandwidth below the floor, a health interval over the ceiling, a bad listener port, a subnet that is not an OCID, four subnets).

## Deployment status

**Not deployed.** No load balancer, backend set or backend in `terraform/` has been applied to a tenancy. CI plans against a mocked provider only, so there are no credentials and no OCI account involved. The inventory in `samples/` describes a fictional load balancer.

## Limits

- The audit reads a file. It does not query the load balancer, so it cannot see runtime health, connection counts or certificate expiry, and the inventory has to be kept current by whoever exports it.
- LB007 is a heuristic: a TCP check on an HTTPS port is usually wrong, but not always, and the policy's `https_ports` list is what decides.
- Nothing here measures capacity. A set with two backends that are both saturated still passes.
- Rules score what is visible in the inventory. A backup-only standby set is reported even when that is exactly the intent, which is why the policy can switch the TLS rule off but the backend rules stay on.
