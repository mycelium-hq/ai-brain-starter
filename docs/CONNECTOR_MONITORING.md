# Local export monitoring

The connector-liveness check watches dated files written by local exporters. It
does not measure a source in another app or a hosted runtime. Old files remain
historical records when an exporter is retired or another service takes over.

Configure this in your end-user vault's `Meta/connector-cadence.json` (or the
existing `⚙️ Meta` variant), alongside any `cadence_days` overrides:

```json
{
  "cadence_days": {"slack": 2},
  "connectors": [
    {"source": "slack", "scope": "archived-team", "lifecycle": "retired"},
    {"source": "granola", "scope": "meetings", "owner": "external"}
  ]
}
```

Use the exact source and scope printed by
`python3 scripts/check-connector-liveness.py --porcelain /path/to/vault`.
Source names are lowercase; scope names are case-sensitive. Each entry affects
only that pair. Other scopes of the same source keep their normal checks.

- `lifecycle` is `active` (default) or `retired`. Mark an exporter retired only
  after deciding it should no longer run.
- `owner` is `local` (default) or `external`. Use external only after moving
  responsibility to another service. Check that service's own status separately.
- An omitted entry stays active and local. To resume local monitoring, remove
  the entry or set both properties to their defaults.
- Invalid JSON, unknown entry fields, invalid values, missing source/scope, and
  repeated policies produce a configuration error. The check gives no freshness
  verdict until that error is fixed. A SessionStart hook reports it visibly.

The CLI and SessionStart hook use the same policy. Retired and external streams
do not raise local-import warnings; no external freshness is inferred. The CLI
lists each skipped stream and uses these porcelain verdicts:

| First token | Meaning |
| --- | --- |
| `OK_ALL_FRESH` | All discovered local streams passed the existing cadence check. |
| `OK_LOCAL_FRESH` | The locally monitored streams passed; other streams were skipped. |
| `SKIP_NO_LOCAL_CONNECTORS` | Every discovered stream was retired or external; none was assessed. |
| `SKIP_NO_CONNECTORS` | No local export history was discovered. |
| `CONNECTOR_GAP:…` | An active local stream is overdue; exit status 1. |
| `CONFIG_ERROR:…` | Configuration could not be used; exit status 2. |

`SKIP_CONNECTOR:<source>:<scope>:retired|external` lines explain exclusions.
Successful/skipped runs exit 0, so consumers must read the verdict rather than
treating exit 0 alone as freshness. `/diagnose` labels skipped streams separately.
