# WhatsApp voice-note integration — 19 November 2026

## Follow-up: no response and bridge status 400

The user's running bridge had the example `PASTE_TENANT_ID_FROM_DASHBOARD` pinned as
an extra business. Read-only checks confirmed that automatic discovery works and
returns one real business; its stored state was ready with agent/auto-replies enabled.
The placeholder explains the status endpoint's invalid-tenant 400, but does not yet
establish the cause of the missing voice reply. Removed the known placeholder from
the private local bridge configuration, preserving the discovery key and credentials.
The example now leaves single-business fields empty; malformed configured IDs fail
at startup rather than repeatedly posting invalid status requests.

Voice logs now show download, transcription, business reply, speech generation and
send stages, including HTTP status on failed backend requests. They omit audio,
transcripts, tokens and provider error details. Restart the bridge to load the fix and
send a voice note from a different WhatsApp account: the linked account's own messages
are intentionally skipped. Missing live replies remain under investigation until the
new stage logs are available. No actual messages were sent or Atlas records edited
by the agent. Fresh follow-up checks: syntax passed and **29/29 bridge tests passed**.
Backend results below belong to the preceding integration run, not a new backend run.

Incoming WhatsApp voice notes now use the existing business assistant: download and
decrypt audio with the existing Baileys connection, transcribe through FastAPI using
Groq Whisper, pass the transcript through the existing tenant agent, and send its
answer as an OGG/Opus push-to-talk message. Regular text, catalog/RAG, orders, customer
confirmation, handoff, receipts, pairing and outbound queues retain their existing paths.
This implements voice notes, not live WhatsApp calls.

## Archive review and scope

Reviewed the supplied `whatsapp.zip` source, package metadata, tests and documentation
without executing its application or installation scripts. Adapted the voice-note
portions of `src/audio.js` and the receive/transcribe/reply/PTT sequence in `src/index.js`.
The archive's separate chatbot, experimental calling fork, VoIP patches, authentication
data, environment files, logs, bundled dependencies and voice models were not imported.
Its historical test reports are not evidence of checks run in this project.

The original Baileys version is preserved. Added pinned `edge-tts-universal` and
`@ffmpeg-installer/ffmpeg`; conversion uses a bundled FFmpeg executable or `FFMPEG_PATH`.
No frontend, business settings UI or database migration was needed.

## Run and configuration

The backend needs its existing `GROQ_API_KEY`. It stays on the backend; the bridge uses
the existing tenant-specific bridge token for the new multipart
`POST /api/v1/whatsapp/bridge/transcribe` endpoint. Optional backend setting
`WHATSAPP_VOICE_STT_MODEL` defaults to `whisper-large-v3-turbo`.
See [Groq speech-to-text documentation](https://console.groq.com/docs/speech-to-text).

Restart the backend and bridge after installing the changes. From the project root:

```powershell
cd whatsapp-bridge
npm.cmd install
npm.cmd run dev
```

Keep the existing bridge `.env` and paired sessions. Do not replace them with the
example file. Private environment files were not changed during this integration.

Optional bridge settings (defaults work without adding them):

| Setting | Default | Purpose |
| --- | --- | --- |
| `VOICE_REPLY_MODE` | `auto` | Reply to voice notes with speech; `never` transcribes but replies with text. |
| `VOICE_REPLY_ALSO_SEND_TEXT` | `false` | Also send the original text after speech. |
| `VOICE_TTS_PROVIDER` | `auto` | Multilingual speech first, then Edge, then Windows SAPI for English on Windows. Explicit `multilingual`, `edge`, `windows` are available. |
| `TTS_VOICE` | automatic | Override the Edge voice; default voice follows the actual spoken script. |
| `FFMPEG_PATH` | installed binary | Optional absolute path to a compatible FFmpeg executable. |

The archive's keyless multilingual TTS sends reply text to Google's Translate speech
endpoint; Edge sends it to Microsoft's speech service. These are external network
services and can fail or throttle. Windows SAPI is an English local fallback. A TTS
failure sends the original text answer without rerunning the business agent. Long
answers are split into multiple voice notes rather than truncated. Roman Urdu answers
can be transliterated for pronunciation using the existing backend model; stored text
and order processing remain unchanged, and numeric/price sequences must be preserved.

## Safeguards

- STT requires the matching connected tenant/token, enabled automatic replies, tenant
  modules and the existing AI budget; voice requests also have a shared tenant limit.
- Incoming media is bounded to 10MB/two minutes, with streaming size checks, download
  deadlines, audio signature validation and provider timeouts. Conversion has its own
  timeout/output limit. Media is not saved in MongoDB or printed in application logs.
- Existing message IDs/deduplication and business-agent handoff rules remain in use.
  Failed or uncertain WhatsApp sends are not blindly retried or used to rerun orders.
- No existing Atlas records, paired-device credentials or private `.env` values were
  modified. Verification used guarded disposable local MongoDB databases.

## Checks executed for this integration

- Bridge syntax checks and **24/24 Node tests passed**, including five existing pairing
  tests, voice dispatch/fallback, tenant-token forwarding, deadlines, reconnection,
  long answers, price-preserving speech selection and real FFmpeg OGG conversion.
- **11/11 new backend voice tests passed** against disposable local MongoDB with STT
  responses mocked. Full backend discovery: **835 run, 833 passed, two existing
  cross-instance tests skipped**. This includes the existing local profile/COD tests.
- Ruff passed for the two new Python files. No fresh frontend build/browser run was
  needed because frontend code was unchanged.
- Live synthetic samples: English and Urdu speech generation produced OGG/Opus; Groq
  transcribed English and detected Urdu script/language from Urdu audio. Roman Urdu
  pronunciation formatting preserved test prices/numbers.
- Edge speech returned HTTP 403 in this environment. Its worker deadline was verified;
  the tested multilingual provider is therefore first in the default fallback chain.
- Existing dependency audit still reports two unrelated advisories (music-metadata,
  sharp); those packages were not upgraded as part of this scoped integration.

Run bridge checks with `npm.cmd run check` and `npm.cmd test` in `whatsapp-bridge`.
`npm.cmd run test:voice:providers` makes real external TTS requests with synthetic
English/Urdu phrases and writes samples into a new OS temporary directory. Backend
voice integration tests are opt-in via `RUN_VOICE_MONGO_TESTS=1` and run with
`python -m unittest discover -s tests -p test_whatsapp_voice.py` in `backend`; they
use a uniquely named disposable database on local MongoDB port 27017.

No voice message was sent to actual contacts during testing. Real phone delivery and
playback still require an end-to-end check: restart both services, keep the business
agent/auto-replies enabled, then send a short English or Urdu voice note from another
phone to the paired business number. Confirm the native voice reply plays, text chats
still reply normally, and disabling auto-replies suppresses voice responses too.
