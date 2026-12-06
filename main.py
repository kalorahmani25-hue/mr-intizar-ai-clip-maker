import os, re, json, uuid, shutil, sqlite3, subprocess, tempfile, threading
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, Header, BackgroundTasks
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from cryptography.fernet import Fernet, InvalidToken
import requests

APP_DIR = Path(__file__).parent
DATA_DIR = Path(os.getenv("DATA_DIR", APP_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "app.db"
OUTPUT_DIR = DATA_DIR / "outputs"
OUTPUT_DIR.mkdir(exist_ok=True)

ADMIN_TOKEN = os.getenv("APP_ADMIN_TOKEN", "")
FERNET_KEY = os.getenv("FERNET_KEY", "")
if not FERNET_KEY:
    # Development only. Set a permanent FERNET_KEY in production or saved keys
    # will become unreadable after a redeploy/restart.
    FERNET_KEY = Fernet.generate_key().decode()
fernet = Fernet(FERNET_KEY.encode())

app = FastAPI(title="Mr Intizar AI Clip Maker API", version="1.0.0")

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

with db() as c:
    c.execute("""CREATE TABLE IF NOT EXISTS providers (
        name TEXT PRIMARY KEY, provider_type TEXT NOT NULL,
        api_key BLOB NOT NULL, base_url TEXT, model TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY, status TEXT NOT NULL, message TEXT,
        results TEXT, created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")

def require_admin(authorization: Optional[str]):
    if not ADMIN_TOKEN:
        raise HTTPException(503, "Server setup incomplete: APP_ADMIN_TOKEN is not configured.")
    if authorization != f"Bearer {ADMIN_TOKEN}":
        raise HTTPException(401, "Unauthorized. Add your app access token in Settings.")

class ProviderInput(BaseModel):
    name: str
    provider_type: str
    api_key: str
    base_url: Optional[str] = None
    model: Optional[str] = None

class JobInput(BaseModel):
    youtube_url: str
    duration: str = "20"
    quality: str = "1080"
    provider: str = "openai"

PROVIDERS = {
    "openai": {"type":"openai", "base":"https://api.openai.com/v1", "model":"gpt-4o-mini"},
    "deepseek": {"type":"openai_compatible", "base":"https://api.deepseek.com", "model":"deepseek-chat"},
    "mistral": {"type":"openai_compatible", "base":"https://api.mistral.ai/v1", "model":"mistral-small-latest"},
    "gemini": {"type":"gemini", "base":"https://generativelanguage.googleapis.com/v1beta", "model":"gemini-2.0-flash"},
    "anthropic": {"type":"anthropic", "base":"https://api.anthropic.com/v1", "model":"claude-3-5-haiku-latest"},
    "custom": {"type":"openai_compatible", "base":"", "model":""},
}

def get_provider(name):
    with db() as c:
        row = c.execute("SELECT * FROM providers WHERE name=?", (name,)).fetchone()
    if not row:
        raise RuntimeError(f"API provider '{name}' is not configured.")
    return {
        "name": row["name"], "type": row["provider_type"],
        "key": fernet.decrypt(row["api_key"]).decode(),
        "base": row["base_url"], "model": row["model"]
    }

def ask_ai(p, system, user):
    headers = {"Content-Type":"application/json"}
    if p["type"] in ("openai", "openai_compatible"):
        headers["Authorization"] = "Bearer " + p["key"]
        r = requests.post(p["base"].rstrip("/") + "/chat/completions",
            headers=headers, json={"model":p["model"],"messages":[
                {"role":"system","content":system},{"role":"user","content":user}],
                "temperature":0.2}, timeout=90)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    if p["type"] == "gemini":
        url = f'{p["base"].rstrip("/")}/models/{p["model"]}:generateContent?key={p["key"]}'
        r = requests.post(url, json={"systemInstruction":{"parts":[{"text":system}]},
            "contents":[{"parts":[{"text":user}]}]}, timeout=90)
        r.raise_for_status()
        return r.json()["candidates"][0]["content"]["parts"][0]["text"]
    if p["type"] == "anthropic":
        headers.update({"x-api-key":p["key"],"anthropic-version":"2023-06-01"})
        r = requests.post(p["base"].rstrip("/") + "/messages", headers=headers,
            json={"model":p["model"],"max_tokens":1500,"system":system,
                  "messages":[{"role":"user","content":user}]}, timeout=90)
        r.raise_for_status()
        return r.json()["content"][0]["text"]
    raise RuntimeError("Unsupported AI provider type.")

def transcribe(audio_path, openai_key):
    with open(audio_path, "rb") as f:
        r = requests.post("https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization":"Bearer "+openai_key},
            files={"file":(Path(audio_path).name,f)},
            data={"model":"whisper-1","response_format":"verbose_json"}, timeout=600)
    r.raise_for_status()
    return r.json().get("segments", [])

def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[-1800:])
    return p.stdout

def process_job(job_id, data):
    work = Path(tempfile.mkdtemp(prefix="clipjob_"))
    try:
        with db() as c:
            c.execute("UPDATE jobs SET status='processing', message='Downloading video' WHERE id=?", (job_id,))
        source = work / "source.mp4"
        run(["yt-dlp","--no-playlist","-f","bv*[height<=1080]+ba/b[height<=1080]",
             "--merge-output-format","mp4","-o",str(source),data["youtube_url"]])
        if not source.exists():
            # yt-dlp may append an extension depending on source container
            candidates = list(work.glob("source.*"))
            if not candidates: raise RuntimeError("Could not download source video.")
            source = candidates[0]
        audio = work / "audio.mp3"
        run(["ffmpeg","-y","-i",str(source),"-vn","-ac","1","-ar","16000",str(audio)])
        with db() as c:
            c.execute("UPDATE jobs SET message='Transcribing audio' WHERE id=?", (job_id,))
        # Whisper transcription uses OpenAI key. Other providers can select clip moments.
        openai = get_provider("openai")
        segments = transcribe(str(audio), openai["key"])
        if not segments: raise RuntimeError("No speech segments found in this video.")
        transcript = "\n".join(f'{s.get("start",0):.2f}-{s.get("end",0):.2f}: {s.get("text","")}' for s in segments)
        ai = get_provider(data["provider"])
        seconds = int(data["duration"])
        prompt = f"""Transcript with timestamps:\n{transcript[:45000]}\n\nChoose up to 8 compelling, self-contained moments of exactly about {seconds} seconds. Return ONLY JSON array with objects: start (number), end (number), title (short string). Keep start >= 0 and end > start. Prefer funny, surprising, useful or emotionally engaging moments."""
        raw = ask_ai(ai, "You are an expert short-form video editor. Return valid JSON only.", prompt)
        match = re.search(r"\[[\s\S]*\]", raw)
        if not match: raise RuntimeError("AI did not return valid clip suggestions.")
        picks = json.loads(match.group(0))
        results=[]
        with db() as c:
            c.execute("UPDATE jobs SET message='Rendering vertical clips' WHERE id=?", (job_id,))
        for i, pick in enumerate(picks[:8],1):
            start=max(0,float(pick["start"])); end=min(start+seconds,float(pick["end"]))
            if end-start < seconds*0.65: continue
            out = OUTPUT_DIR / f"{job_id}_{i}.mp4"
            # center-crop 9:16; English subtitles are generated from matching transcript segments
            caption = " ".join(s.get("text","").strip() for s in segments
                if float(s.get("end",0)) >= start and float(s.get("start",0)) <= end)
            caption_file = work / f"caption_{i}.srt"
            def stamp(t):
                ms=int(max(0,t)*1000); h=ms//3600000; m=(ms%3600000)//60000; sec=(ms%60000)//1000; milli=ms%1000
                return f"{h:02}:{m:02}:{sec:02},{milli:03}"
            caption_file.write_text(f"1\n{stamp(0)} --> {stamp(end-start)}\n{caption}\n",encoding="utf-8")
            sub_path=str(caption_file).replace(':','\\\\:')
            vf=f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,subtitles={sub_path}"
            run(["ffmpeg","-y","-ss",str(start),"-i",str(source),"-t",str(seconds),
                 "-vf",vf,"-c:v","libx264","-preset","veryfast","-crf","23",
                 "-c:a","aac","-b:a","128k","-movflags","+faststart",str(out)])
            results.append({"title":str(pick.get("title",f"Clip {i}")),"url":f"/api/download/{out.name}"})
        with db() as c:
            c.execute("UPDATE jobs SET status='completed', message='Ready', results=? WHERE id=?",
                      (json.dumps(results),job_id))
    except Exception as e:
        with db() as c:
            c.execute("UPDATE jobs SET status='failed', message=? WHERE id=?", (str(e)[:1500],job_id))
    finally:
        shutil.rmtree(work, ignore_errors=True)

@app.get("/api/health")
def health():
    return {"ok":True,"app":"Mr Intizar AI Clip Maker"}

@app.get("/api/providers")
def list_providers(authorization: Optional[str] = Header(None)):
    require_admin(authorization)
    with db() as c:
        rows=c.execute("SELECT name,provider_type,base_url,model,created_at FROM providers ORDER BY name").fetchall()
    return [dict(r) for r in rows]

@app.post("/api/providers")
def save_provider(p: ProviderInput, authorization: Optional[str] = Header(None)):
    require_admin(authorization)
    if p.name not in PROVIDERS and not re.fullmatch(r"[a-zA-Z0-9_-]{2,40}",p.name):
        raise HTTPException(400,"Provider name must be letters/numbers.")
    if p.provider_type not in ("openai","openai_compatible","gemini","anthropic"):
        raise HTTPException(400,"Unsupported provider type.")
    base=p.base_url or PROVIDERS.get(p.name,{}).get("base","")
    model=p.model or PROVIDERS.get(p.name,{}).get("model","")
    if p.provider_type in ("openai","openai_compatible") and not base:
        raise HTTPException(400,"Base URL is required for this provider.")
    if not model: raise HTTPException(400,"Model name is required.")
    encrypted=fernet.encrypt(p.api_key.encode())
    with db() as c:
        c.execute("""INSERT INTO providers(name,provider_type,api_key,base_url,model)
        VALUES(?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET provider_type=excluded.provider_type,
        api_key=excluded.api_key,base_url=excluded.base_url,model=excluded.model""",
        (p.name,p.provider_type,encrypted,base,model))
    return {"saved":True,"name":p.name}

@app.delete("/api/providers/{name}")
def delete_provider(name: str, authorization: Optional[str] = Header(None)):
    require_admin(authorization)
    with db() as c:
        c.execute("DELETE FROM providers WHERE name=?", (name,))
    return {"deleted":True}

@app.post("/api/providers/{name}/test")
def test_provider(name: str, authorization: Optional[str] = Header(None)):
    require_admin(authorization)
    try:
        p=get_provider(name)
        answer=ask_ai(p,"Reply with exactly the word OK.","Test connection.")
        return {"ok":True,"reply":answer[:80]}
    except Exception as e:
        raise HTTPException(400,str(e)[:500])

@app.post("/api/jobs")
def create_job(j: JobInput, background: BackgroundTasks):
    if not j.youtube_url.startswith(("https://www.youtube.com/","https://youtube.com/","https://youtu.be/")):
        raise HTTPException(400,"Please enter a valid YouTube URL.")
    if j.duration not in ("20","30"): raise HTTPException(400,"Duration must be 20 or 30 seconds.")
    if j.quality not in ("720","1080"): raise HTTPException(400,"Quality must be 720 or 1080.")
    try:
        get_provider("openai")
        get_provider(j.provider)
    except Exception as e:
        raise HTTPException(400,str(e))
    job_id=uuid.uuid4().hex[:12]
    with db() as c:
        c.execute("INSERT INTO jobs(id,status,message) VALUES(?,?,?)",(job_id,"queued","Waiting"))
    background.add_task(process_job,job_id,j.model_dump())
    return {"job_id":job_id}

@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    with db() as c:
        row=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
    if not row: raise HTTPException(404,"Job not found.")
    return {"job_id":row["id"],"status":row["status"],"message":row["message"],
            "results":json.loads(row["results"] or "[]")}

@app.get("/api/download/{filename}")
def download(filename: str):
    if not re.fullmatch(r"[a-f0-9]{12}_[0-9]+\.mp4",filename): raise HTTPException(400,"Invalid filename.")
    path=OUTPUT_DIR/filename
    if not path.exists(): raise HTTPException(404,"Clip not found.")
    return FileResponse(path,media_type="video/mp4",filename=filename)

app.mount("/",StaticFiles(directory=APP_DIR/"static",html=True),name="static")
