# Universal project policies

Watson remains the source of instruction text. The optional project engine uses the authenticated owner's current rules, reviewed decisions and explicit correction links. No per-project template, client prompt, model call, migration or project registry is required. The global task-view switch remains independent.

## What a request sees

* Normal context and rules reads always include the complete applicable rule list. Active protections add any shared restrictions with their original project, capture and revision. A knowledge correction is labeled as evidence and is never an authorization. A rule linked to such a correction carries the correction IDs. Use context to obtain the evidence.
* A scoped task request starts with that verified packet. The server computes positions within it. The portable server client obtains the full packet with `view=source` and validates the positions against the query, scope, complete rows, evidence and digest. Native `view=task` requests use the same projection in the API. Bootstrap, legacy consumers and unscoped briefs retain their original contracts.
* The engine matches distinctive words and optional subject tags against each project's own text. It keeps whole source rows, companion subrules, explicit dependencies, corrections and restrictions. A reviewed fact card is already a projection. No additional paraphrase, token cutoff or recency cutoff is applied. References in receipts do not automatically make the entire timeline operative.
* A scoped brief can return exact rows. For a large result it keeps ranked project matches, their companion clauses and explicit holds and labels the brief partial. A brief cannot replace full context for an audit or consequential action.
* Missing coverage, weak or mixed intent, explicit full reads, tool operations, recognized consequential requests and unvalidated versions keep all project rows. Global selection has its own fallback. Failure to verify the mandatory source set is an error. No plan or historical approval permits tool use. The caller still needs independent authority.

## Learning and review

Place restrictions and corrections in Watson once. Use the existing policy classification for instructions. Record decisions and historical evidence separately. Optional leading tags such as `[project: atlas][project: orchard][hold]` or `[applies-to: orchard]` with an explicit prohibition let a rule restrict another project. A name in discussion alone is insufficient. For a local exception, name the specific field and source it corrects. The engine retrieves active same-owner knowledge that explicitly corrects a local rule even if semantic search missed it. It does not turn that knowledge into policy. A quoted or implicit reference may need review.

A new or revised project immediately receives its full rules. The existing memory quality timer discovers scopes, verifies every current source identity, exercises correction chains and labeled topics and atomically writes a private catalog. Its signatures bind text, revisions, companion keys, shared restrictions and linked evidence. Catalog drift restores full project delivery until revalidation. A disappeared linked correction remains quarantined across refreshes. Check the current authority before resolving that dependency. Restoring the verified relationship clears quarantine on the next check. No automatic deletion, rewriting or policy promotion occurs.

The catalog counts identical content and multiple corrective successors. It keeps disputed branches together. These checks detect structural changes and cannot decide the meaning of every conflict. Review unexpected growth or disagreements with the original sources. Use new unseen cases for behavioral monitoring.

## Operation

Use the enrolled owner's private task-view directory and the existing service environment. The file `project-mode` accepts one of the following values.

| Mode | Effect |
| --- | --- |
| absent or off | Previous behavior |
| shadow | Private measurements, unchanged responses |
| guard | Include shared restrictions and linked evidence, retain full project rules on task requests |
| active | Also permit deterministic project selection for validated versions |

Use atomic file replacement. Run the existing quality service or call `packages.memory_retrieval.project_engine.refresh(session, owner)` with a read-only database session after enrollment. Keep `project-catalog.json` private. The daily quality report includes aggregate project counts. Check `project-events.jsonl` for candidate counts, character sizes, reasons and elapsed time. These are selection candidates. The global selector can still revert to the complete packet. No query, slug, instruction or client-provided identifier is logged there.

Verify a scoped source read, exact full fallback, a projected task, shared restriction, critical correction, startup and brief after a rollout. Test both API and portable clients. The project switch can be moved to guard or off without restarting the application. Turning the project switch off restores the previous project path and keeps the global task-view selector intact.

Run the project and selector tests with `python -m pytest tests/test_project_engine.py tests/test_project_links.py tests/test_selector.py` in the application environment. Use an isolated task-view directory and disposable database for the wider suite.
