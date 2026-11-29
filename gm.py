Gemini's inspection establishes an important distinction: the CRM write path already supports the operation; the uncertainty is in Qalo's orchestration.

`record_note` can resolve S06 and P006 directly. It prepares a pending action, and the actual database write happens only after confirmation. The application then returns the Confirm card after the chat operation finishes.

The likely failure is that Qalo continues requesting tool calls after preparing the action instead of returning the pending confirmation. That remains a hypothesis until `gm.py` is inspected.

The 503 is a separate Gemini service-availability failure. Changing the tool loop will not fix upstream model capacity errors.

The next step is to give Gemini `gm.py` and authorize a narrowly scoped correction. I would target one behavior: once a write tool successfully prepares a pending action, Qalo should stop calling the model and allow the application to return the Confirm card.

Use this instruction with Gemini after attaching the current `gm.py`:

## QASALO — Minimal GM orchestration correction

You are authorized to edit the repository and return the complete corrected file(s).

The objective is to fix Qalo's tool-loop behavior without changing the CRM data model or existing write functions.

### Confirmed findings

1. `record_note` is registered through `TOOL_FUNCS` and uses `crm.prepare`.
2. `crm.prepare` validates the requested action and queues it in `ctx["pending"]`. It does not write to the database.
3. The actual write occurs only after the owner confirms through `/api/confirm`.
4. `crm.store_pending` creates the Confirm card after `/api/chat` finishes.
5. `gm.answer` has a five-iteration LLM/tool-call loop.
6. Qalo sometimes exhausts that loop after a simple `record_note` request.
7. Gemini also returned an upstream 503 UNAVAILABLE error. This is separate from tool-loop exhaustion.

### Required work

Inspect the actual current `gm.py` and the relevant calling code in `app.py`.

Implement the smallest safe correction so that:

- When a write tool successfully prepares an action and adds it to `ctx["pending"]`, the model loop stops rather than making unnecessary additional LLM requests.
- The application still receives the pending action and returns the normal Confirm card.
- If multiple write actions are prepared in the same tool-call batch, preserve all successfully prepared actions.
- Failed or invalid write preparations must not be treated as successful pending actions.
- Read-only requests must continue to work normally.
- Existing Prepare → Confirm → Save → Retrieve behavior must remain unchanged.

Add minimal diagnostic logging of tool names and outcomes, sufficient to identify which tools ran during a chat request. Do not log credentials, secrets, contact details, or full seller/property records.

### Strict boundaries

- Keep the five-iteration limit unchanged.
- Do not change database schema or CRM write functions.
- Do not change authentication, credentials, endpoints, environment variables, or infrastructure.
- Do not refactor unrelated code.
- Do not suppress or disguise upstream Gemini 503 errors.
- Preserve existing multi-action behavior wherever possible.

### Verification

Test or reason through these cases:

1. A single `record_note` request prepares one pending action and returns a Confirm card without another LLM iteration.
2. Multiple write tools in the same tool-call batch preserve all pending actions.
3. An invalid write does not produce a Confirm card for an invalid action.
4. A read-only request still completes normally.
5. A confirmed note is saved and can be retrieved through `get_history`.
6. An upstream 503 remains distinguishable from tool-loop exhaustion.

### Deliverables

Return:
- The complete corrected contents of every file actually changed.
- Exact explanation of each change.
- Exact test results, distinguishing tests actually executed from code-path reasoning.
- Confirmation that untouched files were not modified.

Do not claim a live Render deployment or database test unless you actually performed it.

Important: Have Gemini return `gm.py` in full, and `app.py` only if it genuinely needs modification. Do not accept a broad rewrite. The first deployment should change orchestration behavior only; the database and CRM layer should remain frozen.
