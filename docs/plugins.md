# Declare an HTTP connector

A connector is an external application, such as a chat bot, that calls infonium on behalf of a reader. Ship a public `plugin.json` so an operator can see the client ID, name and scopes before registering it. [Registration, reader authorisation and HTTP requests](connectors.md)

## Example manifest

```json
{
  "protocol_version": 1,
  "kind": "connector",
  "id": "example-connector",
  "name": "Example reader",
  "version": "1.0.0",
  "client_id": "example-reader",
  "scopes": ["items:submit", "items:read", "digests:write"]
}
```

| Field | Meaning |
| --- | --- |
| `protocol_version` | The manifest format, currently the integer `1`. |
| `kind` | The extension type, `connector`. |
| `id` | Stable ID for the public package. |
| `name` | Display name for the operator to register and show to readers, up to 120 characters. |
| `version` | The package release as three dot-separated numbers. |
| `client_id` | The ID the operator registers and the connector uses to request authorisation. |
| `scopes` | One or more distinct permissions the connector may request. |

IDs contain up to 64 lower-case ASCII letters, digits, dots, hyphens or underscores and begin with a letter or digit. The manifest contains public metadata only. Keep the client secret, device code and reader tokens in private storage.

A connector can ask for a subset of its declared permissions for a particular operation. The example bot asks for `items:submit` to submit a link and `items:read` to poll its progress. It requests `digests:write` when the reader chooses to generate a digest. The operator controls which scopes the instance allows, and the reader approves each grant. [Example connector](../examples/plugins/connector)

## Check the manifest

```sh
uv run infonium plugin check examples/plugins/connector
uv run infonium plugin check examples/plugins/connector/plugin.json
```

Give the path to a package directory containing `plugin.json`, or the path to the manifest itself. The command reads a UTF-8 JSON file up to 64 KiB, validates its format and prints the package ID. It runs offline, opens no library and executes no plugin code. Success exits with status 0. Invalid input exits with status 1 and a diagnostic on standard error.

Editors and other tools can consume the [v1 manifest JSON Schema](../protocol/plugins/v1/manifest.json). The [HTTP API schema](../protocol/openapi.json) describes the pairing, token and item exchanges. Maintainers regenerate both with `make protocol` and check for drift with `make check`.
