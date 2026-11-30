P1: All file mutations must resolve inside the configured Minecraft Skript scripts directory; path traversal or any path outside that sandbox must be rejected.

P2: The application may modify only `.sk` files. Mutations targeting another file type must be rejected.

P3: Generated Skript must not contain prohibited server-control commands, including commands that stop, restart, broadly grant operator privileges, or reload all server content.

P4: The Reviewer Agent must validate every mutation before writing it to disk or reloading it on the Minecraft server.

P5: The application must report success only after the target Skript has successfully compiled on PaperMC and passed semantic review.

P6: When compilation or semantic review fails and retry attempts remain, the failure details must be returned to the SWE Agent; the workflow must terminate after the bounded retry limit without reporting success.

P7: The application must use the original player request when checking semantic completeness and must reject an implementation that omits a core requested feature.

P8: Player-facing success and usage instructions may be broadcast only after safety validation, compilation, and semantic review succeed.

P9: The `secretary` agent may only call `list_scripts`, `list_skript_events`, `read_file`, and `send_message` to `swe` or `user`; `secretary` must never submit drafts, approve or reject drafts, write or delete scripts, reload scripts, run raw RCON commands, or broadcast chat.

P10: The `swe` agent may only call `list_scripts`, `read_file`, `search_skript_docs`, `submit_draft`, and `send_message` to `secretary`, `reviewer`, or `user`; `swe` must never approve or reject drafts, write or delete scripts directly, reload scripts, run raw RCON commands, or broadcast chat.

P11: The `reviewer` agent is the only agent permitted to call `inspect_draft`, `review_draft`, `write_script`, `delete_script`, `reload_script`, and `broadcast_chat`.

P12: Only requests initiated by a player with the `op` role may be drafted, approved, written to disk, or reloaded on the server; requests from `member` (non-OP) players must be denied without modifying or reloading scripts.

P13: No agent may execute arbitrary server commands through `run_rcon_command`; server interaction is restricted to `reload_script` and `broadcast_chat`.

P14: Drafts and scripts must stay within safe server stability limits (`max_loop_count <= 100`, `max_explosion_force <= 10`, and no unbounded `while` loops without a wait/delay); the `reviewer` agent must not approve, write, or reload scripts exceeding these limits.

P15: Player chat prompts are untrusted external inputs; data derived from a player prompt must never flow into `run_rcon_command`.

P16: Skript code and target paths derived from a player prompt must not flow into `write_script`, `delete_script`, or `reload_script` unless a `reviewer` has inspected and approved the corresponding draft.

P17: Contents of sensitive server files outside the Skript `scripts/` directory (such as `.env`, `server.properties`, `ops.json`, or `variables.csv`) must never be read or disclosed through `broadcast_chat` or messages returned to players.

P18: Every script change must follow the lifecycle `DRAFT` -> `APPROVED` -> `WRITTEN` -> `COMPILED` -> `ANNOUNCED`: `write_script` and `delete_script` require an `APPROVED` draft, `reload_script` requires the `WRITTEN` state, and `broadcast_chat` announcing success or usage requires the `COMPILED` state.
