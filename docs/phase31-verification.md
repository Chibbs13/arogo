# Phase 3.1 verification

Implemented and verified locally on 2026-12-20, extending `1f4828c` on `main`.

## Behavior and boundaries

The warm Phase 3 interface is retained, with only the wordmark in the sidebar,
slightly larger desktop text/robots, a modestly wider thread and stronger character
colors/silhouettes/expressions. Original agent IDs, names and conversations persist.
Naming guidance encourages memorable names only when the user has not supplied one;
catalog guidance reaches existing masters without overwriting their profiles.

One optional Vosk dictation path records after permission, caps capture at 60 seconds
and 2 MiB, releases microphone resources on stop/cancel/switch/page hide, and adds
recognized text to an editable draft. It never automatically sends a transcript.
Audio stays in memory and never enters the database or an application log. Cancelled
transcription results are discarded even if bounded native processing has started.

Device voices are filtered by `localService === true` at enumeration and again at
playback. Unavailable saved voices never fall back to remote voices. Per-agent
preferences persist in the existing SQLite database through migration 003. Preview,
replay, stop and optional reading of newly completed sends share one synthesis path.
Switching agents or beginning dictation stops speech. Loading history does not read
it aloud. No voice choice disables automatic reading. The existing engine, provider
execution, approval policy, paid-inference prohibition and loopback origin checks
are preserved. No Phase 4 capability was added.

## Native browser and offline evaluation

