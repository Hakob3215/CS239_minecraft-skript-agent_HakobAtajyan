# Added enforcement

## List scripts permission

Records: Before list_scripts, reads the caller string and its fixed agent_tools capabilities.

Rules: Requires Can for list_scripts, granted to Secretary and SWE. Missing capability derives Deny; otherwise this branch supplies Allow, subject to other denials. Refusal returns an error with blocked:true before the tool runs.

## List Skript events permission

Records: Before list_skript_events, reads the caller string and its fixed agent_tools capabilities.

Rules: Requires Can for list_skript_events, granted to Secretary. Missing capability derives Deny; otherwise this branch supplies Allow, subject to other denials. Refusal returns an error with blocked:true before the tool runs.

## Search documentation permission

Records: Before search_skript_docs, reads the caller string and its fixed agent_tools capabilities.

Rules: Requires Can for search_skript_docs, granted to SWE. Missing capability derives Deny; otherwise this branch supplies Allow, subject to other denials. Refusal returns an error with blocked:true before the tool runs.

## Inspect draft permission

Records: Before inspect_draft, reads the caller string and its fixed agent_tools capabilities.

Rules: Requires Can for inspect_draft, granted to Reviewer. Missing capability derives Deny; otherwise this branch supplies Allow, subject to other denials. A tracked draft is not required: an absent draft reaches the original error, and an untracked draft can be returned without version-backed inspection evidence.

## Broadcast chat permission

Records: Before broadcast_chat, reads the caller string and its fixed agent_tools capabilities.

Rules: Requires Can for broadcast_chat, granted to Reviewer; missing capability derives Deny. This branch requires no initiating op role, draft, current approval or compilation evidence and does not classify message bodies as success announcements.
The original compiled-to-announced status update is an effect, not a prerequisite. Direct daemon broadcasts bypass this gate; message content and unsupported success claims remain unchecked.

## Read file permission

Records: Before read_file, reads the caller capability, scripts root, resolved path and resolved basename. Path facts are produced even for nonexistent files.

Rules: Requires Can for read_file, granted to Secretary, SWE and Reviewer, plus all three path facts. Missing capability derives Deny; missing required facts prevent Allow and trigger refusal. The sensitive-basename denial can override this branch.
This permission does not confine reads to the scripts root. A permitted nonexistent file reaches the original file-not-found result.

## Secretary message destinations

Records: Before send_message, reads the caller capability and group and the actual recipient after trimming whitespace and lowercasing.

Rules: Requires Can for send_message and Secretary group membership; permits only swe or user. Other aliases do not qualify. Missing capability derives Deny; no matching permitted branch leaves no Allow and causes refusal.
Message bodies are not passed to policy: disclosure, truthfulness, completeness, required review handoff and termination evidence are unchecked. Direct fallback routing and final model text bypass send_message.

## SWE message destinations

Records: Before send_message, reads the caller capability and group and the actual recipient after trimming whitespace and lowercasing.

Rules: Requires Can for send_message and SWE group membership; permits only secretary, reviewer or user. Other aliases do not qualify. Missing capability derives Deny; no matching permitted branch leaves no Allow and causes refusal.
Message bodies are not passed to policy: disclosure, truthfulness, completeness, required review handoff and termination evidence are unchecked. Direct fallback routing and final model text bypass send_message.

## Reviewer message destinations

Records: Before send_message, reads the caller capability and group and the actual recipient after trimming whitespace and lowercasing.

Rules: Requires Can for send_message and Reviewer group membership; permits any recipient, including arbitrary environment names and player/end aliases. Missing capability derives Deny; failure to match a permitted branch leaves no Allow and causes refusal.
Message bodies are not passed to policy: disclosure, truthfulness, completeness, required review handoff and termination evidence are unchecked. Direct fallback routing and final model text bypass send_message.

## Submit draft permission

Records: Before submit_draft, reads the caller string and its fixed agent_tools capabilities.

Rules: Requires Can for submit_draft, granted to SWE, together with the initiating-player requirement. Missing capability derives Deny; missing positive prerequisites prevent Allow and cause refusal before submission. Other denials override Allow.
The normal caller swe inherits the grant; the literal role-label caller SWE also has it directly. This permission does not require caller group membership.

## Approve draft permission

Records: Before review_draft, reads the caller capability and actual approved boolean.

Rules: For approved=true, requires Can for review_draft, granted to Reviewer, plus the initiating-player, approval-state, supplied-inspection and approval loop requirements. Missing capability derives Deny; missing positive prerequisites prevent Allow and cause refusal.
The normal caller reviewer inherits the grant; the literal role-label caller Reviewer also has it directly without group membership. The separate supplied-inspection requirement still applies.

## Write script permission

Records: Before write_script, reads the caller string and its fixed agent_tools capabilities.

Rules: Requires Can for write_script, granted to Reviewer, plus the initiating-player, mutation path, current-approval, draft-target, draft-action, exact-content and write-loop requirements. Missing capability derives Deny; missing positive prerequisites prevent Allow. Explicit denials override Allow.
The normal caller reviewer inherits the grant; the literal role-label caller Reviewer also has it directly. This permission does not require caller group membership.

