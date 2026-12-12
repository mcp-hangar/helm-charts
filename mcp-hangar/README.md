# MCP-Hangar Helm Chart

Helm chart for deploying MCP-Hangar server on Kubernetes.

## Installation

The server refuses to serve HTTP on a non-loopback address unless
authentication is configured, so an install that sets neither `auth` nor
`config.unsafeNoAuth` stays NotReady. Choose one.

Authenticated (the default path):

<!-- ci:documented-install -->
```bash
helm install mcp-hangar oci://ghcr.io/mcp-hangar/charts/mcp-hangar \
  --set auth.enabled=true \
  --set auth.allow_anonymous=false \
  --set auth.api_key.enabled=true
```

The pod is Ready and every API call needs a key. Creating the first key
(`mcp-hangar auth bootstrap-admin`) needs a durable store; see
[Storage](#storage).

A local trial only -- no authentication at all, for a cluster nobody else can reach:

<!-- ci:documented-install -->
```bash
helm install mcp-hangar oci://ghcr.io/mcp-hangar/charts/mcp-hangar \
  --set config.unsafeNoAuth=true
```

## Configuration

See `values.yaml` for all available options.

### Basic Example

<!-- ci:documented-install -->
```bash
helm install mcp-hangar oci://ghcr.io/mcp-hangar/charts/mcp-hangar \
  --set auth.enabled=true \
  --set auth.allow_anonymous=false \
  --set auth.api_key.enabled=true \
  --set resources.requests.memory=512Mi
```

This example used to pass `--set replicaCount=2`. It should not have: until core
2.5.0 a second replica was not a second route to one gateway but a second
gateway, with its own fleet and its own idea of what was registered. The chart
now refuses that combination rather than rendering it -- see below.

### With MCP Servers

```yaml
# values.yaml
auth:
  enabled: true
  allow_anonymous: false
  api_key:
    enabled: true
mcp_servers:
  math:
    mode: remote
    endpoint: http://math.internal:8000/mcp
```

`subprocess`, `docker` and `container` run the server as a child process of one
gateway. They work on a single instance and are refused when
`coordination.enabled` is true, because no peer has an address for a child
process.

```bash
helm install mcp-hangar oci://ghcr.io/mcp-hangar/charts/mcp-hangar -f values.yaml
```

### Storage

One decision, for everything the gateway keeps (core 2.5.0+). Leaving
`persistence.backend` empty keeps the previous per-subsystem behaviour.

```yaml
persistence:
  backend: sqlite
  sqlite:
    persistentVolume:
      enabled: true      # the `data` volume is an emptyDir without this,
      size: 8Gi          # so a pod restart loses the event log and the fleet
```

### Response Truncation

Optional, core 2.12.0+. Renders a `truncation:` block into config.yaml only
when enabled; disabled emits nothing.

```yaml
truncation:
  enabled: true
  cacheDriver: redis                          # or `memory` (per-replica)
  redisUrl: redis://redis.cache.svc:6379/0    # required with `redis`
```

The Redis here is the **continuation cache** — where the gateway parks full
responses so a truncated one can be fetched later — not rate limits and not
sessions. Bring your own (external) Redis: the chart bundles no Redis subchart
and no Sentinel values. `cacheDriver: redis` without a `redisUrl` fails the
render, because the gateway would refuse the config anyway. With more than one
replica, `memory` means a continuation can land on a replica that never cached
it — use `redis`.

### Running More Than One Replica

Requires core 2.5.0+, one PostgreSQL every replica shares, and `remote`-mode
servers. The chart refuses any other combination at render time rather than
letting it install and disagree with itself.

```yaml
replicaCount: 3
image:
  tag: "2.5.0"

persistence:
  backend: postgresql
  postgresql:
    host: postgres.data.svc.cluster.local
    database: mcp_hangar
    user: hangar
    existingSecret: hangar-db     # keeps the password out of the ConfigMap

coordination:
  enabled: true
  leaseTtlSeconds: 15             # keep IDENTICAL on every replica: the tenure
  renewIntervalSeconds: 5         # in force is written by whichever replica
  renewDeadlineSeconds: 10        # holds the lease, from its own value
```

Every replica serves; exactly one holds the management lease and runs
discovery, garbage collection, TTL deregistration and metric snapshots. Check
it pod by pod rather than through the Service -- one should answer
`manages_fleet: true` at `GET /api/system`.

Two costs worth knowing before the rollout: rate limits are counted per
instance (a fleet-wide cap belongs at the ingress), and anything travelling by
the shared log reaches peers within a poll interval rather than immediately.

#### Sticky routing: no longer required, from appVersion 2.7.0

A gateway older than 2.7.0 kept each MCP Streamable HTTP session in **one
replica's memory**, so a request routed to a different pod than the one that ran
`initialize` was answered `Session not found` — most requests, on three replicas
without pinning. The chart pinned the Service for you and told you to pin your
ingress as well.

From 2.7.0 the gateway serves the transport without a session at all
([mcp-hangar#877](https://github.com/mcp-hangar/mcp-hangar/issues/877)). Every
replica can answer every request, a rolling restart costs a client nothing, and
`service.sessionAffinity` therefore defaults to `None`. A `ClientIP` pin is now
only a cost: it keys on the source address as the Service sees it, so behind a
proxy that does not preserve the client address it lands everything on one pod.

**Set `service.sessionAffinity: ClientIP` if you pin `image.tag` to a gateway
older than 2.7.0**, and pin your ingress too — Service affinity is kube-proxy
behaviour and does nothing for a controller that routes straight to pod
endpoints. For ingress-nginx that is

```yaml
nginx.ingress.kubernetes.io/upstream-hash-by: "$remote_addr"
```

— the hash rather than the usual cookie affinity, because an MCP client is not a
browser and will not carry the cookie back. Neither hop's pin survives a rolling
restart, which is why the gateway stopped needing them rather than the chart
getting better at arranging them.

The chart cannot read a version out of a tag, so `NOTES.txt` asks at install time
when `replicaCount > 1` and `image.tag` is set.

One thing clients can notice on 2.7.0: `DELETE /mcp` answers `405`, because there
is no session to terminate.

Whatever host you serve must also be in `config.trustedHosts`, or the gateway
answers `400 Invalid host header` from a pod that is Ready.

Full recipe: [Running more than one replica](https://mcp-hangar.io/docs/cookbook/25-multiple-replicas).

### Behind a gateway with its own access policy

When Hangar is the backend of a gateway that enforces its own access policy,
such as the `XBackend` of a kube-agentic-networking `Gateway`, a pod that calls
Hangar's Service directly skips that policy. The default NetworkPolicy admits
the whole release namespace. Narrow it to the gateway's pods:

```yaml
config:
  trustedHosts:
    - agents-gw.example.internal:10001   # the gateway forwards its own address as Host
networkPolicy:
  allowMonitoring: false                 # that rule would open /mcp to the monitoring namespace
  gatewayOnly:
    enabled: true
    podSelector:
      gateway.networking.k8s.io/gateway-name: agents-gw
    namespace: agent-gateway             # empty: the release namespace
```

The chart's `helm test` pod is admitted as well. Approvers that call the REST
API directly go in `networkPolicy.additionalIngress`. The render fails with an
empty `podSelector`, with `allowMonitoring` on, or without trusted hosts. Pods
are matched by label, so the policy is only as strong as control over who can
create pods with those labels in that namespace; Hangar still authenticates
every caller.

Full recipe: [Hangar as the XBackend behind kube-agentic-networking](https://mcp-hangar.io/docs/cookbook/26-kube-agentic-networking-xbackend).

### Graceful Shutdown

A rollout stops each pod with a `preStop` sleep first, so the pod leaves the
Service endpoints before it stops accepting requests. Then SIGTERM, after which
core waits for the requests already in flight. The kubelet kills the pod
`terminationGracePeriodSeconds` after the sleep started.

To bound that wait, set it once. The chart renders it into core's
`http.graceful_shutdown_timeout_s` (core 2.21.0+) and sizes the grace period
to hold it:

```yaml
shutdown:
  gracefulTimeoutSeconds: 90      # renders terminationGracePeriodSeconds: 105
  preStopSleepSeconds: 5          # the default
```

The grace period is `preStopSleepSeconds + gracefulTimeoutSeconds + 10`,
unless you set `shutdown.terminationGracePeriodSeconds` yourself. The render
fails when the grace period in force is not longer than
`preStopSleepSeconds + gracefulTimeoutSeconds`, because a shorter one kills
the pod while core is still waiting. That includes Kubernetes' default of 30
when the chart renders none.

Leave `gracefulTimeoutSeconds` unset to keep core waiting without a bound.
The chart then renders no grace period, so Kubernetes' default of 30 stays in
force, and the 5 second sleep comes out of it.

### The Front Door

`tool_access.mode: front_door` projects a flat per-tenant tool list, instead of
the `hangar_*` meta-API a client otherwise has to drive itself. It is the
topology most installs want, and until now there was no value for it: you
installed the chart, edited the rendered ConfigMap, and lost the edit on the
next `helm upgrade` (#216).

```yaml
image:
  tag: "2.37.0"                  # tool_projection.flat needs 2.37.0 or newer

toolAccess:
  mode: front_door
  # /health/ready answers 503 until this replica has projected these, so the
  # Service never sends traffic to a replica that would answer with a short
  # tool list. Every id must be a server or group in mcp_servers below.
  requiredCatalogue:
    servers: [payments, search-pool]
    retryForSeconds: 600

execution:
  maxConcurrency: 64
  defaultMcpServerConcurrency: 8
  # All three keys on every entry: core refuses a partial budget.
  tenantLimits:
    acme:
      maxConcurrency: 8
      rps: 5
      burst: 10

configReload:
  enabled: true
  intervalSeconds: 30

mcp_servers:
  # From core 2.37.0 every server and group on a front door chooses the tools
  # it projects under their own names; one that does not choose refuses to
  # start. There is no `flat: all`; `flat: []` projects none.
  payments:
    mode: remote
    endpoint: http://payments.internal:8000/mcp
    tool_projection:
      flat: [charge, refund]
  search-pool:
    mode: group
    tool_projection:
      flat: [search]
    members:
      - id: search-a
        mode: remote
        endpoint: http://search-a.internal:8000/mcp
```

```console
$ helm install hangar mcp-hangar/mcp-hangar -f front-door.yaml
$ kubectl get configmap hangar-mcp-hangar -o jsonpath='{.data.config\.yaml}' | head -6
tool_access:
  mode: front_door
  required_catalogue:
    servers:
      - "payments"
```

A reload cannot change `toolAccess.mode` -- core refuses a file that would --
so a topology change is a rollout, not a `configReload`.

**What the render refuses,** rather than letting the pod find out: a mode that
is not `egress` or `front_door`; a `requiredCatalogue` naming an id that this
release's `mcp_servers` does not build; a tenant budget missing one of its
three keys; on core 2.37.0 or newer, a front-door server or group with no
`tool_projection.flat`; `tool_projection.flat` on an egress gateway; and any of
these keys on an `image.tag` older than the core that reads it.

### Servers the operator registers

Core refuses a remote MCP server registered over its REST API when the endpoint
resolves to a private address, unless that address is inside
`ssrf.trusted_networks` (core 2.27.0+). The Kubernetes operator registers every
container-mode server at its pod IP, so a cluster running the operator puts its
pod CIDR here:

```yaml
ssrf:
  trustedNetworks:
    - 10.244.0.0/16   # kind's default pod CIDR; use your cluster's
```

```console
$ kubectl get configmap hangar-mcp-hangar -o jsonpath='{.data.config\.yaml}' | grep -A2 '^ssrf'
ssrf:
  trusted_networks:
    - "10.244.0.0/16"
```

The list is empty by default, which trusts no private network: the chart cannot
know the pod CIDR. Without it every container server the operator registers is
refused as untrusted. The trust is not scoped to the operator: every caller
allowed to register a server may then point it at any address in these
networks.

Each entry is a network in CIDR form, or a single address. The render fails on
an invalid IPv4 entry, on a `/0`, and on any entry with an `image.tag` older
than 2.27.0; IPv6 entries are checked for shape only. Core refuses the rest at
boot, naming the entry: a malformed IPv6 network, host bits set, or an overlap
with loopback, link-local or the cloud metadata endpoint.

### Settings the chart does not template

`extraConfig` is merged into `config.yaml` as written:

```yaml
extraConfig:
  headers:
    param_validation:
      required: true
```

It is deliberately a narrow hatch. It carries **no validation and no version
guard**: a typo here is an `unknown_config_key` at boot -- or a refusal to
start under `HANGAR_CONFIG_STRICT` -- rather than a failed render, and a key
too new for your `image.tag` is ignored silently.

Writing a section the chart does template (`auth`, `config_reload`,
`coordination`, `execution`, `http`, `logging`, `mcp_servers`, `persistence`,
`ssrf`, `tool_access`, `truncation`) fails the render and names the value to use
instead, so one setting never has two spellings with a precedence rule to
remember.

### Monitoring

`serviceMonitor.enabled` ships a ServiceMonitor; `prometheusRule.enabled` ships
the maintained alert rules. The rules match a fixed `job="mcp-hangar"`, so the
ServiceMonitor sets `jobLabel: mcp-hangar.io/job` and the Service carries that
label with the literal value `mcp-hangar`.

That value is deliberately not configurable. The alert file is inserted
verbatim (`.Files.Get` renders no template directives), so a `job` that varied
with the release name — as it did before — left every install not named
`mcp-hangar` with alerts that matched nothing and never fired.

**Upgrading:** if your release is *not* named `mcp-hangar`, the `job` label on
these series changes from `<release>-mcp-hangar` to `mcp-hangar`. Dashboards,
recording rules and silences that select on the old value need updating; series
history under the old label is unaffected but stops receiving samples. Two
releases in one namespace now share this `job`, and are told apart by
`instance`, `namespace` and `pod` as before.

## Values

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| replicaCount | int | `1` | Number of replicas |
| image.repository | string | `ghcr.io/mcp-hangar/mcp-hangar` | Image repository |
| image.tag | string | `""` | Image tag (defaults to appVersion) |
| service.type | string | `ClusterIP` | Service type |
| service.port | int | `8080` | Service port |
| service.sessionAffinity | string | `None` | Round-robin. From appVersion 2.7.0 the gateway keeps no MCP session, so replicas are interchangeable. Set `ClientIP` only if `image.tag` names a gateway older than 2.7.0 |
| service.sessionAffinityConfig.clientIP.timeoutSeconds | int | `10800` | How long the pin survives idle time. Rendered only when `sessionAffinity` is `ClientIP` — Kubernetes rejects it otherwise |
| config.logLevel | string | `INFO` | Log level |
| config.trustedHosts | list | `[]` | Host headers the gateway answers, rendered as `MCP_TRUSTED_HOSTS`. Empty keeps core's **development** default, which answers `400 Invalid host header` through a Service or Ingress |
| config.jsonLogs | bool | `true` | Enable JSON logging |
| mcp_servers | object | `{}` | MCP server configurations |
| persistence.backend | string | `""` | `sqlite`, `postgresql`, or empty for the pre-2.5.0 per-subsystem behaviour |
| persistence.sqlite.persistentVolume.enabled | bool | `false` | Back the `data` volume with a PVC instead of an emptyDir |
| persistence.postgresql.host | string | `""` | Required when the backend is `postgresql` |
| persistence.postgresql.existingSecret | string | `""` | Secret holding the password; keeps it out of the ConfigMap |
| coordination.enabled | bool | `false` | Declares these replicas are one gateway. Required for more than one replica |
| coordination.leaseTtlSeconds | int | `15` | Management tenure. Keep identical across replicas |
| shutdown.gracefulTimeoutSeconds | int | `null` | Seconds core waits for in-flight requests after SIGTERM, rendered as `http.graceful_shutdown_timeout_s` (core 2.21.0+). Unset waits without a bound |
| shutdown.preStopSleepSeconds | int | `5` | Seconds the `preStop` hook sleeps before SIGTERM, while the pod leaves the Service endpoints. `0` renders no hook |
| shutdown.terminationGracePeriodSeconds | int | `null` | The pod's grace period. Unset: `preStopSleepSeconds + gracefulTimeoutSeconds + 10` when a bound is set, Kubernetes' default of 30 when not. The render fails unless it is longer than `preStopSleepSeconds + gracefulTimeoutSeconds` |
| config.unsafeNoAuth | bool | `false` | Allow binding HTTP on non-loopback without auth (demo/insecure only) |
| auth | object | `{}` | Auth configuration rendered into config.yaml `auth:` section |
| toolAccess.mode | string | `null` | `egress` or `front_door`, rendered as `tool_access.mode`. Unset keeps core's default (`egress`). An unrecognised value fails the render |
| toolAccess.requiredCatalogue.servers | list | `[]` | Server or group ids a replica must have projected before `/health/ready` answers 200 (core 2.21.0+). Every id must be built by `mcp_servers`, or the render fails |
| toolAccess.requiredCatalogue.retryForSeconds | int | `null` | Seconds readiness keeps waiting for that list before going back to the ordinary rule |
| execution.maxConcurrency | int | `null` | Concurrent calls allowed to the gateway overall |
| execution.defaultMcpServerConcurrency | int | `null` | Concurrent calls allowed to one MCP server |
| execution.tenantLimits | object | `{}` | Per-tenant budgets (core 2.21.0+). Each entry needs `maxConcurrency`, `rps` and `burst`; the render fails on a partial one |
| configReload.enabled | bool | `null` | Whether a change to `config.yaml` reloads. A reload may not change `toolAccess.mode` |
| configReload.intervalSeconds | int | `null` | How often the file is checked |
| configReload.useWatchdog | bool | `null` | Watch the file instead of polling it |
| ssrf.trustedNetworks | list | `[]` | Private networks a server registered over the REST API may resolve into, rendered as `ssrf.trusted_networks` (core 2.27.0+). Set the pod CIDR when the operator registers container servers. Empty renders nothing; an invalid IPv4 entry or a `/0` fails the render, IPv6 is shape-checked only |
| extraConfig | object | `{}` | Merged into `config.yaml` verbatim, for sections the chart does not template. No validation and no version guard; writing a templated section fails the render |
| truncation.enabled | bool | `false` | Render a `truncation:` block into config.yaml (core 2.12.0+). Off emits nothing |
| truncation.cacheDriver | string | `memory` | Continuation cache backend: `memory` (per-replica) or `redis` |
| truncation.redisUrl | string | `""` | External Redis URL for the continuation cache. Required when cacheDriver is `redis` — the render fails without it |
| networkPolicy.gatewayOnly.enabled | bool | `false` | Admit only a gateway's pods (and the chart's helm test pod) to the service port, instead of the whole release namespace. For Hangar as the backend of a gateway with its own access policy. The render fails with an empty `podSelector`, with `allowMonitoring` on, or with no trusted hosts |
| networkPolicy.gatewayOnly.podSelector | object | `{}` | Labels of the gateway's pods, e.g. `gateway.networking.k8s.io/gateway-name: <name>` for kube-agentic-networking |
| networkPolicy.gatewayOnly.namespace | string | `""` | Namespace of the gateway's pods. Empty: the release namespace |
| serviceMonitor.enabled | bool | `false` | Enable Prometheus ServiceMonitor |

## Helm versions

Helm 3 and Helm 4 are both supported and CI-tested (install, `helm test`,
upgrade, rollback under each major, plus the helm3-install → helm4-upgrade
cross path). A Helm 4 fresh install uses server-side apply; a release created
by Helm 3 keeps client-side apply across Helm 4 upgrades until you opt in
with `helm upgrade --server-side=true`. Note `helm3 test --logs` exits
non-zero on a *passing* test of this chart — Helm 3 deletes the
`hook-succeeded` test pod before fetching its logs (Helm 4 prints them
first); run `helm test` without `--logs` under Helm 3. Details and the
pinned versions: the repo [README](../README.md#helm-versions).

## License

MIT