The actual Windows Edge 159.0.4402.72 browser was probed before choosing a recognizer.
`SpeechRecognition`/`webkitSpeechRecognition` exposed both `processLocally` and
`available`. The explicit query `available({langs:['en-US'], processLocally:true})`
returned **unavailable**. No recognition session was started and no remote service
was used. This result indicates no suitable local language pack is available to
download, per [MDN's availability documentation](https://developer.mozilla.org/en-US/docs/Web/API/Web_Speech_API/Using_the_Web_Speech_API#checking_availability_and_installing_language_packs).

Vosk 0.3.45 imported successfully in native Windows Python 3.12.10. The operator
installed its Windows dependency and downloaded/extracted the official small English
model. The 41,205,931-byte model archive's observed SHA-256 was
`30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498`.
The application always supplies an explicit model directory and never invokes
Vosk's language/name downloader. The actual model loaded and decoded a generated
silence WAV while `socket.socket.connect` raised on every attempt. It returned the
expected `speech_empty` result without opening a network connection. This checks
real native model loading/decoding, not meaningful spoken transcription accuracy.

Edge enumerated three installed voices marked local: Microsoft David, Mark and
Zira. Browser-offline enumeration retained those local flags. A real preview in the
restricted automated process returned `synthesis-failed`; Windows SAPI also returned
access denied in that environment. These attempts are recorded as failures, not
speaker passes. Synthesis uses only the browser's documented local-service voices;
see [MDN's localService contract](https://developer.mozilla.org/en-US/docs/Web/API/SpeechSynthesisVoice/localService).

**Physical hardware acceptance was confirmed by the user in normal Windows Edge.**
The user opened an isolated application instance at `127.0.0.1:8091`, was asked to
record/stop/edit, cancel another recording, preview/change a voice and reload, then
reported: “Both transcription and audible playback work.” This is user-reported
microphone/speaker verification, distinct from synthetic automated checks. No private
recording or transcript was included in source or publication candidates. A physical
hardware check with Windows networking disabled was not performed.

Capability/preview probes and isolated state are ignored under `.local/phase31`.
The isolated manual verification server was stopped after the user's confirmation.
No paid speech API or agent-model call was used for voice processing.

## Automated checks

Routine Python tests remain offline, use temporary databases and stub speech decoding.
The new browser tests use a real synthetic MediaStream, MediaRecorder, WAV conversion,
API and database with a deterministic decoder; device synthesis is mocked. These
tests establish control flow and privacy/lifecycle behavior, not speech accuracy
or audible output.

| Check | Actual result |
| --- | --- |
| Complete Python suite, native Windows Python 3.12 | 148 passed |
| Complete Python suite, WSL Python 3.14 | 148 passed |
| Ruff lint and format checks, Windows and Linux | Passed |
| TypeScript and ESLint (`npm run check`) | Passed |
| Vite production build with runtime license notices | Passed |
| Complete native Windows Edge browser suite | 14 passed |
| Complete Linux Chromium browser suite | 14 passed |
| Loopback HTTP smoke script, Windows and Linux | Passed |
| Wheel build, isolated installation and voice API/static smoke | Passed |
| `git diff --check` | Passed |

The Python baseline's 134 tests are preserved, with 14 new speech/preferences/naming
cases. The old migration assertion now expects schema version 3; it still verifies
the same original profile and history. The six Phase 3 browser tests are preserved
and eight focused voice cases added. The original four Windows/Linux Python CI jobs
and frontend job remain; `npm test` automatically includes the voice cases. CI does
not download Vosk models or use paid inference. Screenshots for this phase are included
in the existing browser-evidence artifact upload.

Focused coverage includes malformed/stereo/wrong-rate/truncated/empty/oversized or
over-duration WAV rejection before decoding; missing/busy/failed/empty speech;
explicit-path model caching and deadline checks; no audio persistence; cross-origin
rejection; strict preferences, missing agents, restart isolation and migration safety;
editable transcription without automatic submission; cancellation during capture and
upload; recording limit; late permission grant cleanup; page-hide cleanup; denied,
missing and busy microphones; local-only selection, preview, replay, stop, automatic
new-reply reading, voice persistence and no historical playback on reload/switch.

Commands used native `.local/windows-check/Scripts/python.exe` and WSL
`.venv/bin/python` for Python. From `frontend`, checks/build used WSL Node 22.22.1;
Windows browser tests used Node 22.24.0 with the installed Edge:

```powershell
$env:AROGO_PYTHON = 'C:/Users/Cman6/Arogo/.local/windows-check/Scripts/python.exe'
& 'C:/Program Files/nodejs/node.exe' node_modules/@playwright/test/cli.js test
```

Linux browser runs used the existing process-scoped extracted browser libraries:

```sh
cd frontend
LD_LIBRARY_PATH=/mnt/c/Users/Cman6/Arogo/.local/browser-libs/root/usr/lib/x86_64-linux-gnu \
AROGO_PYTHON=/mnt/c/Users/Cman6/Arogo/.venv/bin/python npm test
```

A native Windows production build with a freshly installed Windows node_modules
was not run. Packaged migration 003, optional `voice` metadata, served UI and persisted
voice preferences were verified from an isolated wheel installation.

## Review and limitations

Early checks found a test-double redefinition issue and duplicate track cleanup;
the final recorder releases each stream once and clears recorder handlers/references.
The asynchronous persisted checkbox is tested by clicking and waiting for the backend
confirmation, rather than requiring immediate optimistic state. Initial lint findings
were fixed. Passing results above refer to the verified implementation, not those
failed attempts.

Rendered light/dark chat, recording and transcription-review screenshots were inspected
under `.local/phase31/screenshots`. They are generated evidence, excluded from Git.
Development models, WAV files, databases, environments and probes are also excluded.

The small English model can misrecognize names and has roughly 300 MB runtime memory
requirements. Other languages require an explicitly installed matching Vosk model.
Real native decoding was exercised on Windows x64/Python 3.12; Linux behavior tests
use deterministic decoding. Native decoding's 30-second limit is cooperative between
chunks and cannot forcibly interrupt a native call. Voice availability depends on
installed device voices; combinations can repeat. Playback is capped at 6,000
characters/two minutes and may require a browser interaction. No cloud fallback,
voice cloning, audio storage, streaming transcription or model inference for speech
was introduced.

The existing destination is `https://github.com/Chibbs13/arogo.git`. GitHub account
and Actions queries were blocked by sandbox networking. The workspace makes `.git`
read-only: scoped staging failed with `Unable to create '.git/index.lock': Permission
denied`. Nothing was staged or committed; publication requires the supplied normal
PowerShell fallback. No successful push or new GitHub Actions result is claimed.
Baseline HEAD remains `1f4828c`.
