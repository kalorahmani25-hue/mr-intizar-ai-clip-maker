import os, re, uuid, json, shutil, subprocess, threading, time
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, HttpUrl
from openai import OpenAI
import yt_dlp

BASE = Path(__file__).resolve().parent
WORK = BASE / "work"
WORK.mkdir(exist_ok=True)
JOBS = {}
LOCK = threading.Lock()
app = FastAPI(title="Mr Intizar AI Clip Maker")

class JobRequest(BaseModel):
    url: HttpUrl
    duration: str = "30"
    quality: str = "1080"

def update(job_id, **kwargs):
    with LOCK:
        JOBS[job_id].update(kwargs)

def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[-1800:])
    return p.stdout

def get_client():
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("Server setup incomplete: add your OPENAI_API_KEY environment variable.")
    return OpenAI(api_key=key)

def download_video(url, folder):
    opts = {
        "outtmpl": str(folder / "source.%(ext)s"),
        "format": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "max_filesize": 3 * 1024 * 1024 * 1024,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(str(url), download=True)
    files = list(folder.glob("source.*"))
    files = [p for p in files if p.suffix.lower() in [".mp4", ".mkv", ".webm", ".mov"]]
    if not files:
        raise RuntimeError("Could not find a downloaded video file.")
    return files[0], info

def transcribe(client, video, folder):
    audio = folder / "audio.mp3"
    run(["ffmpeg", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(audio)])
    if audio.stat().st_size > 24 * 1024 * 1024:
        # Compress further for the transcription API upload limit.
        run(["ffmpeg", "-y", "-i", str(audio), "-b:a", "24k", str(folder / "audio-small.mp3")])
        audio = folder / "audio-small.mp3"
    with audio.open("rb") as f:
        result = client.audio.transcriptions.create(
            model="whisper-1", file=f, response_format="verbose_json",
            timestamp_granularities=["segment"]
        )
    segments = []
    for s in (getattr(result, "segments", None) or []):
        segments.append({"start": float(s.start), "end": float(s.end), "text": s.text})
    if not segments:
        raise RuntimeError("No speech transcript was detected. This first version needs spoken audio to identify highlights.")
    return segments

def choose_highlights(client, segments, video_duration, durations):
    # Keep transcript prompt compact while preserving timestamped context.
    transcript = "\n".join(f"[{s['start']:.1f}-{s['end']:.1f}] {s['text']}" for s in segments)
    if len(transcript) > 90000:
        transcript = transcript[:90000]
    prompt = f"""You are an expert short-form video editor. Analyze this timestamped transcript and identify the most engaging, self-contained moments for YouTube Shorts.
Video duration: {video_duration:.1f} seconds.
Allowed clip lengths: {durations} seconds.
Return ONLY valid JSON: {{"clips":[{{"start":12.0,"duration":30,"title":"Short compelling title","reason":"Why this moment hooks viewers"}}]}}.
Rules:
- Select moments with a strong hook, surprise, useful insight, funny exchange, emotional payoff, or complete mini-story.
- Each clip must be fully inside the video and have exactly one allowed duration.
- Prefer the moment to begin just before the hook and end after the payoff.
- Avoid intros, ads, dead air, repeated points and incomplete sentences.
- Do not overlap clips. Spread selections across the source; do not return near-duplicates.
- Return every genuinely strong, distinct clip the transcript supports. Do not impose an arbitrary clip-count cap; never pad the list with weak moments.
- If a full duration cannot fit, skip it rather than returning a shorter clip.
Transcript:
{transcript}"""
    response = client.chat.completions.create(
        model=os.getenv("OPENAI_TEXT_MODEL", "gpt-4o-mini"),
        temperature=0.25,
        response_format={"type":"json_object"},
        messages=[{"role":"system","content":"Return accurate timestamped clip selections as JSON only."},
                  {"role":"user","content":prompt}]
    )
    data = json.loads(response.choices[0].message.content)
    clips = data.get("clips", [])
    cleaned=[]
    for c in clips:
        try:
            start=float(c["start"]); dur=int(c["duration"])
            if dur not in durations or start < 0 or start+dur > video_duration: continue
            cleaned.append({"start":start,"duration":dur,"title":str(c.get("title","Highlight"))[:90],
                            "reason":str(c.get("reason","AI-selected moment"))[:180]})
        except Exception: continue
    cleaned.sort(key=lambda x:x["start"])
    # Enforce non-overlap even if model output violates the instruction.
    final=[]
    for c in cleaned:
        if all(c["start"] >= p["start"]+p["duration"] or p["start"] >= c["start"]+c["duration"] for p in final):
            final.append(c)
    return final

def make_ass(path, text, duration):
    # Captions use a clean, high-contrast mobile-safe style.
    def esc(t):
        return t.replace("\\","\\\\").replace("{","(").replace("}",")").replace("\n"," ")
    # Use one caption event per spoken transcript segment, positioned in lower safe area.
    lines=[]
    for s in text:
        st=max(0,float(s["start"])); en=min(duration,float(s["end"]))
        if en <= st: continue
        def ts(v):
            cs=int(round(v*100)); h=cs//360000; m=(cs%360000)//6000; sec=(cs%6000)//100
            return f"{h}:{m:02d}:{sec:02d}.{cs%100:02d}"
        caption=esc(s["text"].strip())
        if caption:
            lines.append(f"Dialogue: 0,{ts(st)},{ts(en)},Default,,0,0,0,,{caption}")
    header="""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,58,&H00FFFFFF,&H0000D7FF,&H00101010,&H99000000,1,0,1,4,2,2,90,90,300,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    path.write_text(header+"\n".join(lines),encoding="utf-8")

def render_clip(video, clip, idx, folder, segments, quality):
    start=clip["start"]; duration=clip["duration"]
    # Translate source transcript timestamps into clip-local timestamps.
    local=[]
    for s in segments:
        a=max(s["start"],start); b=min(s["end"],start+duration)
        if b>a:
            local.append({"start":a-start,"end":b-start,"text":s["text"]})
    ass=folder/f"clip-{idx:02d}.ass"; make_ass(ass,local,duration)
    out=folder/f"clip-{idx:02d}.mp4"
    height=int(quality); width=round(height*9/16)
    # Center crop to portrait; scale to requested 9:16 output and burn English captions.
    vf=f"scale='if(gt(a,9/16),-2,{width})':'if(gt(a,9/16),{height},-2)',crop={width}:{height},setsar=1,subtitles={ass.as_posix()}"
    run(["ffmpeg","-y","-ss",str(start),"-i",str(video),"-t",str(duration),"-vf",vf,
         "-c:v","libx264","-preset","veryfast","-crf","20","-c:a","aac","-b:a","128k",
         "-movflags","+faststart",str(out)])
    return out

def process(job_id, request):
    folder=WORK/job_id; folder.mkdir(parents=True,exist_ok=True)
    try:
        update(job_id,status="processing",progress=5,message="Downloading the source video…")
        video,info=download_video(request["url"],folder)
        duration=float(info.get("duration") or 0)
        if duration < 20: raise RuntimeError("This video is shorter than 20 seconds.")
        update(job_id,progress=22,message="Transcribing speech and mapping timestamps…")
        client=get_client()
        segments=transcribe(client,video,folder)
        update(job_id,progress=48,message="AI is ranking the strongest moments…")
        durations=[20,30] if request["duration"]=="both" else [int(request["duration"])]
        highlights=choose_highlights(client,segments,duration,durations)
        if not highlights: raise RuntimeError("No suitable 20s/30s highlights were found in this video.")
        outputs=[]
        for i,c in enumerate(highlights,1):
            update(job_id,progress=50+int(45*i/len(highlights)),message=f"Rendering vertical clip {i} of {len(highlights)}…")
            out=render_clip(video,c,i,folder,segments,request["quality"])
            outputs.append({"title":c["title"],"reason":c["reason"],"duration":c["duration"],
                            "url":f"/media/{job_id}/{out.name}"})
        update(job_id,status="completed",progress=100,message=f"Finished: {len(outputs)} clip(s) are ready.",clips=outputs)
    except Exception as e:
        update(job_id,status="failed",progress=100,message=str(e),clips=[])
    finally:
        # Keep output files available for download; source and intermediate audio are removed.
        for p in folder.glob("source.*"):
            try:p.unlink()
            except:pass
        for p in folder.glob("audio*.mp3"):
            try:p.unlink()
            except:pass

@app.post("/api/jobs")
def create_job(req: JobRequest):
    url=str(req.url)
    if not any(host in url.lower() for host in ["youtube.com/","youtu.be/"]):
        raise HTTPException(400,"Only YouTube video URLs are supported.")
    if req.duration not in ["20","30","both"] or req.quality not in ["720","1080"]:
        raise HTTPException(400,"Invalid duration or quality selection.")
    job_id=uuid.uuid4().hex
    with LOCK:JOBS[job_id]={"status":"queued","progress":1,"message":"Job queued.","clips":[]}
    threading.Thread(target=process,args=(job_id,req.model_dump()),daemon=True).start()
    return {"job_id":job_id}

@app.get("/api/jobs/{job_id}")
def get_job(job_id:str):
    with LOCK:
        if job_id not in JOBS: raise HTTPException(404,"Job not found.")
        return JOBS[job_id]

@app.get("/media/{job_id}/{filename}")
def media(job_id:str,filename:str):
    if not re.fullmatch(r"clip-\d+\.mp4",filename): raise HTTPException(404,"Not found.")
    path=WORK/job_id/filename
    if not path.exists(): raise HTTPException(404,"Clip not found.")
    return FileResponse(path,media_type="video/mp4",filename=filename)

app.mount("/",StaticFiles(directory=BASE/"static",html=True),name="static")
