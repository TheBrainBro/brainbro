# Hermes Agent

For requests like “Find my notes on the garden”, connect Hermes to BrainBro
[as an MCP server](#connect-as-an-mcp-server). To have Hermes look up relevant
notes before answering, even when you don't ask it to search, use the
[memory plugin](#use-brainbro-as-memory).

Choose one to start. The plugin connects to BrainBro over MCP on its own.
If you use both, each signs in separately. The plugin's read-only setting
doesn't restrict what Hermes can do through the other connection.

## Give Hermes a collection

Create a [collection](inbox-and-collections.md) called *Hermes memory*.
Add a note you can test with, such as “The garden shed is painted sage green.”

When BrainBro asks what Hermes can access, choose *Only some collections*
and select *Hermes memory*. Hermes can also see the collections inside it
and any notes filed both here and elsewhere.

Use this space for project decisions and facts you'll need again. Hermes
can send the notes it recalls to your model, so keep passwords, API keys,
private conversations and confidential client notes out of this collection
and its subcollections.

Start with *Read* alone. Turn off *Capture* and *Edit and organize*, which
are on by default. Leave *Publish* and *Delete* off. You can change
[permissions](mcp.md#permissions) later in *Settings* → *AI assistants* →
*Access* → *Permissions* for that connection.

## Connect as an MCP server

Copy the MCP URL from *Settings* → *AI assistants*. On the computer running
Hermes, open a terminal and replace the example URL with yours.

```sh
hermes mcp add brainbro --url https://brainbro.example.com/api/mcp --auth oauth
```

If you already added the [configuration by hand](mcp.md#hermes-agent),
skip the command above and run `hermes mcp login brainbro` instead.

Sign in to BrainBro with the collection and permissions above. Keep the
tools for listing collections, searching and reading notes enabled in Hermes.
Run `/reload mcp` in Hermes or start a new chat. Ask “Which BrainBro
collections can you see?” Check that only *Hermes memory* and its
subcollections appear. Then ask “Search BrainBro for the garden shed.
What color is it?”

To let Hermes save new notes, add *Capture*. To change, organize or archive
existing notes, add *Edit and organize*. With one collection selected, new
notes go there instead of the inbox.

## Use BrainBro as memory

[Hermes BrainBro](https://github.com/ragnarok22/hermes-brainbro) is a
separately maintained plugin for Linux and macOS. These steps use BrainBro
1.4.0 or later for OAuth and Hermes Agent 1.0.0 with its default profile.

### Install the plugin

To receive update notices, follow the plugin's
[installation guide](https://github.com/ragnarok22/hermes-brainbro#install-the-plugin).
Alternatively, install a fixed version with the commands below. They pin
[v0.4.0](https://github.com/ragnarok22/hermes-brainbro/releases/tag/v0.4.0)
with `--ref`, so Hermes skips update checks for this plugin.

```sh
hermes plugins install ragnarok22/hermes-brainbro --ref 764532d49e6e714e7e4bef8ed3e96b9b9a553b32 --no-enable
hermes plugins enable brainbro
```

### Set up recall

In `~/.hermes/config.yaml`, add or update these settings under a single
`memory` key. This keeps Hermes' own memory and user profile enabled.

```yaml
memory:
  provider: brainbro
  memory_enabled: true
  user_profile_enabled: true
```

In `~/.hermes/.env`, add these lines, using your own MCP URL from
*Settings* → *AI assistants*.

```dotenv
BRAINBRO_MCP_URL=https://brainbro.example.com/api/mcp
BRAINBRO_AUTH=oauth
BRAINBRO_MODE=recall-only
```

On the computer running Hermes, use Hermes' Python interpreter for the
sign-in command.

```sh
cd ~/.hermes/plugins/brainbro
python -m brainbro_memory.auth login --home "$HOME/.hermes"
```

Choose *Read* and *Only some collections* → *Hermes memory*. The plugin
rejects whole-account access. Over SSH, add `--manual` and follow the
[remote sign-in steps](https://github.com/ragnarok22/hermes-brainbro#sign-in-with-oauth).
Keep the browser's redirect URL out of chat.

Restart the gateway or relaunch Hermes. In a new chat, ask Hermes to run
`brainbro_status`. Check for `ready: true` and `mode: recall-only`. With
one collection selected, the plugin picks it as the default automatically.
Ask Hermes to run `brainbro_list_collections` to check what it can see.

In another new chat, ask “What color is the garden shed?” without mentioning
BrainBro. Look for *sage green* and check that Hermes recalled the note.

### Let Hermes save memories

In `recall-only`, Hermes saves new memories locally in `MEMORY.md`.
To also send new memories to BrainBro, give the *Hermes BrainBro*
connection *Read*, *Capture* and *Edit and organize*. Set
`BRAINBRO_MODE=read-write` in `~/.hermes/.env` and restart Hermes. The plugin
syncs memory changes to the default collection. `USER.md` stays local.

Ask Hermes to remember a test fact. Check that the note appears in
*Hermes memory* and that `brainbro_status` reports `pending: 0`. If a write
is still queued, check `last_sync_error` before trying again.

To use BrainBro as the primary memory, follow the plugin's
[memory modes guide](https://github.com/ragnarok22/hermes-brainbro#memory-modes)
before disabling local memory.
