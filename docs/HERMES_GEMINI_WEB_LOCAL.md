# Hermes + Gemini Web local

This mode keeps match MP4 files and scouting JSON on this computer. The scouting app does not send videos to Drive/Gmail and does not call Gemini APIs. Gemini Web performs the visual analysis through the signed-in browser session; Hermes only moves the local file through that UI and returns Gemini's JSON to the local validator.

## Start

1. Set `ANALYSIS_MODE=GEMINI_WEB_LOCAL` in the local `.env` file.
2. Start the scouting services with `start-all.ps1 -NoDesktop`.
3. Start/enable a Hermes agent with desktop/browser control and give it the task below. Keep its gateway connected.
4. Upload an MP4 in Captura AI or let a completed local match enter the persistent queue. The queue keeps recording independent from Gemini's browser work.

## Hermes worker protocol

Hermes processes one Gemini Web conversation at a time. It polls `GET http://127.0.0.1:8000/api/gemini-web-local/agent/next` with header `X-Scouting-Agent: hermes-local-bridge`. When there is no ready file, the response is `{"job": null}`. A claimed job includes `id`, `clipPath` (an absolute path on this PC), `durationSeconds`, `claimId`, and `prompt` (generated from the current repository schema).

For each job, Hermes must:

1. Open `https://gemini.google.com/app` in the user's existing signed-in browser session.
2. Attach the exact local file at `clipPath` using the visible Gemini Web upload control. Never copy it to Drive, Gmail, another service, or a cloud-synced folder.
3. Send the exact `prompt` returned for this job. Wait until Gemini finishes; do not infer or invent video facts.
4. Extract Gemini's JSON object without Markdown fences or edits, then POST `{"claimId":"...","result":{...}}` to `http://127.0.0.1:8000/api/gemini-web-local/agent/{id}/complete` with the same header and `Content-Type: application/json`.
5. If the browser, attachment, or Gemini fails, POST `{"claimId":"...","error":"short exact reason"}` to `/agent/{id}/fail`. This records the error and requeues the MP4 with backoff. Do not claim success until Captura AI shows a validated result.

The agent claim is leased for 15 minutes. If Hermes stops, the local queue makes the job available again after lease expiry. Result correlation and JSON Schema validation happen locally. Gemini Web usage limits are not represented as API requests per minute; this worker sends serially and makes no assumption about a 15-job Gemini allowance.

## Task to give Hermes

> Act as the local messenger for Tamán Keet Scouting. Poll `http://127.0.0.1:8000/api/gemini-web-local/agent/next` with `X-Scouting-Agent: hermes-local-bridge`. For each returned job, use the signed-in Gemini Web browser UI to attach the exact local MP4 at `clipPath`, submit the provided `prompt`, wait for Gemini's complete response, and POST its unmodified JSON object plus `claimId` to `/api/gemini-web-local/agent/{id}/complete`. Process jobs one at a time. On any UI or upload error call `/agent/{id}/fail` with the same claimId and the exact reason. Keep the MP4 on this PC; never use Drive, Gmail, Gemini API, paid APIs, local AI models, or alternate AI. Never fabricate results or bypass a CAPTCHA/security prompt. Continue polling while enabled; do not block match recording.

Hermes must be started with a working gateway and desktop/browser automation capability. This repository provides the local queue and result contract; it cannot restore a disconnected Hermes gateway or silently automate a Gemini Web UI that has changed or requires user intervention.
