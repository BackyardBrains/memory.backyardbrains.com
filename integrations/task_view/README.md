# Versioned task views on the app host

This client adapter takes the authenticated portable client's complete, validated context and projects current global clauses locally. It requires an owner-specific profile, held outside source control. No service endpoint, database migration, memory classification, credential or task runner changes are involved. The browser, remote clients and existing complete-packet contracts remain separate.

## Optional project selection

The [project policy engine](../../docs/project-policy.md) adds a separate, owner-scoped switch for project protections and task selection. Install the current client.py and projection.py together. The remaining instructions describe the global selector and its default behavior with project selection disabled.

## Activation

Install client.py, projection.py and report.py in a private task_view subdirectory alongside the existing watson_memory.py installation. Route only the explicit context --task-view command to client.py with its --task-view flag and normal scoped CLI options. The standard context command must continue to execute the original implementation. An optional --operation adds requirements. It never grants permission. A caller with unknown coverage should use the standard complete context command.

Profile fields include a protocol, a sorted index of all reviewed global row digests, core source IDs, topic patterns, source links, operation mappings, optional project topics, reviewed prefix boundaries, disambiguation patterns and a manual full-context pattern. All operating text comes from the validated current response. Never generate an index from unreviewed new rules. A changed or missing reviewed rule invalidates the profile. A new global joins every view in full until the profile is reviewed. Review the changed sources before replacing it. Keep the profile and receipts private. The enabled file contains the digest of the approved profile. An absent or mismatched file disables projection.

Only a validated, current, scoped task can return a task view. Its mode and receipt identify the selected subset, source count, digests and policy version. Applicable project rows and task evidence are preserved. A missing or unsupported scope, unknown operation, request for the complete packet or any reviewed-source change returns the original complete packet. An invalid source fails before rendering. There is no cache of user content.

The optional --session filter understands the existing SessionStart envelope. It preserves the independent summary, emits only a startup preamble and requires a task lookup before work. It never satisfies a task lookup. Unknown or explicitly scoped startup formats pass through. Pipe the original hook output through it only on a compatible client with task startup instructions.

## Monitoring and rollback

Run python3 report.py --days 7 from the installed directory. The local JSONL file records only aggregate sizes, timing, client, version and mode per render. It contains no question text or answers. Review actual output and effects independently. Keep the existing external authorization checks.

To restore full output for opted-in clients, atomically move enabled out of the directory and verify a fresh scoped call returns its complete, untruncated rules envelope. Legacy clients need no change. Do not remove the underlying full context endpoint. The app backup includes original wrappers and startup files for full reversion.

Run the isolated test suite with python3 -B -m unittest test_projection from this directory.
