# fleet-control: ktranslate managed through Grafana Fleet Management

Stopgap control plane for ktranslate. Nothing here modifies ktranslate; the
image runs unchanged and only its config and image tag move.

```
Grafana Pages app ──writes──▶ Fleet pipelines (comment-only River blocks)
                                     │ GetConfig every 30s
                                     ▼
                         ktrans-sidecar (reconciler.py)
                           renders groups/*.env, engine.env
                           runs APPLY / RELOAD / UPGRADE commands
                           reports status as collector attributes
```

| Path | What |
|---|---|
| `sidecar/reconciler.py` | Registers as a Fleet collector, reads `sidecar_state` and `sidecar_engine` blocks, renders KtransToGrafana group files, enforces the image allowlist and maintenance freeze. |
| `sidecar/Dockerfile`, `sidecar/docker-compose.yaml` | Python 3.12 slim plus the Docker CLI. Compose expects `.env.fm` (`FM_TOKEN=...`), `state/`, and `local-secrets/<site>.env` next to it. |
| `pages/` | Grafana Pages source (`src/`, bindings, design). The `@grafana/pages` SDK under `packages/` and `.gcx-page.json` come from `gcx pages drafts create` and are not committed. |

## Pipeline contract

- Site: pipeline `ktrans_site_<id>`, matcher `role="ktrans-sidecar"`, body is
  only a `/* sidecar_state ... */` comment (cidrs, ignores, poll interval,
  discovery threads, traps/syslog/netflow/sflow, `aws_secret_name`,
  `rescan_nonce`, `revision`).
- Engine: `ktrans_engine_default` and `ktrans_engine_canary` (adds
  `upgrade_ring="canary"`), body is a `/* sidecar_engine ... */` comment
  (`ktranslate_image`, `alloy_image`, `maintenance_mode`, `reload_nonce`).
- Credentials never go to Fleet. SNMP communities and v3 secrets stay in
  `local-secrets/<site>.env` on the collector host.

## Status

Control plane is `networko11ydev` (Fleet prod-028, instance 1544961). The
Pages app reads and writes Fleet through the `fleet-api` Infinity datasource
on that stack (default permissions, allowed host prod-028 only). Draft page
`a0628ba4-005f-461d-9ff7-c1b4e86b5117` (unpublished). The draft's project
folder (with `.gcx-page.json` and `packages/`) lives outside git; copy
`src/`, `pages.bindings.json` and `pages.design.json` from here over it, then
`gcx --context networko11ydev pages drafts push --dir <folder>`. If that
folder is lost before the page is published, start a new draft with
`pages drafts create` and overlay the same files.

The reconciler was tested on the personal `marcnetterfield` stack in WSL
Docker (render only, no apply). Colocated k3s apply, listener pipelines
(`local/listeners.json`) and hyphenated site IDs are next.
