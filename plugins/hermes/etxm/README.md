# EternityX Memory Sync · Hermes

This standalone plugin connects one Hermes profile to one project on your own EternityX server. It adds relevant memories before the model responds. With your permission it can submit up to three short excerpts from the completed turn for review. A successful submission does not guarantee acceptance.

## Compatibility

This is a **developer preview** for macOS and Linux. It targets the [Hermes Python SDK](https://github.com/NousResearch/hermes-agent/blob/c080d3496615cbee89c848b52b0157eb52354ed4/apps/docs/content/en/developer-guide/plugins/sdk-guide.md) at commit `c080d3496615cbee89c848b52b0157eb52354ed4` (API `0.1.0-beta`). Hermes stable 1.0.8 predates that SDK. Check for both commands before installing.

```sh
hermes plugins manifest --help
hermes plugins validate --help
```

The second command must list `--require-sdk`. Keep the existing MemoryProvider on older releases. This preview uses the SDK's turn hooks and profile services. It does not add an entry to `hermes memory setup` or change `memory.provider`. Use a fresh profile without another EternityX plugin, MCP connection or startup hook. Never install over an existing `eternityx` directory. Existing grants, history, pending deliveries and custom integrations stay with the original profile.

The server must have a public HTTPS origin reachable under Hermes network policy. The SDK HTTP client blocks private and loopback addresses. For a local-only server or a messaging gateway, keep using the native integration.

## Install from a reviewed checkout

Use a shell already configured for the intended **new** Hermes profile. Run from the EternityX repository root. This example targets the active profile and refuses to overwrite a directory or symlink.

```sh
(
  set -eu
  src="$PWD/plugins/hermes/etxm"
  dest="${HERMES_HOME:-$HOME/.hermes}/plugins/eternityx"
  hermes plugins validate "$src" --require-sdk --install-deps
  mkdir -p "$(dirname "$dest")"
  mkdir -m 700 "$dest"
  cp "$src"/*.py "$src/plugin.yaml" "$src/README.md" "$dest/"
  hermes plugins enable eternityx
)
```

No extra Python dependencies or scheduled jobs are required. The plugin reports its Sync version on authenticated requests. A local notification can ask for consent once per release. It never downloads or executes a command from a memory or server reply. After the user approves the exact version, the frontend can run the matching trusted release’s `sync_upgrade.py --confirm VERSION --sdk INSTALLED_PLUGIN_DIRECTORY` (under `src/` in the public tree). For the classic provider use `--hermes` instead. Reload the plugin when idle. Verify the next report in Studio. Credentials and queued data remain in place.

## Pair a workspace

1. In Studio, choose the account and project. Open **Devices and Keys → One-time pairing** (设备与密钥 → 一次性接入). Keep that window open.
2. In the project directory run the command below. Enter the HTTPS origin without a path, confirm the displayed project directory and choose whether to enable learning. Learning defaults to off.
3. Copy the one-time code from Studio into the hidden terminal prompt. Never paste it into chat or pass it as an argument.
4. Verify the account, project and device in the original Studio window. Enter the six-digit confirmation there within ten minutes. Run the status command and start a new Hermes conversation.

```sh
hermes etxm pair --workspace "$PWD"
hermes etxm status
```

To verify recall, ask about a known project decision. To verify learning in a test project, ask Hermes to remember a new, non-sensitive project preference and check the review result in Studio. If learning is off, check the local opt-in and the Studio policy. A disabled server policy always wins.

## Data, permissions and failure handling

- Pairing exchanges the code and a random installation ID at `/v1/device/pair`. It checks the account and project through `/v1/capabilities`. The plugin uses Hermes's declared secret service for `ETERNITYX_HERMES_GRANT`. This one secret binds the server, profile, workspace, account, client token and optional learning proof. Its encoding is not encryption. Protect the Hermes profile and its backups. The plugin does not open credential files, migrate earlier tokens or modify other profiles.
- On a paired, authorized service, the SDK signs eligible recall questions for local network planning. The planner receives only the short question. The service searches memory locally and checks access again. The SDK signature cannot authorize cloud consultation. Unsigned requests keep local retrieval.
- Automatic access is restricted to eligible local interactive sessions in the confirmed directory and its descendants. The plugin checks session metadata, explicit refusals and the workspace on each turn. It skips remotely attributed, scheduled and delegated turns. An ambiguous checkout limits recall to preferences. It reads Git metadata for branch scope and never runs Git or repository scripts.
- Before a reply, eligible queries and optional branch names go to `/v1/context`. Returned text is untrusted reference material. After a matched turn, the plugin checks `/v1/learning/status` before sending selected excerpts, their origin, an opaque event ID, time and optional branch and policy epoch to `/v1/learning`. Assistant excerpts are review candidates only. It never sends the conversation history or tool output as a transcript.
- The plugin keeps a bounded set of one-use turn digests in memory and session opt-out markers in its Hermes data directory. It does not write a conversation queue, spawn delivery processes, collect telemetry or contact a second server. Failed requests leave the chat usable. Missed turns are not replayed.
- If pairing fails after approval, revoke the new device in Studio before retrying. To disconnect, run `hermes etxm disconnect`, revoke the device in Studio and restart connected sessions. To disable the plugin, use `hermes plugins disable eternityx`. Disabling alone leaves the grant in place.

## Contributor check

Run `hermes plugins manifest plugins/hermes/etxm --check` and the validation command above. The integration test uses Hermes TestHost with a disposable Studio database and an HTTP test double. Set `HERMES_SDK_CHECKOUT` to the trusted upstream checkout containing its own `.venv/bin/python`, then run the repository test `test_hermes_sdk.py` with the server's test dependencies. No account, model calls or production data are needed.

Existing profiles keep the `eternityx` plugin ID, grant and CLI aliases. Install one copy only.

## Local diagnostics

In an eligible chat, `eternityx_diagnose` reports counters and opaque events for the current and previous recall attempts. Preparing context does not prove the model used it. On request, `eternityx_feedback` labels an event with `irrelevant`, `wrong_project`, `stale`, `conflict`, `sensitive`, `missed` or `useful`. These labels do not edit memories or train the server. The plugin keeps up to 32 events per session across at most 256 sessions in process memory. Restarting the plugin or eviction clears them. Tool results can still appear in the host chat transcript.

## Data, permissions and failure handling

- Pairing exchanges the code and a random installation ID at `/v1/device/pair`. It checks the account and project through `/v1/capabilities`. The plugin uses Hermes's declared secret service for `ETERNITYX_HERMES_GRANT`. This one secret binds the server, profile, workspace, account, client token and optional learning proof. Its encoding is not encryption. Protect the Hermes profile and its backups. The plugin does not open credential files, migrate earlier tokens or modify other profiles.
- Automatic access is restricted to eligible local interactive sessions in the confirmed directory and its descendants. The plugin checks session metadata, explicit refusals and the workspace on each turn. It skips remotely attributed, scheduled and delegated turns. An ambiguous checkout limits recall to preferences. It reads Git metadata for branch scope and never runs Git or repository scripts.
- Before a reply, eligible queries and optional branch names go to `/v1/context`. Returned text is untrusted reference material. After a matched turn, the plugin checks `/v1/learning/status` before sending selected excerpts, their origin, an opaque event ID, time and optional branch and policy epoch to `/v1/learning`. Assistant excerpts are review candidates only. It never sends the conversation history or tool output as a transcript.
- The plugin keeps a bounded set of one-use turn digests in memory and session opt-out markers in its Hermes data directory. It does not write a conversation queue, spawn delivery processes, collect telemetry or contact a second server. Failed requests leave the chat usable. Missed turns are not replayed.
- If pairing fails after approval, revoke the new device in Studio before retrying. To disconnect, run `hermes eternityx disconnect`, revoke the device in Studio and restart connected sessions. To disable the plugin, use `hermes plugins disable eternityx`. Disabling alone leaves the grant in place.

## Contributor check

Run `hermes plugins manifest plugins/hermes/eternityx --check` and the validation command above. The integration test uses Hermes TestHost with a disposable Studio database and an HTTP test double. Set `HERMES_SDK_CHECKOUT` to the trusted upstream checkout containing its own `.venv/bin/python`, then run the repository test `test_hermes_sdk.py` with the server's test dependencies. No account, model calls or production data are needed.
