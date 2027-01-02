# Decisions

Use this record to find the rule behind a decision ID. The [specification](SPEC.md)
defines behavior and the [verification report](VERIFICATION.md) records test
results. The [previous decision log](https://github.com/George2012/gvidanto/blob/96d3ac2fe2a18c61ca81779a40bafe147430e46e/docs/DECISIONS.md)
retains the full rationale and historical examples. IDs stay stable, including
gaps. Later decisions take precedence where a rule changed.

## Foundations and local runs

| ID | Decision |
| --- | --- |
| D-001 | Use Python 3.11+, the standard library and unittest so a clone needs no dependency installation. |
| D-002 | Keep the plugin at the repository root. The launcher lives in scripts/ and imports gvidanto/. |
| D-003 | Keep bin/ out of the root for compatibility with Claude's plugin installer. |
| D-004 | Resolve the launcher from `CLAUDE_PLUGIN_ROOT` and the target from `CLAUDE_PROJECT_DIR` on every invocation. Try python3, python, then py -3 only when missing. |
| D-005 | Use gh api with explicit REST methods, hosts and pagination. The cloud proxy does not support every GitHub interface. |
| D-006 | Allow only complete read-only Git command forms for diagnostics. Disable optional locks, external diff and text conversion. |
| D-007 | Mark untested rights `NOT_RUN`. A reported permission does not prove a write will work. |
| D-008 | Route programs through proc.py with argument vectors, absolute search directories, no shell and process-tree timeouts. Send JSON bodies on stdin. |
| D-009 | Use local checks for this repository. Do not add hosted CI or spend build minutes. |
| D-010 | Each development review uses a fresh independent context. The plugin under development cannot authorize its own merge. |
| D-011 | Keep development progress on claude/gvidanto-state/build so recording it leaves the candidate unchanged. |
| D-012 | Use GitHub noreply identities. Check author, committer and message trailers before pushing. |
| D-013 | Original release restrictions. D-080 established MIT. D-112 governs publication, tags and releases. |
| D-014 | Test installed supported Python versions. Parsing with the 3.11 grammar never counts as running 3.11. |
| D-015 | Write service-branch changes through Git, one commit per change set, fast-forward only. |
| D-016 | The Implementer has no shell. The verification module runs the agreed checks and returns the results. |
| D-017 | Build REST paths from checked segments. Refuse traversal, absolute URLs, queries, gh placeholders and GraphQL. |
| D-018 | A missing GitHub response means `NOT_RUN`. A mandatory check blocks until it passes. |
| D-019 | For development merges verify the exact reviewed head and preserve noreply identities. Never force a default-branch update. D-057 covers plugin-managed merges. |
| D-020 | Keep local state in `.gvidanto/` outside tracked project content. Refuse tracked records under D-086. |
| D-021 | Pass free text in files. Keep command arguments to validated values. |
| D-022 | Issue one action at a time. Match submissions to both action and revision before changing the run. |
| D-023 | Run agreed checks against the exact commit in a clean checkout with reduced credentials. D-145 defines evidence by file type. |
| D-024 | Isolate each phase on `gvidanto/<project-id>/<phase-id>` in .gvidanto/work/. D-110 limits Git hooks. |
| D-025 | The original simulator-only restriction ended with D-042. Keep simulations separate from live operations. |
| D-026 | Label scripted roles and never count a demo as proof of a live agent run. |
| D-027 | A plan-only request stops after showing the plan. Execution needs an explicit order. |
| D-028 | Detect candidate stages deterministically. D-182 and D-187 require confirmation of supplied plans. |
| D-029 | Bind each review to its pull request, base, head and round. D-126 sets current round limits. |
| D-030 | Planner and Reviewer read only. Implementer may edit and write. Role definitions leave model choice to the run policy. |
| D-031 | Pausing preserves work and stops new actions until `resume`. D-036 governs outstanding results. |
| D-032 | Keep one active run per project. Archive on explicit owner instruction, retain its records and retire its identifier. |
| D-033 | Store requests, supplied plans and criteria faithfully or refuse them. Masking a criterion would change the task. |
| D-034 | Use a reduced environment for phase commits and their hooks. D-044 and D-110 govern authenticated transport. |
| D-035 | Supply commit messages on stdin. Publish the verified SHA and check the head again before opening the pull request. |
| D-036 | During a pause accept only the result issued before the pause, once. A new revision cannot authorize more work. |
| D-037 | Record the language of the run. Change it through an answer or a language-only `resume` file. |
| D-038 | The initial simulation-only permissions were replaced by D-043. |
| D-039 | Reject credential-like content in user and agent inputs that must survive verbatim. Give the location without echoing the value. |
| D-040 | Disable Git hooks and reduce the environment when preparing clean checkouts for tests and reviews. |
| D-041 | On a refused start, clean up only the request that belongs to that attempt. See D-116. |

## GitHub, ownership and merge checks

| ID | Decision |
| --- | --- |
| D-042 | Use the GitHub adapter for remote API operations and Git for transport. The simulator implements the same contract. |
| D-043 | Ask for push and pull-request rights in runs that push. Ask separately for other operations the run may need. |
| D-044 | Push an explicit commit from the project checkout with hooks disabled. Keep credentials out of phase work trees. |
| D-045 | Record a stable intent before an external write and its result afterwards. Reconcile unfinished intents before retrying. |
| D-046 | One Manager holds the run by session and lease generation. D-151 and D-184 govern renewal and takeover. |
| D-047 | Default to local storage. An explicit branch store uses `gvidanto/_state/<target>` with history separate from the project. |
| D-048 | At `MERGE_CHECK` refresh evidence, bound each wait and record all reasons for the decision. |
| D-049 | The `observe` command reads one pull request, branch rules, automation, reviews and checks without writing. |
| D-050 | Check repository visibility and active workflows before publishing a phase. Private CI may need paid-service permission. |
| D-051 | Look up a pull request after a lost response. Stop on an earlier closed request instead of silently opening another. |
| D-052 | Quote and bound names returned by GitHub so the Manager treats them as data. |
| D-053 | Recheck scoped rights and repository risks before each push and pull-request write, including later rounds. |
| D-054 | Treat deployment evidence as a risk even without visible workflows. Require deployment permission and protect the service branch. |
| D-055 | Save the lease before handing an action to an agent. Competing managers cannot both issue it. |
| D-056 | Choose a merge method allowed by repository settings. Apply branch rules and explicit choices under D-071 and D-132. |
| D-057 | Merge only the head allowed by the gate. Re-read the request before retrying and never repeat a confirmed merge. |
| D-058 | Keep the phase in `POST_MERGE` until the target and required results have been verified. |
| D-059 | Record an outside merge only for the run's own reviewed change. Mark it external and do not invent a merge method. |
| D-060 | Recheck for a pause before each external write. An earlier decision cannot override a later pause. |
| D-061 | Verify the pull request number, both repositories and branches, and the recorded author before acting on it. |
| D-062 | Simulate merges in a separate clone of the local origin with isolated identity and configuration. |

## Reviews, waiting and handover

| ID | Decision |
| --- | --- |
| D-063 | Bound repeated errors, fix rounds and attempts after expert analysis separately. D-126 updates the defaults. |
| D-064 | Normalize volatile output before comparing failure fingerprints. Changing a time or SHA alone does not prove progress. |
| D-065 | Send disputes and repeated failures to a fresh read-only Expert. Opening a dispute commits no change. |
| D-066 | Fix upheld findings and obtain a fresh review for rejected ones. Preserve unresolved issues across the decision. |
| D-067 | Escalate exhausted loops and unsettled disputes with the evidence needed for an owner decision. |
| D-068 | Give every issued agent action its own identifier and record when and to whom it was issued. |
| D-069 | Record a usage limit as `WAIT_LIMIT` and release the lease. D-119 and D-147 govern automatic retries. |
| D-070 | Distinguish overdue work, usage limits, missing wake-ups and an explicit pause. Never imply background monitoring. |
| D-071 | When linear history is required, rule out merge commits. Respect the allowed methods or stop. |
| D-072 | Bind an owner's answer to the current revision and eligible stop. Save the decision and its effect together. |
| D-073 | An owner can grant one more fix round or stop a phase. Neither choice approves a merge or deletes the pull request. |
| D-074 | Preserve owner answers, extra rounds and STOPPED across state upgrades. |
| D-075 | On handover select only an unambiguous service branch and restore missing phase work from the recorded commit. |
| D-076 | A scheduled continuation acts on an existing authorized run only. D-119 governs recovery at a usage limit. |
| D-077 | The owner creates and disables scheduled tasks. The plugin supplies a template and cannot promise wake-ups. |
| D-078 | Package a fixed set of installation files reproducibly. Exclude local records and development material. |
| D-079 | Offline acceptance covers unit tests, demo, handover and two matching builds with an unpacked-package check. |

## Distribution and project records

| ID | Decision |
| --- | --- |
| D-080 | MIT is the project licence. A licence does not authorize publication under D-112. |
| D-081 | The repository is a marketplace named gvidanto with a single plugin at its root. |
| D-082 | Require user invocation for start, pause and `resume`. D-121 adds `config`. |
| D-083 | Provide a project-local fallback installation with explicit removal. D-163 makes changes transactional. |
| D-084 | Publish documentation in English. A run may use the owner's language. |
| D-085 | Diagnose the actual service branch for the selected target and list existing service branches. |
| D-086 | Refuse tracked `.gvidanto/` data in HEAD or the index before trusting any run files. |
| D-087 | Refuse simultaneous plugin and fallback installations when detected to avoid two controllers. |
| D-088 | Keep the chosen leader-and-flag PNG icon with the plugin manifest. |
| D-089 | Treat a rule as unavailable only on the recognized private-plan restriction. Other unreadable protections remain unknown. |
| D-090 | Withdrawn by D-112. The earlier directory decision grants no current authority. |
| D-091 | Derive reports locally from existing records. Share only allowlisted counts and codes on request. |
| D-092 | Some cloud proxies hide deployment evidence. Preserve uncertainty and require the relevant explicit choices. Avoid trailing REST slashes. |
| D-093 | Keep manifest and module versions equal. Bump the version when a merge changes installed behavior so clients receive the update. |
| D-094 | Journal refused agent results and stop after three consecutive refusals. D-190 and D-191 define which refusals count. |
| D-095 | Release the lease on a recorded limit. A late result cannot silently reclaim ownership. |
| D-096 | Give the Planner a snapshot of the target commit, isolated from uncommitted project changes. |
| D-097 | Record the next actor and deadline of a wait so the owner can distinguish an outside dependency from a decision. |
| D-098 | Ask each executing run's owner about scheduled wake-ups. Manual operation remains available and consent expires as agreed. |
| D-099 | Wait for unfinished checks or outstanding external reviews. A pending result alone requires no owner intervention. |
| D-100 | Check remote results on the actual merge commit before declaring success. D-138 covers subsequent repairs. |
| D-101 | End elapsed time at completion. Later reads or archival do not add wait time. |
| D-102 | Distinguish missing merge permission from a failed technical gate so the owner can act on the right cause. |
| D-103 | Explain GitHub's blocked state only from observed evidence. An unexplained block still prevents a merge. |
| D-104 | Report the installed version and schema without reading a project. Preserve a pending wait when its deciding facts cannot be read. |
| D-105 | Keep author, icon and documentation, support and privacy links in `plugin.json`. Listing metadata grants no publication rights. |
| D-106 | Keep developer instructions in `.claude/CLAUDE.md` to satisfy directory validation. |
| D-107 | Commit LF text with Git content conversion disabled. Preserve package bytes across platforms. |
| D-108 | Historical version and schema transitions require compatibility checks. Finish or archive newer runs before rolling back to an incompatible reader. |
| D-109 | Keep descriptions of merge behavior, permissions and diagnostics consistent with the installed module. |
| D-110 | Disable repository hooks for work-tree creation, restoration and authenticated Git transport. Document the remaining execution paths. |
| D-111 | Describe the free multi-agent manager together with its permission and session limits. D-112 governs all publication decisions. |
| D-112 | Require fresh, explicit owner approval for each directory submission, upload, publication, release, tag and external announcement. Local preparation and testing remain allowed. |
| D-113 | A repeated start only reports the existing run or a conflict. It never continues it. |
| D-114 | Exclude developer instructions from the package and keep them outside the plugin root's top-level files. |
| D-115 | Choose local or branch storage anew for every task. Never inherit another task's permission. |
| D-116 | On failure remove only objects proven to belong to the failed operation. Protect a branch copy another process has adopted. |

## Models, limits and independent review

| ID | Decision |
| --- | --- |
| D-117 | Snapshot the model policy at start. Select permitted aliases per role, honor strict mode and restore preferred models only when eligible. Earlier runs keep their original behavior. |
| D-118 | Distinguish one model's limit from a shared or unknown limit. Skip only affected models when the scope is proven. |
| D-119 | Automatic retries require an eligible execution, a valid wake-up agreement, no pause or owner decision and remaining attempts. Native continuation of the same limited session has separate rules under R-MODEL-6. |
| D-120 | `StopFailure` and `SessionStart` record only relevant events for the holding session. Ignore subagents and teammates. Never grant permission, start work or store event text. |
| D-121 | Use closed settings with precedence from defaults through user, project and run options. Store settings outside repositories. Only the owner invokes `config`. |
| D-122 | Display preferences affect report detail, never which events the journal records. Treat model identity as reported, not verified. |
| D-123 | Never enable or spend paid usage credits or switch to paid API credentials. |
| D-124 | Route reviewers from the actual diff and risk. Prefer a different eligible model from the author's when policy allows. |
| D-125 | A sensitive round normally requires two independent passes on the same base and head. Preserve the first valid pass across interruptions. |
| D-126 | Default to four completed rounds, with expert analysis after two failed fixes and one final fix. Count a paired review as one round. |
| D-127 | Validate review settings and preserve the review policy a run started with across schema changes. |

## Remote changes and merge evidence

| ID | Decision |
| --- | --- |
| D-128 | Count all check runs, including duplicate names. Replace a result only with evidence of a rerun of that job. |
| D-129 | Derive expected workflows from their triggers. An uncertain trigger cannot justify ignoring a missing result. |
| D-130 | Re-read the target, head, checks and rules before writes. A moved base can invalidate a passing review. |
| D-131 | Check rights at write time. Renew an expired right only for its original run, repository and branch. |
| D-132 | Require a merge method allowed by the branch, repository and applicable owner choices. |
| D-133 | Closing a run invalidates pending authority even when its state revision did not change. Record earlier requests and send no new ones. |
| D-134 | Update a phase against a moved target under the run's bounded update policy. Recheck changed evidence and handle conflicts explicitly. |
| D-135 | Rewriting a published phase branch requires its own right and the expected remote head. Never rewrite an unrelated branch. |
| D-136 | Adopt outside commits automatically only on a safe descendant within phase scope. Unexpected or sensitive changes require an explicit decision on that head. |
| D-137 | Detect external merges throughout execution and on resumption. Verify identity and the last complete passing review before accepting one. |
| D-138 | Distinguish a rerun on the same merge commit from a repair on a successor. Verify ancestry and retain the original failure. |
| D-139 | Bound technical retries by cause, independently of model limits and review rounds. Resolve uncertain writes before retrying. |

## Planning and verification

| ID | Decision |
| --- | --- |
| D-140 | Recognize multilingual stage labels and criteria with explicit vocabularies. D-187 adds structural detection. |
| D-141 | Ask the owner to resolve ambiguous stage boundaries. D-182 extends confirmation to every supplied plan. |
| D-142 | Support auto, fixed and generated plans. Preserve supplied titles in fixed mode and reject an explicit fixed request without stages. |
| D-143 | Use an independent plan check by default. Route unresolved plan disputes to an Expert before implementation. |
| D-144 | Replan against a known revision with a reason and a full replacement. Require approval for material changes and invalidate affected evidence. |
| D-145 | Require evidence appropriate to changed files, including documents, translations and images. Treat unknown kinds as code. |
| D-146 | Preserve pre-schema-9 planning behavior on upgrade. Never invent earlier plan versions or retroactive checks. |
| D-147 | With a known reset, retry after the configured margin (default two minutes). Otherwise wait 30, 60, 90 and 130 minutes successively, then five hours per retry for up to seven days of extended waiting. Never promise a wake-up. |
| D-148 | Retain the older fixed retry rule for existing runs and explicit higher-priority fixed settings. |
| D-149 | A result resets the run's retry count. Reset a model's own wait only on appropriate evidence for that model. |
| D-150 | Compare parsed instants at full stored precision. The exact reset or expiry instant counts as reached. |
| D-151 | Renew the lease during long operations, including subprocess waits. Stop acting when ownership cannot be confirmed. |
| D-152 | Parse time inputs centrally, require an unambiguous zone, validate the supported years and store UTC. |
| D-153 | Replace a blocked reviewer with a fresh attempt in the same round. Preserve findings and any completed first pass. |
| D-154 | Apply validated Implementer renames and deletions as a single operation. Undo incomplete changes. |
| D-155 | Count the same defect from both reviewers once while retaining the evidence. |
| D-156 | Match expert decisions by defect, code and evidence. Reopening an unchanged dispute requires genuinely new evidence and remaining expert capacity. |
| D-157 | Respect configured expertise, effort, model independence and experiment limits. A grave finding needs two experts to dismiss it. |
| D-158 | Run only agreed checks in a disposable `bwrap` environment after proving isolation. Otherwise report that the experiment could not run. |

## Storage, installation and recovery

| ID | Decision |
| --- | --- |
| D-161 | Identify a lock holder by process, start time, machine and boot. Reclaim only proven stale locks and release only the matching token. |
| D-162 | Mark work-tree creation before starting it. Recover a complete tree or quarantine a proven partial tree without losing user work. |
| D-163 | Stage fallback files and backups together. Journal installation, upgrade and removal so interruptions can roll back. |
| D-164 | Normalize line endings and byte order marks only for recognized text files without NUL. Compare all other bytes exactly. |
| D-165 | Isolate demo, handover and acceptance from the user's saved settings for reproducible checks. |
| D-166 | Keep `doctor` read-only by default. Restrict repairs to known recoverable artifacts and never guess at missing state. |
| D-167 | Probe interpreter versions with isolated, bounded commands and report unavailable launchers or unfinished changes accurately. |
| D-168 | Treat history as an export. The authoritative state and journal remain under projects/. |
| D-169 | Write `report.json` last with checksums and a digest. Preserve files that cannot be verified as generated. |
| D-170 | Expire only completed inactive exports older than the configured retention, normally 90 days. Keep unfinished runs and original records. Never rewrite Git history. |
| D-171 | Upload history only for eligible branch stores. Public history requires its own explicit permission. |
| D-172 | On cancellation stop the process tree and preserve the recovery evidence needed for interrupted work. |
| D-173 | Build the final table from stored evidence, including checks, reviews, confirmed commits, links and remaining work. |
| D-174 | Distinguish stops, pauses, failures, blocks and abandonment. Use the recorded next actor consistently across views. |
| D-175 | Display times in the run's time zone. Keep stored timestamps and file dates in UTC. |
| D-176 | Inspect both raw and normalized text for credentials, including hidden characters and escape sequences. |
| D-179 | Retry a hook's limit record under contention within a bounded time and the same lease. Keep an unresolved owner decision visible ahead of the limit. |
| D-180 | Identify incomplete records and missing journal coverage. Never infer a successful operation or a zero count from absent evidence. |
| D-181 | Apply the credential rules to structured tokens and disguised values before persistence. Reject sensitive verbatim inputs and mask diagnostic text. |
| D-182 | Show every supplied stage, criterion and unclassified line together. Act only on the confirmed interpretation and require the plan to match. |
| D-183 | Establish enough history before deciding ancestry or rewriting a phase in a shallow clone. Stop before side effects if the answer remains uncertain. |
| D-184 | Fence writes and requests by revision and lease generation under the store lock. Persist a takeover first and reconcile earlier in-flight requests before repeating one. |
| D-185 | Count every byte written and replace the old file only after a complete write. Preserve the previous contents on failure. |
| D-186 | Stop when a damaged journal, missing run list or older state prevents proof of consistency. Report the affected records without guessing a repair. |
| D-187 | Use repeated structure to detect possible plans even with unfamiliar labels. Show ambiguous material for confirmation. |
| D-188 | Failure to remove a released lock does not undo a completed save. Protect any successor's lock. |
| D-189 | Keep bounded diagnostic snapshots outside the project. Never include paths, session identifiers or event text. Their absence or failure cannot control recovery. |
| D-190 | Check lease validity inside the lock before writing a hook note. Journal the stored expiry. Count refused results from the journal alone and report busy stores explicitly. |
| D-191 | Bind each hook to the original run, session and generation across rereads and retries. A lost lease yields lost even if the same session returns. A same-generation save keeps the event eligible. Record `lease_taken` once with its stored expiry and count rejections against the latest saved revision. |
