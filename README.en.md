<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/eternityx-dark.svg">
  <img src="docs/eternityx.svg" alt="EternityX" width="100%">
</picture>

<p align="center"><a href="https://eternitytx.github.io/EternityX/"><img src="docs/install-codex.svg" width="208" alt="Install in Codex"></a></p>

<p align="center"><strong>EternityX Memory · 1.0 Beta</strong></p>

**EternityX Memory** is a self-hosted long-term memory system. **EternityX Memory Sync** connects Codex and Hermes. The repository and installation directory remain `EternityX`. Run `./bin/etxm --help` for CLI commands. New MCP connections use `etxm` and tools such as `etxm_search`. [Existing installations and compatibility](docs/connectors.md#etxm).

<p align="center"><strong>Shared long-term memory for Codex, Hermes and your own AI tools.</strong></p>
<p align="center">
  <a href="README.md">简体中文</a> ·
  <a href="docs/quickstart.md">Quick start</a> ·
  <a href="docs/connectors.md">Connectors</a> ·
  <a href="docs/architecture.md">Architecture</a> ·
  <a href="LICENSE">Apache 2.0</a>
</p>

You scheduled a review for Thursday in Codex, then moved it to Friday. Open a new chat in Hermes and pick up where you left off.

> **You**　When is the Pine Forest project review this week?
>
> **Hermes**　Friday at 10 am. Thursday is for field tests. On Friday we'll check the offline maps and off-route alerts.

**EternityX Memory** is a self-hosted memory service. Give each client its own credential for the same identity and project. Both can retrieve the current decision. Open the version history in EternityX Memory to see the original Thursday schedule.

![EternityX Memory showing the revised Friday review, its source and visibility.](docs/eternityx-studio.png)

*The conversation is illustrative. The screenshot shows EternityX Memory with fictional project data. The interface and detailed guides are primarily in Chinese.*

## Run locally

Upgrading from 0.99? Back up the old profile and convert a separate copy before connecting your clients. See [upgrade notes](docs/operations.md#upgrade).

[Download the source](https://github.com/eternitytx/EternityX/archive/refs/heads/main.zip), unzip it and choose one option. The first run downloads dependencies and a Chinese embedding model of about 48 MB. **Saving, searching and viewing earlier versions work without a cloud API key.**

**macOS** — Install the Apple Command Line Tools and double-click [Start EternityX.command](Start%20EternityX.command). A cold install can take more than 20 minutes. EternityX Memory opens automatically. Leave the terminal open and press `Control-C` to stop.

**Docker Compose** — Run the following command and open the single-use sign-in link printed in the terminal within two minutes.

```sh
sh scripts/docker.sh
```

Both launchers default to loopback at `127.0.0.1:19745` and use separate storage. [Change the port, prepare the model offline or stop the container](docs/quickstart.md).

### First run

The first owner of a new workspace can check their identity, preview appearance, configure AI models and memory permissions, pair an agent, and try saving and searching a private note. Existing users can open the guide under **Settings → Account & appearance**. Reloading resumes the saved step. Choose **Later** to continue from Settings or **Skip guide** to finish without changing existing permissions. The checkpoint stores no form contents.

With the macOS server running, use `./bin/etxm setup` to resume or `./bin/etxm setup --step models` for model setup. Docker users can use EternityX Memory. Run `./bin/etxm setup --json` for static agent instructions without account data. With the corresponding plugin installed, run `etxm setup --agent codex` or `etxm setup --agent hermes` from the target project. Use the absolute path to `bin/etxm` if needed. Keep existing connections. Enter secrets only in EternityX Memory or the pairing UI, never in chat or command arguments.

To try it, save a private note in EternityX Memory with the review scheduled for Thursday. Edit it to Friday, search for the review and compare the result with the previous revision.

## Connect your tools

[Install the Codex plugin](https://eternitytx.github.io/EternityX/) on macOS or Linux with Python 3.9+. Add the GitHub marketplace `eternitytx/EternityX` once, then select EternityX. The plugin bundles MCP and hooks. No pip packages or server checkout are needed.

In a new project chat, ask Codex to connect EternityX. In EternityX Memory, open Devices and Keys and choose Pair Agent (配对 Agent). Enter the server address and one-time code on the local pairing page only. Review the directory and opt into learning if desired. Within 10 minutes, return to the same EternityX Memory window, verify the account, space and device, and enter the six-digit code shown on the new device. Review and trust the hooks in `/hooks` and start a new chat. For the stable Hermes integration, use a separate EternityX Memory prompt. Keep pairing codes and keys out of chat. For manual setup, follow `/connect.md` on your EternityX server and enter the device key in a local terminal. The manual installer requires Python 3.11 or later.

**[Hermes Python SDK preview](plugins/hermes/etxm/README.md)** · Pair from the terminal with your server address and a single-use EternityX Memory code. Hermes manages the grant. Local interactive chats can recall project context and optionally submit short excerpts for review. Use a fresh profile with an SDK-enabled development build and a public HTTPS origin. On Hermes 1.0.8 and earlier, keep the native integration below.

Codex uses Streamable HTTP at `/mcp` alongside locally reviewed hooks. A new Hermes profile keeps its native memory provider and adds MCP for capability checks and draft proposals. Check existing connections before installing to avoid duplicate profiles.

Issue a separate credential for each client in EternityX Memory. Use the same identity and project across devices when you want continuity. Choose read-only access for clients that only need to look things up.

| Client | Integration |
| --- | --- |
| [Codex](docs/connectors.md#codex) | Install and trust the hooks to retrieve relevant memories when you send a prompt. Opt in to learning at the end of a turn. |
| [Hermes](docs/connectors.md#hermes) | The native MemoryProvider retrieves relevant context before a reply and can sync selected information after a turn. |
| [Other MCP clients](docs/connectors.md#mcp) | Search, read sources and propose private drafts. Automatic invocation depends on the host. |
| [Your application](docs/http.md) | Use the HTTP API. Configure [HTTPS](docs/https.md) before connecting across devices. |

The [Codex plugin](docs/codex-plugin.md) supports a paired profile or a companion install alongside existing MCP and hooks. Hermes keeps its own configuration. EternityX Memory prepares graph snapshots in the background and reuses unaffected project and branch relationships. A ready snapshot travels with the initial workspace response.

EternityX Memory Ask supports [optional LAN inference](docs/ask-routes.md#studio-单次语义核对). Confirm each request to let a local model rank authorized records and distinguish outstanding work from completed tasks. Local-only searches stay on the server. A failed LAN request never switches to a cloud provider.

## What does EternityX remember?

**When you ask**, keyword and vector search run locally first. Automatic retrieval supplies up to four relevant memories and skips recognized conflicts. To opt out for a turn, say “Do not save or retrieve memories this turn.”

**In EternityX Memory**, [a model on your local network](docs/ask-routes.md#studio-单次语义核对) can plan a search, inspect passages from long memories and follow up on missing evidence. EternityX Memory confirms each request. Codex and Hermes recall and routine review have separate, device-bound permissions. Recall sends only the approved short question to the planner. Complex reviews wait for valid Astra authorization.

**After a turn**, [optional learning](docs/automatic-learning.md) selects durable preferences, corrections and project decisions. Your policy determines what becomes active and what stays in draft. Automatic retrieval skips drafts. Inspect the evidence and undo writes in EternityX Memory.

**As projects grow**, you can [configure and authorize models](docs/agent-config.md) for background work. Astra leads project discovery. Flash assists with classification and retrieval. A separate [daily optimization](docs/retrieval-optimization.md) option can validate and apply changes to local ranking and Flash follow-up searches. You can roll changes back.

With project discovery, daily full access and delegated Astra review enabled, Astra reads every authorized private memory in batches. It then compares sources across batches, names projects and updates their timelines, including work without local matches. Astra also groups related deliverables under a parent project. Open Projects to see the evidence for each grouping and each child’s timeline. The dashboard counts top-level projects. Individual records and formal milestones remain separate.

<details>
<summary>Verify clients and backups · Integration APIs</summary>

The [MCP walkthrough](docs/r10-b-harness.md) uses a disposable local fixture to check search, readback, private proposals, revocation on a live connection and read-only access after reconnecting.

Four local interfaces are available to integrators.

- [Incremental intake](src/adapters/r11_chatgpt.py) starts at the consent checkpoint and accepts one confirmed excerpt at a time. Supply a trusted identity and continuous sequence. No ChatGPT connection or history access is enabled by default.
- [Encrypted incremental backups](src/r11_backup.py) support individual runs, retry checks and recovery point inventories. Capacity is checked before writing. Specify the mount point for a mounted target. Scheduling and pruning are separate operations.
- [Export inspection](src/portable_impact.py) verifies selected JSON exports against their original digests and counts copies and references without deleting records.
- [Body clearing](src/body_clear.py) is a local integration helper for use after explicit owner confirmation. It clears the current and historical bodies of a private note, removes search indexes and archives the title. Existing backups and exports are unchanged.

</details>

## Your data

- A new Mac installation uses `~/Library/Application Support/EternityX`. Docker mounts a persistent volume at `/data`. Memory text is readable in the database. Protect the profile and its [backups](docs/operations.md).
- Keep credentials out of the [sample configuration](.env.example). Cloud-assisted curation and [deeper searches](docs/adaptive-retrieval.md) send authorized content to selected models. Clients may also include retrieved text in their own model context.
- Pause learning globally or disable one connection in EternityX Memory. Manual saves and searches remain available when learning is paused.

[Agent guide](docs/agent.md) · [Image search](docs/images.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Third-party notices](THIRD_PARTY_NOTICES.md)
