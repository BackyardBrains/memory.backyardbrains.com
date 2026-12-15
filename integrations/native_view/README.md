# Watson client delivery

The API runs the same selector as the local app client. No instruction text or private profile is bundled with a client. All data still comes from the authenticated user's current memory records. An operation hint can add rules. Neither routing nor a client label authorizes an action.

## API

* Plain GET /v1/context continues to deliver the complete rules envelope. For scoped work add view=task and optionally operation with comma-separated hints. Valid selected packets have mode=task-view and a task_view receipt. A complete packet is the fallback for unresolved scope, changed sources, a disabled selector or unknown routing. Use the full endpoint for audits.
* GET /v1/context?view=bootstrap with no task, operation or project is for startup only. A real task always needs a fresh lookup.
* GET /v1/brief continues to return standing_rules, vocabulary, rules_for_task and evidence. For the enrolled owner it uses verified global clauses including for questions with no project. The first reviewed core source carrying the standing tag is the general instruction set. The vocabulary and project search excerpts remain available. A single-topic correction cannot replace the general rules. Only selected global clauses appear, with reviewed spans preserved. A brief never represents complete project coverage. Require status ok, a supported protocol and a matching rules_for_task digest for the new native path. Refresh from the full endpoint for uncertain coverage. A stale rollout returns an explicit incomplete brief. The disabled route uses the original brief.
* A missing or different owner pin keeps legacy behavior. Client names do not select owners.

## Activation and recovery

Use a private directory set by MEMORY_TASK_VIEW_DIR (default /var/lib/byb-memory-health/task-view). Install owner.sha256 containing the selector digest of the authenticated user's ID, reference the protected reviewed profile.json, then atomically install enabled containing the matching profile digest. Keep the approval switch independent from the local client's switch. Resolve changes in the source rows through review before activating a new digest. Always validate an enrolled query against the full endpoint and test a real brief through each adapter.

Move enabled outside this directory to restore original responses. No database conversion is involved. Clients can omit --task-view at any time. Retain the full endpoint and recovery backup.

events.jsonl holds time, allowlisted client category, version, outcome, counts, characters and selection duration. Use integrations.task_view.report.report on that path to aggregate. For briefs the source count covers globals and the output counts include vocabulary and project hits. Neither includes evidence. Measure full wire tokens and round-trip time separately. Exclude synthetic probes and inspect actual tool effects for compliance.

## Native Mac clients

Run python3 -I -B native_view/install.py from integrations on a Mac with an existing portable Codex and Claude setup. The installer preserves credentials, retains the original CLI path for complete packets and backs up edited files privately in the user's local state. It stops on unrecognized configurations. Open a new session to pick up changed startup files. See [Watson Reader](../chatgpt_desktop/README.md) for the optional read-only desktop tool. Run python3 -I -B native_view/desktop_claude.py after the Watson Reader installation for Claude Desktop. Relaunch the desktop clients after setup and verify a new tool call in each. A successful command-line probe cannot certify an existing conversation.
