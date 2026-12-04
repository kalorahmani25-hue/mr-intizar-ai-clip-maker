# Mr Intizar AI Clip Maker

A responsive web app that accepts a YouTube URL, transcribes spoken audio, asks an AI model to select strong moments, and renders vertical MP4 clips with English captions.

## What it does
- YouTube URL input
- 20-second, 30-second, or both durations
- AI-selected moments based on transcript context
- 9:16 vertical crop, 1080p or 720p
- English captions burned into each MP4
- Preview and individual MP4 downloads
- No fixed daily clip quota in the app; actual throughput is limited by hosting resources, source length and API usage. The AI selection currently returns up to 30 distinct moments per source video.

## Important requirements
This is a real web-app project, not a static Netlify-only site. Video downloading, transcription and FFmpeg rendering require a backend server. A static Netlify upload alone cannot run this processing pipeline.

You need:
- An OpenAI API key (for transcription and AI highlight selection)
- A Docker-capable host (Render, Railway, Fly.io, or your own server) with persistent disk recommended
- FFmpeg (included in the supplied Docker image)

## Deploy on Render (recommended)
1. Create a GitHub repository and upload the contents of this folder.
2. In Render, choose **New + → Blueprint** and connect the repository.
3. Render detects `render.yaml` and the Dockerfile.
4. Add `OPENAI_API_KEY` in the service environment settings. Keep this key private; never put it in browser code.
5. Deploy. Open the service URL after it becomes healthy.

For a production service, attach a persistent disk mounted at `/app/work` so generated clips survive restarts. Set an appropriate disk size for your usage. Consider upgrading the instance for longer videos and concurrent jobs.

## Run locally
Install Docker, then from this folder:

```bash
docker build -t mr-intizar-clip-maker .
docker run --rm -p 8000:8000 -e OPENAI_API_KEY=YOUR_KEY -v clip-work:/app/work mr-intizar-clip-maker
```

Open http://localhost:8000

## Usage
1. Paste a YouTube video URL.
2. Choose 20s, 30s, or both.
3. Choose 1080p or 720p.
4. Start analysis and wait for rendering.
5. Preview and download the generated MP4 clips.

## Notes and limitations
- Use only videos you own or have permission to download and edit. Follow YouTube's Terms and applicable copyright law. The app cannot bypass private videos, DRM, age restrictions, or access controls.
- Some videos may not be downloadable due to platform restrictions, regional limits, format changes, or uploader settings.
- The first version finds highlights from spoken audio. It does not yet perform visual scene understanding, speaker/face tracking, emoji effects, animated word-by-word captions, or auto-upload to YouTube.
- Center-cropping can cut off subjects near the edges. Face-aware reframing can be added in a later version.
- AI chooses up to 30 non-overlapping clips per source video, based on the available transcript and selected durations. “Unlimited” use is not technically guaranteed: processing capacity and API/hosting costs still apply.
- Transcription and AI selection incur OpenAI API charges. Hosting may also cost money. Review current provider pricing before deployment.
- This project stores jobs in process memory and is intended as an MVP. For production use, add a persistent job queue, authentication, rate limits, cleanup policy, and monitoring.
