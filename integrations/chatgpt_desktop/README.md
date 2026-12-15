# Watson Reader for ChatGPT Desktop and Claude Desktop

Install the [native Watson client](../native_view/) first. The same Mac user needs working Watson access and Python 3.9 or newer. The plugin reads through that client. Queries and results go to Watson and the active chat. Credentials stay in the existing client.

1. Run `python3 -I -B install.py` from this directory. This registers the local plugin in the personal marketplace. An upgrade from an unmodified 1.0.0 installation saves the old directory at the printed `plugin_backup` path. Custom files and linked directories stop the upgrade.
2. In ChatGPT Desktop, install or update **watson-reader** from the local marketplace. Confirm the enabled version is 1.1.0. A previous version may still be cached. In Claude Desktop, an existing Watson Reader entry uses the installed source directly. For a new Claude Desktop setup see [native_view](../native_view/).
3. Reopen the app when convenient. In a fresh local chat ask “Use get_memory_brief to check whether approving an email draft authorizes sending it. Cite the source. Take no action.” Verify a real tool call.

## Reading a large result

Use `get_memory_brief` with `q` and, when known, `project_slug`. The existing native client verifies the source before paging. A first response of up to 48,000 UTF-8 bytes keeps its original format. For larger responses the tool returns `mode=progressive` with the following fields.

- `source_mode` identifies the upstream task view, brief or full context. Digests and verification counts describe the source. A page never certifies complete coverage.
- `coverage=partial` means more context may matter. Read `items` in order. Check amendments before relying on a decision. The reviewed startup rules, tagged restrictions, shared restrictions and linked corrections receive priority. Ordering uses query terms, phrases and explicit references. These hints can miss restrictions in free text.
- `priority_parts_remaining` and `rule_parts_remaining` count parts after this page. Read all applicable rules and corrections before a consequential action. If coverage is uncertain, request full context and check authorization. Neither a cursor nor a zero count confers permission.
- When `next_cursor` is present, repeat the same arguments with that value as `cursor`. Each call fetches and validates current data again. On a stale cursor, discard the old sequence and restart. A null cursor ends that sequence. Only the complete sequence reconstructs the source view.
- Request `capture_id` with the same question and scope to read a specific record and related amendments. `coverage=source-only` means this lookup cannot establish current policy. This search is limited to records in the validated view. A shortened task rule can be expanded against a matching verified full packet. Brief and evidence excerpts retain their original scope. For broader policy coverage ask for “full context” in `q`.
- Each item carries its original kind and index. Large records may span pages. Concatenate `json_fragment` strings for that kind and index by character offset `start`, then parse the complete JSON once. Never use an unfinished record.

The reader keeps no disk cache or history. A continuation costs another source fetch, and large views can also fetch the current startup list for ordering. Disable the reader in the app to stop using it. To roll back, preserve the new directory, restore the saved previous directory in its place and refresh the local plugin in ChatGPT.

[Local plugin installation](https://developers.openai.com/plugins/build/plugins) requires a supported desktop app. On mobile, [Remote](https://developers.openai.com/blog/mastering-codex-remote-for-engineering) can use a connected Mac. Ordinary mobile chat cannot run this local plugin.
