# CLAUDE.md (server)

Python FastAPI server for the OEDISI frontend app. Two groups of REST endpoints:

1. **Template CRUD** — file-backed storage, contract with the Vue frontend at `../src/lib/api.ts`.
2. **Simulation runs** — accept a `WiringDiagram` JSON, build an oedisi runner config in-process, launch a HELICS simulation subprocess, report status.

Implementation lives in `main.py`, except the result-quantity resolution in
`output_annotations.py` — that module depends only on oedisi models and pydantic
so it could be upstreamed to oedisi proper; keep app-specific glue out of it.

## Setup

External binary: `helics` must be on `PATH` for the run step.

The frontend (`../src/lib/api.ts`) expects `http://localhost:3001/api` by default, overridable via `VITE_API_URL`. **Keep the `/api` prefix on all routes** or the frontend breaks. CORS allows `http://localhost:5173` (Vite dev server).

## Environment variables

All optional; the defaults give a working single-user local server.

| Variable            | Default        | Effect |
|---------------------|----------------|--------|
| `OEDISI_MULTI_USER` | unset (off)    | Unset → single-user: every request resolves to `DEFAULT_USER` (`"dev"`) and `X-Remote-User` is ignored. Set (any non-empty value) → per-user: the user comes from the nginx-injected `X-Remote-User` header, and requests without a valid one fail closed (401/400). The backend trusts the header **only because it binds localhost** — nginx must sit in front. Data is namespaced per user under `runs/<user>/` and `templates/<user>/`. |
| `OEDISI_COMPONENTS` | unset          | Root directory substituted for `${OEDISI_COMPONENTS}` in `components.json`. If that token appears and the var is unset, startup fails fast with a clear message. |
| `OEDISI_MAX_TIME`   | `7200` (2h)    | Per-run watchdog, in **seconds**. A run that outlives the cap is tree-killed and recorded as `failed` (exit `-9`). `≤ 0` or unparseable disables it (waits forever). In-process only — a server restart drops the timer and the run becomes `"unknown"`. |

## Template storage

- Files live at `../data/templates/<user>/{id}.json` (relative to this folder; see `OEDISI_MULTI_USER`).
- `id` must match `^[a-zA-Z0-9_-]+$`. Reject with 400 otherwise.
- Schema (`../src/lib/flowTypes.ts` → `TemplateData`): `{ id, name, description, nodes[], edges[], createdAt }` — all required.
- Saves are **atomic**: write to a temp file then `os.replace`. Don't regress this — partial writes on crash would corrupt user templates.
- `GET /api/templates` returns the list sorted by `createdAt` descending.
- POST auto-assigns `id` (millisecond timestamp string) and `createdAt` if missing.
- POST takes an optional `original_template_id` query param (the template the designer loaded). If that template has a notebook at `runs/<user>/_notebooks/<id>/`, it's copied to the new id. The frontend always POSTs a fresh id, so without this, copies lose their notebook.
- PUT preserves the original `createdAt` if the template already exists on disk.

## oedisi integration

### Build step — in-process

`load_component_descriptions()` and `build_runner()` in `main.py` reproduce what the oedisi CLI's `build` command does (reference: `~/Programming/oedisi/src/oedisi/tools/cli_tools.py` `build()` and `_get_basic_component()`). They use `basic_component` + `generate_runner_config` from `oedisi.componentframework` directly — no subprocess.

**`components.json`** lives next to `main.py`. Hand-maintained — adding a new component type means editing it. Paths inside use `~` and are expanded with `os.path.expanduser`.

### Run step — subprocess (unavoidable)

Even the oedisi CLI shells out here; there is no in-process run path. We invoke:

```
helics run --path=<build_dir>/system_runner.json
```

with `cwd=build_dir` so any relative output paths in component configs resolve under the per-run build dir. HELICS writes per-component logs to `{build_dir}/{component_name}.log` automatically — those files are the source of truth for run output.

### Run tracking

