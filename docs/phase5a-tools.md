# General-purpose tools and operator access

The existing launch command is unchanged. Enter the console's local operator code
when opening the app. Sessions are held in server memory and an HttpOnly,
SameSite=Strict browser cookie for at most 12 hours. Mutations also require a
session CSRF token. Restart/logout invalidates sessions, not application data.
An optional 32–256 character `AROGO_OPERATOR_TOKEN` can be supplied through a
protected process environment. It is never sent to models or tools. A code is not
needed for the static unlock page or the minimal unauthenticated health response.
This protects browser/API access; it does not isolate Arogo from a malicious
program already running with the operator's OS privileges.

Use **About → Capabilities and integrations** to inspect the catalog, exact schemas,
versions, effects, limits and scopes. Approve a resource first, then request an
agent capability proposal. Review its full normalized configuration, justification,
scope digests, model and limits in the conversation. Approval grants exactly that
profile. Arogo can also propose capabilities through conversation; it cannot approve
them. Existing identities, history, model selections and voice preferences remain.

Each resource and tool definition has a digest. Changing a server schema, allow-list,
workspace identity or definition requires a new exact grant. Revocation is immediate
at admission and checked again after asynchronous boundaries; API revocation also
cancels affected active runs. Already-dispatched external effects cannot be undone.
Resource revocation affects all agents assigned that resource. Tool revocation
affects only the selected agent. A stale grant can be revoked even if its tool is
currently unavailable.

## Native tools

| Tools | Authority and bounds |
| --- | --- |
| `file_list`, `file_search`, `file_read` | Approved directory only. Literal searches, bounded scans and character pagination. Full UTF-8 files up to 256 KiB; excerpts up to 16,384 characters. |
| `file_create`, `file_edit` | Separate writable directory approval. Create refuses overwrite. Edits require an exact single text match and the returned SHA-256. Atomic per-file publication and read-back verification. |
| `memory_put`, `memory_get`, `memory_search` | Own-agent SQLite knowledge, FTS5 literal word search, source and host-recorded run ID. Revision checks prevent accidental overwrites. Sources are agent-supplied provenance, not independently verified claims. |
| `execution_run`, `execution_status`, `execution_output` | Verified kernel isolation only. Python and terminal share one backend. Status/output are private to the initiating agent; the authenticated operator can inspect or stop runs. |
| `http_request` | Separately approved HTTPS origin, path boundary and method. Explicit permission to send data; no ambient cookies, proxies, authentication headers or private-network access. |

Filesystem operations deny parent/absolute paths, alternate streams, ambiguous
Windows names, reparse points/symlinks, multiply linked files and known credential,
repository metadata and runtime database paths. POSIX operations use directory
descriptors; Windows locks ancestor directory handles against junction replacement.
Unavailable handle permissions fail closed. File digests detect optimistic conflicts;
this is not a lock against a malicious same-user editor. Multiple artifact files are
published individually, not as one multi-file transaction. Uncertain partial writes
must be inspected, never automatically replayed.

Choose a separate working directory outside the running application, its Python
installations/configuration and its database. Tools must not replace host code or
runtime libraries to escape execution isolation.
No tool grant is inherited by a new specialist. Workspace root identity is pinned.
Search excludes protected files and limits scans to 2,000 entries/4 MiB/one second.
Knowledge entries are limited to 16,384 characters and searches return small pages.

## Secure execution

The application verifies isolation automatically at every start, in the background.
Execution is unavailable while that check runs and whenever it fails; after fixing
the environment, **Recheck secure execution** retries it. Linux/WSL requires an already installed recent `bubblewrap`,
a working systemd user manager, unprivileged user namespaces and cgroup v2 CPU,
memory and process controllers. The probe checks the actual limits before enabling
tools. The application never installs this infrastructure itself.

Windows uses the same backend through the operator's default WSL distribution; there
is no native unrestricted shell fallback. Native macOS execution is unavailable.
Missing dependencies, blocked WSL or unsupported kernels leave ordinary chat and
other tools usable. Execution is not a command-filter sandbox.

The process receives only credential-filtered staged input (500 entries/8 MiB),
read-only system binaries/libraries, isolated PID/mount/user/network namespaces,
no capabilities and no new privileges. The kernel enforces 256 MiB aggregate memory
with no swap, 64 processes, one CPU core and at most 30 seconds per execution.
Offline toolchains are available read-only: python3 with pytest, and node (with
`/usr/share/nodejs`, so `node --test` works). There is no package installation. `/work` and `/tmp`
are separate 16 MiB tmpfs mounts; all writes remain in memory, with no writable host
bind. Two executions can run concurrently. The network namespace has no host route.

Combined program output is limited to 64 KiB. Output is available after completion,
not streamed. When the program succeeds, every regular file it created or changed
(up to 100 files, 256 KiB each, 2 MiB in all) is published to the workspace;
nothing is published after a failure, a limit or cancellation. Links and special
files are skipped and deletions are not applied; both are reported. Caches
(`__pycache__`, `.pytest_cache`) are not published. The export is untrusted, even
though the runner is supplied by Arogo: the host revalidates every path and size,
creates missing folders one checked component at a time, and writes nothing if any
file changed in the workspace during the run (`file_conflict`). Cancellation stops
the entire cgroup, including descendants. A runtime limit remains if the application crashes. Restart marks
unfinished executions/side effects uncertain and never repeats them.

