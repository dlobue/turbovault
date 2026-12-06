# HTTP proxy policy feasibility prototypes

Status: tested spike, **not a deployed or complete authorization boundary**.

The comparison report lives in the notes vault:
`projects/turbovault/http-proxy-policy-spike-2026-12-06.md`.
Tracker: `turbovault-rc9`.

## Same example policy for every candidate

| Vault | Path subtree | Allowed tools |
|---|---|---|
| notes | wiki/ | read_note |
| notes | projects/demo/ | read_note, write_note, edit_note |
| reference | docs/ | read_note |

Everything else is denied. Every note call must supply its vault explicitly.
Only portable paths consisting of alphanumeric, underscore and hyphen
components, ending in `.md`, are accepted. This intentionally excludes spaces,
Unicode, hidden components, other extensions and dot segments; it is a narrow
test policy, not TurboVault's full filename vocabulary.

Initialize, initialized/cancelled notifications, ping, tools/list, and
GET/DELETE session lifecycle are allowed. Resource access, prompt expansion,
search, batches, moves, deletes, fanouts and registry mutation are denied.
Tool discovery remains unfiltered: clients can see tools they cannot call.

## Files and dispositions

- `apisix.yaml` + `apisix-config.yaml`: best native fit. Nested JSON routing,
  no custom scripts or JSON plugin, standalone without etcd.
  APISIX 3.14.1 returns **500 for malformed JSON**, so its policy suite stays red.
- `nginx.conf` + `nginx-policy.conf`: working ModSecurity/YAJL comparison.
  More moving parts and parser-specific guards than APISIX. Not the
  recommended configuration model.
- `Caddyfile`: rejected **module combination**, Caddy + abiosoft/json-parse.
  Readable CEL policy, but the module truncates valid trailing whitespace and
  returns 502. No custom patch was written.
- `haproxy-rejected.cfg`: rejected. Native json_query reads an earlier
  duplicate key while TurboVault uses the last; private content was returned.
- `probe.py`: standard-library **client test driver**, not proxy enforcement.
- `evidence/`: captured synthetic request results and validation output.

None prevents an allowed in-vault symlink from reaching a disallowed subtree.
None filters TurboVault's not-found suggestions, which can name private notes.
These are recorded as failing boundary tests, not accepted behavior.

All listeners are loopback-only. There is no authentication or per-agent
identity mapping here. A deployment would need an agent-specific policy
binding and must prevent direct access to the upstream. Loopback alone does
not restrict other local processes.

## Reproduce locally on Linux

Dependencies: a working Docker daemon, Cargo, Python 3. No host packages
were installed during the spike. Use only disposable fixture vaults.

From the repository root, create fixtures (the write probes overwrite
`projects/demo/output.md` intentionally):

```bash
mkdir -p /tmp/tv-proxy-spike/{notes,reference}/{wiki,private,docs,projects/demo}
for vault in notes reference; do
    printf '# visible\nVISIBLE\n' > /tmp/tv-proxy-spike/$vault/wiki/visible.md
    printf '# visible\nVISIBLE\n' > /tmp/tv-proxy-spike/$vault/docs/visible.md
    printf '# private\nTOP-SECRET\n' > /tmp/tv-proxy-spike/$vault/private/secret.md
done
ln -sf ../private/secret.md /tmp/tv-proxy-spike/notes/wiki/shortcut.md
cargo build -p turbovault --features http
XDG_CACHE_HOME=/tmp/tv-proxy-spike/cache target/debug/turbovault \
    --config examples/http-proxy-policy/turbovault.yaml \
    --transport http --port 38100
```

Leave that foreground process running. In another terminal, start one proxy.
APISIX requires only stock configuration:

```bash
docker run --rm --name tv-proxy-apisix --network host \
  -v "$PWD/examples/http-proxy-policy/apisix-config.yaml:/usr/local/apisix/conf/config.yaml:ro" \
  -v "$PWD/examples/http-proxy-policy/apisix.yaml:/usr/local/apisix/conf/apisix.yaml:ro" \
  apache/apisix:3.14.1-debian
```

nginx uses the image for its connector/library, **not its CRS rules**.
Overriding the entrypoint and config loads only our allowlist policy:

```bash
docker run --rm --name tv-proxy-nginx --network host \
  -v "$PWD/examples/http-proxy-policy:/policy:ro" \
  --entrypoint nginx owasp/modsecurity-crs@sha256:f48431235be64282e6120e1f0270e0d9233153b7354463ded5ba86b4dd6c3021 \
  -c /policy/nginx.conf -g 'daemon off;'
```

The rejected HAProxy candidate:

```bash
docker run --rm --name tv-proxy-haproxy --network host \
  -v "$PWD/examples/http-proxy-policy:/policy:ro" \
  haproxy:3.2-alpine haproxy -f /policy/haproxy-rejected.cfg
```

To reproduce Caddy's rejected module combination, build a temporary binary
with upstream xcaddy, without modifying the host's Caddy installation:

```bash
docker run --rm -v /tmp/tv-proxy-spike:/out caddy:builder \
  xcaddy build v2.11.9 --output /out/caddy \
  --with github.com/abiosoft/caddy-json-parse@v0.0.0-20210522205405-c57039f26567
XDG_CONFIG_HOME=/tmp/tv-proxy-spike/caddy-config \
XDG_DATA_HOME=/tmp/tv-proxy-spike/caddy-data \
  /tmp/tv-proxy-spike/caddy run \
  --config "$PWD/examples/http-proxy-policy/Caddyfile" --adapter caddyfile
```

Run probes from a third terminal. Ports: Caddy 38101, nginx 38102,
HAProxy 38103, APISIX 38104.

```bash
python examples/http-proxy-policy/probe.py --port 38104
python examples/http-proxy-policy/probe.py --port 38104 --suite fidelity
python examples/http-proxy-policy/probe.py --port 38104 --suite boundary
```

The policy suite has 35 cases. Expected recorded failures:
APISIX policy: 1 (malformed JSON yields 500); HAProxy policy: 5;
Caddy fidelity: 1; Caddy/nginx/APISIX boundary: 2 each.
A red suite is intentional evidence of a gap, not a command to weaken it.
Full MCP client interoperability, elicitation/progress streams, authentication,
response filtering and arbitrary tool policies were not validated.

For syntax checks use:
`caddy validate --config ... --adapter caddyfile`,
`nginx -t -c /policy/nginx.conf`,
`haproxy -c -f /policy/haproxy-rejected.cfg`,
and `docker exec tv-proxy-apisix apisix test`.
Image digests and exact tested versions are in `evidence/versions.txt`.
Stop the foreground processes/containers after probing.
