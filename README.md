# Mr Intizar AI Clip Maker — Backend starter

## Important architecture
- FastAPI backend, yt-dlp download, FFmpeg vertical render, Whisper transcription.
- OpenAI Whisper is currently required for speech transcription.
- Clip-moment selection supports OpenAI, DeepSeek, Mistral, Gemini, Anthropic, and custom OpenAI-compatible chat APIs.
- Provider keys are encrypted in SQLite using `FERNET_KEY`. Never expose keys in frontend source or GitHub.
- API-key management is protected by `APP_ADMIN_TOKEN`.

## Required server environment variables
- `APP_ADMIN_TOKEN`: long private random token used in the app's API Settings.
- `FERNET_KEY`: stable Fernet key. Generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
- `DATA_DIR=/app/data`

Set these as private environment variables on your hosting provider. Keep persistent disk mounted at `/app/data`; otherwise saved API keys and outputs can be lost on redeploy. Do not commit secrets to GitHub.

## Deploy
This project uses Docker and needs FFmpeg plus a persistent disk. It is not a GitHub Pages-only project. Deploy the repository using a Docker-capable host and configure the environment variables above. Hosting may cost money; check current pricing before creating a service.

## First setup
1. Deploy backend.
2. Open the deployed app and enter `APP_ADMIN_TOKEN` in API Settings.
3. Save an OpenAI API key (required for Whisper transcription).
4. Save a clip-selection provider key and select it in the Create Clips section.
5. Test provider connection, then try a short video you own or have permission to use.

## Notes and limitations
- Use only videos you own or are authorized to process, and comply with YouTube terms and applicable law.
- YouTube source availability and yt-dlp compatibility can change.
- This starter does not provide user accounts, per-user quotas, billing, or a production-grade multi-tenant key vault.
- Protect the admin token. Anyone who has it can manage server API keys.
- API charges and hosting charges are separate from ChatGPT subscriptions.
- The current quality selector is UI-ready; render pipeline outputs 1080x1920 for all jobs. Quality selection should be extended before production use.