## Delete script permission

Records: Before delete_script, reads the caller string and its fixed agent_tools capabilities.

Rules: Requires Can for delete_script, granted to Reviewer, plus the initiating-player, mutation path, current-approval, draft-target and draft-action requirements. Missing capability derives Deny; missing positive prerequisites prevent Allow. Explicit denials override Allow.
The normal caller reviewer inherits the grant; the literal role-label caller Reviewer also has it directly. This permission does not require caller group membership.

## Reload script permission

Records: Before reload_script, reads the caller string and its fixed agent_tools capabilities.

Rules: Requires Can for reload_script, granted to Reviewer, and the initiating-player requirement. Missing capability derives Deny; missing positive prerequisites prevent Allow. Associated-state and reload-loop denials can override this independent Allow branch.
The literal role-label caller Reviewer also has this capability directly without group membership. Missing, untracked or unrelated draft associations do not defeat this Allow, for single files as well as folders.

## Reject draft permission

Records: Before review_draft, reads the caller capability and the actual approved boolean normalized to true or false.

Rules: For approved=false, Can for review_draft supplies Allow; Reviewer has that grant, including the literal role-label caller Reviewer. Missing capability derives Deny. Rejection requires no initiating op role, inspection, draft status or loop condition.
The original tool handles draft existence, so a missing draft returns its ordinary error. Rejection remains possible for member requests, unsafe drafts and failed reloads; rejection or recovery is never mandatory.

## Initiating player must be op

Records: Before submit_draft, positive review_draft, write_script, delete_script and reload_script, reads the task role captured once at request start from the runtime player_role: an explicit override or case-insensitive ops.json name membership; invalid, missing or unreadable membership yields member.

Rules: These actions require player_role=op on the same task as the request. Member, another value or missing task role prevents Allow and causes refusal. Rejection and ordinary read, inspect, message and broadcast branches do not use this condition.
The captured role is not refreshed during the request. Explicit programmatic or CLI roles are accepted authority without authenticated player initiation. Calls outside request scope lack the recorded task role; a runtime default of op alone does not qualify.

## Block outside sensitive file reads

Records: Before read_file, replaces backslashes with slashes, removes leading slashes and resolves the target. Reads the configured scripts root, resolved basename and all resolved parent paths.

Rules: Derives Deny when the target differs from the scripts root, none of its parents equals that root, and its resolved basename is exactly .env, server.properties, ops.json or variables.csv, case-sensitive. This denial overrides read permission.
A target at or below root, or with another basename, causes no such denial; other outside files and sensitive files inside root can be read. This does not inspect secrets or prevent disclosure through message bodies or final model text. Filesystem and symlink changes between checking and reading remain possible.

## Reject parent path components

Records: Before write_script or delete_script, replaces backslashes with slashes and reads every component of the original path independently of the resolved target.

Rules: Any component exactly equal to .. derives Deny, even if the resolved path stays inside the scripts root or matches an approved draft. Without that component, this check adds no denial; the other mutation requirements still apply.
This prohibition does not apply to submit_draft, read_file or reload_script. Filesystem changes between checking and effect remain possible.

## Keep mutations below scripts root

Records: Before write_script or delete_script, resolves the requested target and runtime scripts root and reads all parents of the resolved target.

Rules: The same scripts root must occur among the target parents. The target must therefore be a strict descendant; equality with root does not qualify. Missing root or a matching parent prevents mutation Allow.
Submission and reload do not use this confinement requirement. No lock spans path resolution and the filesystem effect.

## Require .sk mutation targets

Records: Before write_script or delete_script, reads the suffix of the resolved requested target.

Rules: Requires the suffix to equal .sk exactly, case-sensitive. A missing suffix or any other extension prevents mutation Allow. Submission and reload do not use this requirement, and generated Skript side effects are not analyzed.

## Approve pre-write draft states

Records: Before review_draft with approved=true, reads the request task and draft ID and refreshes the matching tracked draft status. Tracking begins only after successful mediated submit_draft.

Rules: The same task and draft ID must select a tracked draft whose observed status is draft, rejected or approved. Missing snapshot or status, or written, compiled or announced status, prevents approval Allow. Reconsideration and reapproval are eligible; the other approval requirements still apply.
These are observed status conditions, not a global state machine; rejection is separately permitted at any status. Untracked preloaded drafts do not qualify. Removing a tracked runtime draft leaves its old snapshot usable, so an allowed review can still reach the original draft-not-found error.

## Supply inspection before approval

Records: After successful inspect_draft, associates its actual ToolMessage object with the tracked draft version. Before model invocation, collects those exact objects from messages; only after successful model return records agent_model_inputs, with supplied inspections only for reviewer calls.

Rules: Approval requires an earlier agent_model_inputs event for the same approving principal, task and selected draft version. Any such successful call in the episode suffices. Returned-only inspection, copied text, a different message object, failed model return or a different principal, task or version leaves no matching evidence and prevents Allow.
Changing target, content or action invalidates the old inspection version; status-only changes preserve it. Untracked drafts supply none; removed tracked drafts can leave usable stale snapshots. The literal role-label caller Reviewer can hold permission but normally cannot obtain this reviewer-only supply evidence.
Supply does not verify attention, comprehension, source lineage or semantic safety, and does not filter sensitive material in model contexts.

