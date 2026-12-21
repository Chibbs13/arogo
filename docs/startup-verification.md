# Normal Windows startup verification

Verified on 2026-12-20, extending `541e4a1`.

## Root cause and diagnostics

The old port 8000 process was still running a pre-voice backend. Its actual OpenAPI
routes lacked `/speech`, `/speech/transcriptions` and the voice-preference endpoint.
`GET /health` succeeded, but `GET /speech` returned HTTP 404 `{"detail":"Not Found"}`.
The updated frontend converted that missing endpoint into its generic request error
and unavailable-dictation fallback. Ollama was healthy with `qwen3:4b` installed;
the normal database had no failed conversation runs. This was not evidence of a
failed model request or a missing Vosk installation.

The normal database was schema 2, with three agents and six messages. Acceptance
on port 8091 had used a separate schema-3 database and explicitly set the Vosk
model directory. The generic normal command did not set that directory, and Arogo
does not automatically load `.env` files. The existing native Windows Python
environment already had working Vosk and required no reinstallation.

## Correction

`scripts/start-windows.cmd` invokes the existing application CLI with explicit,
process-local configuration for the native Windows Python environment, downloaded
Vosk model, installed local Ollama model, port 8000 and persistent `data/arogo.sqlite3`.
Paths resolve from the launcher location, independently of the caller's directory.
It does not download, install, replace a database or merge acceptance-test data.
No engine, provider or frontend source changes were needed.

The sandbox could not stop the old externally launched process; the operator stopped
its console with Ctrl+C. The corrected command then started successfully from a
different working directory, using the existing normal database:

```powershell
.\scripts\start-windows.cmd
```

## Actual verification

- A consistent SQLite backup and pre-existing row fingerprints were saved under
  ignored `.local/startup-fix` before restart. All pre-existing agents, messages,
  runs, proposals and voice-preference rows remained unchanged after normal startup.
  The existing migration added schema 3; the database was not replaced.
- On port 8000, `/health` reports local inference enabled with no provider error,
  and `/speech` returns HTTP 200 with `transcription.available=true`.
- A real Vosk decode through the normal transcription endpoint correctly returned
  `speech_empty` for a generated silence WAV. This deliberate HTTP 422 validates
  model loading and format handling, not spoken-word accuracy; it adds no messages.
- Native Windows Edge loaded the normal interface, found three local device voices,
  saved a voice preference, and completed all application requests with HTTP 200.
  No JavaScript errors were observed. No private conversation screenshots were taken.
- The operator then confirmed: **“Both transcription and voice playback work on
  port 8000.”** This is physical microphone/speaker acceptance of the normal launch,
  distinct from automated browser/API checks.
- Complete native Windows regression suite: **148 passed in 3.17s**. Ruff lint and
  format checks passed. Existing backend and frontend behavior was unchanged.

No dependency reinstall, model download or paid inference was performed. Playback
still uses only installed voices marked local; existing No voice/automatic-reading
preferences are respected. The normal application was left running on port 8000.
Runtime state, model files, backups and diagnostics remain excluded from Git.

Publication is blocked in this sandbox: Git cannot create `.git/index.lock`, and
the GitHub account query is denied network access. No changes were staged or
committed. HEAD remains `541e4a1`; new GitHub CI is unverified.
