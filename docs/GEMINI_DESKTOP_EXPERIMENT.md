# Gemini Web Desktop — experimental

This branch adds an opt-in worker for the existing local agent queue, not a Windows release. It has not been tested against an authenticated Gemini session.

## Run locally (developer test)
Start the existing Windows launcher as usual. From the repository root:
```powershell
.\.venv\Scripts\python.exe -m pip install "playwright>=1.50,<2"
.\.venv\Scripts\python.exe -m integrations.gemini_browser_agent
```
Requires installed Chrome. Log into Google in the dedicated browser window yourself if Google permits it. No password or personal Chrome profile is copied. The dedicated profile under LOCALAPPDATA must never be uploaded to GitHub. Enable the worker only if your use is allowed by Google terms and service instructions. Stop if login, access restrictions, CAPTCHA, or quota prevents the operation; do not bypass them.

The worker claims an existing READY job via the local backend, attaches the original MP4 and submits the existing prompt, then returns one four-robot JSON with the correct match ID and reply token. The existing queue validates schema, roster and evidence. A successful HTTP response is not proof of valid scoring; review the result in the dashboard. The manual import remains available. A failed job stops the worker and stays in the queue.

## Release gates (not yet completed)
- Run unit tests and end-to-end test using a permitted Google session, including sign-in expiration, upload failure, and a real match with verified ground truth.
- Check selector compatibility for English/Spanish and model availability. Do not bypass account protections or quotas.
- Test FFmpeg H.264/AAC compatibility conversion with full-resolution evidence; retain original.
- Add explicit first-run opt-in and connect/reconnect UI; use persistent per-user storage for data and profile. Do not silently activate web automation.
- Publish only validated results, not estimated observations as official points.
- Build a Windows x64 installer in CI with bundled Python, Node/runtime, FFmpeg and worker dependencies; keep browser install/login separate if required. Test on a clean Windows VM.
- Add signed or hash-verified update artifacts and atomic rollback; exclude recordings, tokens, credentials, browser profiles, and local database. Never overwrite local data.
- Publish executable in GitHub Releases only after the release checks succeed. No executable has been built by this change.

References: https://playwright.dev/python/docs/input ; https://playwright.dev/python/docs/api/class-browsertype ; https://github.com/itxprashant/gemini-web-automater ; https://github.com/lesterppo/hermes-gem-pw ; https://policies.google.com/terms
