# Connecting a chat bot

A connector runs on the bot developer's server. It exchanges a short pairing code for a reader's permission to submit links. The bot can send the returned reading address straight back to the same chat. Opening the address in the chat browser or an external browser uses the reader's infonium account.

## Register on an instance

1. Publish a connector manifest and check it with `uv run infonium plugin check examples/plugins/connector`. The manifest identifies the client and its available permissions. [Manifest format and example](plugins.md)
2. The bot operator generates a random client secret once, for example with `python -c 'import secrets; print(secrets.token_urlsafe(32))'`. Keep it in the bot's secret store as `BOT_CLIENT_SECRET`. Give the infonium operator its SHA-256 hex digest, the client ID, display name and requested permissions. To print just the digest of the environment variable, run `python -c 'import hashlib, os; print(hashlib.sha256(os.environ["BOT_CLIENT_SECRET"].encode()).hexdigest())'`.
3. The infonium operator enables accounts and sets the following environment variables before starting the service. Replace the placeholder with the 64-character lowercase hex digest. The registered name is shown when a reader reviews a connection.

```dotenv
INFONIUM_ACCOUNTS=true
INFONIUM_PLUGIN_CLIENTS='{"example-reader":{"name":"Example reader","scopes":["items:submit","items:read","digests:write"],"secret_sha256":"<sha256-hex>"}}'
```

With `BOT_CLIENT_SECRET` set, the following example pairs a console session, submits a link and prints its reading address. Add `--digest` to also request an overview. The bot must reach the public origin serving both the reader and `/api`. In local development the Vite origin proxies the API.

```sh
export INFONIUM_ORIGIN=https://reader.example.org
export BOT_CLIENT_ID=example-reader
uv run python examples/plugins/connector/link_bot.py https://example.org/article
```

## Pair a reader

Use HTTPS for deployments. Send and receive JSON. Resolve the relative verification and reading addresses against the configured infonium origin.

1. The bot calls `POST /api/plugins/v1/pairings` with `client_id`, `client_secret` and a nonempty array of `scopes`. Ask for the subset needed by this reader. The response contains `user_code`, `verification_uri`, `device_code`, `expires_in` and `interval`, with times in seconds.
2. Send the verification address and the short **user_code** to the user in their private chat. Bind the device code to that chat on the bot server. The reader signs in on infonium, enters the short code, reviews the registered name and permissions and approves or declines.
3. Poll `POST /api/plugins/v1/token` with `{"device_code":"…"}`, respecting `interval` (5 seconds) and the 10-minute pairing lifetime. A 400 with `detail: authorization_pending` means to wait. A 429 carries `Retry-After` in seconds. On `access_denied` or `invalid_grant`, stop. Approval allows one exchange for `access_token`, `token_type`, `scopes`, `expires_in` and `grant_id`. Send the non-secret connection ID (`grant_id`) to the reader as a receipt. It matches the connection ID shown in Settings when the same reader connects more than one bot session.
4. Keep the bearer token in private server-side storage indexed by the infonium instance, bot client and authenticated chat user. Send it in `Authorization: Bearer <token>` to the API on that instance. Tokens last up to 30 days. A reader can revoke one in **Settings → Plugin connections**. Revocation blocks subsequent requests. An earlier request can still finish and return its result. On an invalid token, start a new pairing. The chat need only display the reading link and whatever result the user requested.

## Serve several readers with one bot

Register the bot once on each infonium instance. Each reader pairs separately in a private chat and signs in only on infonium. Never ask for a password in the chat. Use the sender ID verified by the chat service, together with the instance and the bot account, to find the reader's grant. A display name or an account name typed into the conversation cannot identify the sender.

Keep the connection ID with each queued job. Before sending the result to the original private chat, check that the same connection is still bound to the sender. Discard late results after the sender disconnects or pairs again. On a 401, clear only the affected grant. A reader can also revoke it directly in Settings.

The console example pairs on each run. A persistent bot can reuse a token until it expires or is revoked. Version 1 supports links submitted through the connection and their overviews. It gives no permission to list, search or ask questions about the rest of a library.

## Submit, read and interpret

| Method and path | Permission | Result |
| --- | --- | --- |
| `POST /api/plugins/v1/items` with `{"url":"https://example.org/article"}` | `items:submit` | Submit a link and get its item ID, status, nullable title and relative `reader_url`. |
| `GET /api/plugins/v1/items/{id}` | `items:read` | Check whether the item is `pending`, `ready` or `failed`. |
| `GET /api/plugins/v1/items/{id}/digest` | `items:read` | Read the saved overview for the current document. A missing overview returns 404. |
| `POST /api/plugins/v1/items/{id}/digest` without a body | `digests:write` | Return the existing overview or generate it using the reader's preferences. |

Return the reading URL as soon as submission succeeds. It stays private to that infonium account. A chat browser with a fresh session prompts the reader to sign in. Treat each reader URL as belonging to the person who sent the source. For additional calls use the API paths above. An overview's `sections[].statements[]` contains text, source anchors and a count of citations that could not be located. The full types are in the [connector OpenAPI schema](../protocol/plugins/v1/openapi.json).

The `digests:write` permission allows the POST operation to return an existing overview even when the connection lacks `items:read`. The GET operation always requires `items:read`.

Each connection can access only the items it has submitted. Submitting the same link reuses the item. A submission can be read again by the connector after a new pairing by resubmitting its URL. A request for an inaccessible or trashed item returns 404. A digest request before a readable revision exists, or when the revision changes during generation, returns 409. A 401 means the bearer is absent or invalid, and 403 means a required permission is missing or account mode is unavailable.

Each account can have eight new connector imports pending. Connector overview generation admits one new request at a time per account, up to two per service process. The daily allowance defaults to 24 new attempts per account and resets at midnight UTC. Model failures count. Set `INFONIUM_PLUGIN_DIGESTS_PER_DAY=0` to serve saved overviews only. A 429 supplies a retry delay in seconds. Existing items and saved overviews can still be returned when the relevant limit has been reached.