- `runs: dict[str, RunRecord]` at module scope in `main.py`. Populated on boot from `runs/<user>/*/run.json` (`_restore_runs`) and by `start_run`.
- `RunRecord` holds identity + status: `pid`, `started_at`, `template_id`, `run_dir`, `name`, `status`, optional `exit_code`, `ended_at`. No `Popen`/`Process` handle — the running subprocess is owned by the asyncio watcher task, not the record.
- Launch uses `asyncio.create_subprocess_exec`. `start_run` is `async def` and spawns `_watch_proc` via `asyncio.create_task`; the task is kept in a module-level `_watcher_tasks` set (with `add_done_callback` cleanup) so asyncio doesn't GC it.
- `_watch_proc` is the **sole writer** of `exit_code`/`ended_at`/terminal `status`. `_serialize_run` only reads, so no lock is needed.
- **Status is pre-computed**, not derived on read. `_serialize_run` returns `record.status` directly; it never re-checks the process.
- Kill via `_tree_kill(pid)` — `psutil.Process(pid).children(recursive=True)` + each child's `.kill()`, then the parent. Needed because `helics run` spawns a broker plus one federate per component; signalling only the parent orphans the broker, which lingers holding its port.
- `kill_run` only tree-kills when `status == "running"`. For `"unknown"` runs (see persistence below), the pid is from a previous boot and may have been reassigned by the OS — we don't touch it.
- `template_id` is an optional weak reference provided by the caller on run start. The source template may later be edited or deleted — treat as informational only.

### Run persistence (across server restart)

- `runs/<user>/<run_id>/run.json` is written at start (`pid`, `started_at`, `template_id`, `name`) and updated by `_watch_proc` on completion (`exit_code`, `ended_at`). Atomic via `_atomic_write_json`.
- On boot, `_restore_runs` scans `runs/*/*/run.json` and rebuilds the dict:
  - `exit_code` present → restore as `"done"` (exit 0) or `"failed"` (non-zero).
  - No `exit_code` → restore as `"unknown"`. The server was down when the subprocess may or may not have finished; the user can read the logs to confirm.
- **We deliberately do not reattach to live PIDs.** Windows reuses PIDs aggressively and validating identity via `create_time` is more complexity than this tool needs. Runs in-flight at the moment of a server restart become `"unknown"` even if they're still alive — the helics subprocess finishes on its own; we just don't capture the exit code.

### Per-run filesystem layout

```
runs/<user>/<run_id>/run.json                     # persistence record — see "Run persistence" above
runs/<user>/<run_id>/wiring.json                  # submitted WiringDiagram (snapshot of what ran)
runs/<user>/<run_id>/build/system_runner.json     # oedisi build output (post-transform)
runs/<user>/<run_id>/build/outputs_list.json      # per-Recorder physical-quantity annotations (see output_annotations.py)
runs/<user>/<run_id>/build/<component_name>.log   # HELICS writes these
```

`outputs_list.json` maps component name → output filename → resolved quantity
(`OutputsList` model). It's written by `build_runner`; `list_results` reads it to
attach a `quantity` field to each dataset (`null` = unknown → never unit-convert),
computing on the fly for runs built before the artifact existed.

`wiring.json` is the authoritative record of what was actually run, independent of whether the originating template still exists. Written after the oedisi build succeeds.

Run IDs are `uuid.uuid4().hex`. The `runs/` directory is gitignored.

### Path validation

All `{run_id}` path parameters are typed as `RunId = Annotated[str, PathParam(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]` so FastAPI rejects traversal attempts (`..`, `/`, `\`) with a 422 before the handler runs. The pattern is deliberately looser than a strict UUID-hex match so hand-dropped directories under `runs/` still work — keep it in sync with whatever naming you allow there.

## API

The frontend specifically reads `success` and `id` from the template POST response — keep that shape.

The runs POST request body is validated as `AppWiringDiagram` — a subclass of oedisi's `WiringDiagram` with `extra="allow"` so frontend-only fields (`description`, `createdAt`, `shared_helics_config`, …) are preserved when the diagram is snapshotted to `wiring.json`. Component-level extras still get stripped because each Component validates against oedisi's Component schema. `template_id` is an optional query parameter — keeps the request body as "what to run" and `template_id` as attribution metadata.

## Out of scope (non-goals for now)

- Real-time log streaming (SSE/websockets). The status page polls.
- Reattaching to live PIDs across server restart (see "Run persistence" for rationale).
- Rate limiting. (Multi-user auth *is* supported via `OEDISI_MULTI_USER` + nginx — see "Environment variables".)
- Concurrent runs. oedisi/HELICS hosts one simulation at a time (the ZMQ broker binds a fixed port pair), so `start_run` rejects with 409 if one is already running. `_assert_no_run_in_progress` guards on both an in-process `"running"` record (catches rapid double-submit) and the broker ports 23404/23405 being bound (catches external or `"unknown"`-across-restart brokers).

## Working style

This file exists for fresh Claude sessions working on the server. The repo-root `CLAUDE.md` contains tutor-mode guidelines for the Vue frontend; those do **not** apply here. Frontend edits (Vue, TS, Tailwind, router) still belong in the repo root under the teaching rules — if a task crosses the boundary, delegate or escalate.