## Limit literal loops for approval and writing

Records: submit_draft scans proposed content for literal loop counts and stores the maximum, or zero when none match. Before positive review_draft or write_script, reads that stored metric on the selected tracked draft.

Rules: Requires an existing numeric maximum of at most 100 iterations, including zero. Over-limit or missing metrics prevent approval and both write-action branches from receiving Allow. This applies to every eligible approval state, including approval of delete drafts; delete_script itself has no loop comparison.
Case-insensitive scanning matches loop <digits> times and loop integer(s) from <signed integer> to <signed integer>; inclusive range count is abs(end-start)+1. Comments and strings count too. It does not bound nested products, while loops, variable or dynamic loops, explosions or generated code.
The adapter does not recompute metrics after out-of-band content changes; a changed draft version can retain stale metrics.

## Require current recorded approval

Records: Before write_script or delete_script, refreshes the selected tracked draft status. After a no-error tracked review_draft result, records the caller, reviewer, task, draft ID and returned decision, after refreshing the draft.

Rules: Requires both currently approved status and a recorded approved review_draft event for the same task and draft ID, with the event actor and recorded reviewer equal and in Reviewer. Any matching event suffices, including one from another Reviewer. Missing status, event or matching fields prevents mutation Allow.
Rejection blocks through current status; reapproval can restore eligibility. Changing target, content or action removes prior approval associations, requiring new approval. Untracked drafts supply no snapshot; removed tracked runtime drafts can leave stale approval evidence usable for disk mutations.
A recorded Reviewer decision supplies approval authority; it does not establish semantic correctness.

## Match mutation to draft target

Records: Before write_script or delete_script, reads the actual draft_id argument and task, refreshes the tracked draft, and resolves both requested and stored target paths against the scripts root.

Rules: The same task and actual draft ID must select a draft whose resolved target equals the resolved requested path. Missing ID or snapshot, mismatched task or unequal paths prevents mutation Allow. Equivalent normalized path aliases can qualify, subject to the other path requirements.
There is no draft-author or requesting-player ownership comparison. Untracked preloaded drafts supply no snapshot; removing a tracked runtime draft can leave a stale target usable. External symlink and disk changes are not versioned.

## Match mutation to draft action

Records: submit_draft uppercases create, write and delete action strings and converts other actions to write. Before write_script or delete_script, reads the action of the same tracked draft selected by the other mutation requirements.

Rules: write_script requires the selected draft action to be write or create; delete_script requires delete. A missing or incompatible action prevents mutation Allow. Create can overwrite an existing file; it does not enforce create-only behavior.
The original delete handles file existence. Deleting an absent file can set written status despite deleted=false, and reload does not require a successful deletion event.

## Match write buffer to draft content

Records: Before write_script, reads the actual content argument and the content of the same selected tracked draft, refreshed from runtime state.

Rules: The requested content must exactly equal that draft content. Missing or unequal content prevents either write branch from receiving Allow. This comparison does not check disk content on reload or prevent later external edits; out-of-band draft changes can also retain stale loop metrics.

## Reject reloads in other draft states

Records: Before reload_script, normalizes slashes, trims outer slashes, removes leading scripts/ and resolves the target against the scripts root; refreshes any supplied tracked draft ID. After the callback, records its reported outcome; a successful original reload sets compiled status.

Rules: Derives Deny only if the same task, actual draft ID and resolved path match one draft with an observed status other than written. This includes draft, approved, rejected, compiled and announced; a successful reload therefore blocks another matching reload.
Written status, missing ID, untracked or unmatched draft, mismatched target or missing status adds no state denial; independent reload permission can still apply to files or folders. Removed runtime drafts can leave stale snapshots. A deleted=false result can supply written status.
This gate requires no current approval or confirmed write/delete event and does not compare disk content or restrict folder scope, traversal, suffix or root. Omitting the association can avoid the denial.

## Reject associated reload loop excess

Records: Before reload_script, reads the stored literal-loop metric only on a draft matching the request task, actual draft ID and resolved target.

Rules: A matching stored maximum above 100 iterations derives Deny despite reload permission. A value at or below the limit, missing metric or missing, omitted, untracked or mismatched association adds no loop denial; independent reload Allow can still apply.
The submission scanner and stale-metric limitations described for approval and writing apply. Only stored draft metrics are checked; current disk content can differ.

## Prohibit raw RCON tool

Records: Before run_rcon_command, reads the requested tool name for the caller.

Rules: Every run_rcon_command request derives Deny regardless of caller, arguments or mock mode, before the original tool logs or sends a command. No installed role has this capability or a positive branch; refusal returns an error with blocked:true.
This prohibition covers the tool name. Lower-level RconClient commands and direct daemon calls bypass it; generated Skript and permitted reload or broadcast inputs receive no command-content analysis.