## HTTP scopes

The UI approves GET access to an exact HTTPS origin. The authenticated
`POST /tool-resources/http` also accepts an exact `path_prefix` and explicit methods
from GET/HEAD/POST/PUT/PATCH/DELETE, with `approve:true` and `share_data:true`.
It does not accept credentials. Resource changes use `expected_digest` to prevent
overwriting a configuration that changed since review.

Every DNS answer must be public, including on redirects. Connections pin a checked
IP while retaining the original TLS hostname/certificate checks. Redirects are
GET-only, at most three, and reauthorize origin/path/method and DNS at each hop.
Only uncompressed text/JSON up to 256 KiB is accepted. HTML scripts/styles are
discarded, not executed. Returned content is untrusted data and cannot grant
authority. Response failures after dispatch conservatively retain uncertain effects.
There is no browser rendering, search subscription, proxy or automatic retry.

## MCP services

The official Python SDK is pinned to `mcp==2.4.0`; `jsonschema==4.26.0` validates
approved argument and result contracts. Only explicitly approved, already installed
absolute local stdio commands run. No `npx`, `uvx` or package installation occurs.
The SDK owns protocol negotiation and lifecycle; a bounded byte relay caps input
before JSON parsing. Discovery is capped at four pages/128 tools. Raw results are
limited to 16 KiB; returned text is at most 3,000 characters with a truncation flag.
No sampling, credential elicitation or remote HTTP transport is enabled.
Connections/processes are scoped to each discovery/invocation and closed afterward;
transient server session state is not preserved between calls. Stateful browser
workflows have not been implemented or verified.

An MCP host process is **trusted operator-installed software**, not an isolated
agent computation. Approval explicitly acknowledges host process trust and sending
tool arguments. A temporary home/cwd and scrubbed environment avoid automatically
forwarding credentials, but cannot confine that program's OS access. Approve only
reviewed executables, arguments and tool policies. Do not put credentials in command
arguments or approved server configuration. Dedicated credentialed integrations
require additional review; they are not provisioned in this phase.

Inspect discovery and explicitly allow-list tools, classify effects/idempotency,
and optionally constrain exact string arguments by JSON pointer. Namespaced tool
IDs bind one server; models see the server's original argument schema rather than
an extra wrapper. Read advisory annotations never create permissions. Every call
rediscovers and verifies the pinned definition before invoking. Complex regex,
recursive/dynamic/external-reference schemas fail closed; bounded local `$defs`
are expanded without network resolution. Changed definitions invalidate grants.

The separately approved demonstration uses **mcp-server-time==2026.12.18**, exact
tool `get_current_time`, with `/timezone` restricted to `UTC`. This reference server
is installed only in verification environments; it is not auto-installed with Arogo.

Evaluated official integrations:

- [Microsoft Playwright MCP](https://github.com/microsoft/playwright-mcp): useful
  browser automation, but a host browser can reach local services and personal
  profiles. Require a dedicated profile and separately reviewed browser/network
  policy before approval. Not installed or demonstrated here.
- [GitHub MCP](https://github.com/github/github-mcp-server): official toolsets and
  read-only modes are relevant, but repository-scoped credentials and destination
  constraints need an explicit operator credential boundary. No token was provisioned
  and no GitHub integration permissions were silently granted.
- [Reference Fetch and Time](https://github.com/modelcontextprotocol/servers): Fetch
  overlaps native HTTPS retrieval, whose network guard is enforced inside Arogo.
  A generic host Fetch server would bypass that guard, so none is enabled. Time is
  the credential-free reference integration actually demonstrated.
- [Official Python SDK](https://github.com/modelcontextprotocol/python-sdk): reused
  rather than implementing a second protocol client or execution gateway.

## Verification commands

Routine tests use mocked inference and transports and consume no paid inference:

```sh
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python scripts/smoke_api.py
```

On a prepared Linux/WSL system, opt into actual kernel checks:

```sh
AROGO_TEST_ISOLATION=1 python -m pytest tests/test_execution.py -q
```

With the separately approved pinned Time server installed, opt into the real stdio
check using `AROGO_TEST_MCP=1` and `tests/test_mcp_tools.py`. The local model benchmark
uses only disposable SQLite/workspace data and an explicitly selected installed
model; never point it at the normal database:

```powershell
$toolCheckPython = '.\.local\windows-check\Scripts\python.exe'
$toolCheckArgs = @(
    '--model'
    'qwen3:4b'
    '--report'
    '.local\phase5a\live-windows.json'
)
& $toolCheckPython -u scripts\benchmark_tools.py @toolCheckArgs
```

The benchmark launches the ordinary application factory on a separate loopback
port, using disposable state. It approves exact fixture scopes through the operator
API and sends chat through the same engine/gateway as the application. The report
path is required; existing reports are refused to preserve evidence. Reports save
after each task and include actual outcomes, full receipts/usage, exact approvals,
independent file observations, time and failures. It never retries a failed task
or converts a model's claimed success into filesystem/test evidence. `--only` selects
remaining checks without repeating verified tasks; see the phase verification report
for paste-safe PowerShell argument arrays and actual failed as well as passed results.
