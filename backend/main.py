import os
import secrets
import time
import threading
import asyncio
from concurrent.futures import ThreadPoolExecutor
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from core import analyze, continue_analysis, reel_url, MAX_VIDEO, GEMINI_MODEL, APP_VERSION, apify_free_status

app = FastAPI(title="ReelFinder", docs_url=None, redoc_url=None, openapi_url=None)
origins = [s.strip() for s in os.getenv("FRONTEND_ORIGINS", "https://hhir0o.github.io").split(",") if s.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"],
                   allow_headers=["Authorization", "Content-Type"])
jobs = {}
lock = threading.Lock()
executor = ThreadPoolExecutor(max_workers=1)
starts = []
RESUME_TTL = 1800
MAX_RESUMES = 2

@app.middleware("http")
async def limit_upload(request, call_next):
    if request.method == "POST":
        try:
            if int(request.headers.get("content-length", "0")) > MAX_VIDEO + 100_000:
                return JSONResponse({"detail":"Fichier trop volumineux (20 Mo maximum)."}, status_code=413)
        except ValueError:
            return JSONResponse({"detail":"Taille de requête invalide."}, status_code=400)
    return await call_next(request)

def authorize(authorization):
    expected = os.getenv("APP_ACCESS_KEY", "")
    if not expected or len(expected) < 16:
        raise HTTPException(503, "Configure APP_ACCESS_KEY (16 caractères minimum) sur Render.")
    supplied = (authorization or "").removeprefix("Bearer ")
    if not secrets.compare_digest(supplied, expected):
        raise HTTPException(401, "Code d'accès incorrect. Vérifie les réglages.")

@app.get("/")
@app.get("/health")
def health():
    return {"status": "ok", "service": "ReelFinder", "analysis": "smart-v2", "version": APP_VERSION}

@app.get("/api/config")
def config(authorization: str = Header(default="")):
    authorize(authorization)
    enabled = os.getenv("ENABLE_APIFY", "").lower() == "true" and bool(os.getenv("APIFY_TOKEN"))
    return {"gemini": bool(os.getenv("GEMINI_API_KEY")), "model": GEMINI_MODEL,
            "gemini_free_confirmed": os.getenv("GEMINI_FREE_CONFIRMED","").lower()=="true",
            "instagram": enabled, "version":APP_VERSION, "shazamio":True,
            "apify_free": apify_free_status() if enabled else {"allowed":False,"reason":"Collecte désactivée."}}

def prune_jobs(now):
    """Keep only two private continuation videos, at most 30 minutes per completed job."""
    for key in list(jobs):
        j = jobs[key]
        if j["status"] != "running" and now - j["created"] > 3600:
            del jobs[key]
        elif j.get("resume") and now >= j.get("expires", 0):
            j.pop("resume",None)
            if j.get("result"):
                j["result"].update(can_continue=False,remaining=[])
    resumable = sorted((j for j in jobs.values() if j.get("resume")),key=lambda j:j["expires"],reverse=True)
    for j in resumable[MAX_RESUMES:]:
        j.pop("resume",None)
        j["result"].update(can_continue=False,remaining=[])

def worker(id_, url=None, description="", video=None, state=None):
    def progress(stage, sources):
        with lock:
            jobs[id_].update(stage=stage, sources=dict(sources))
    try:
        result = continue_analysis(state,progress) if state else analyze(url, description, video, progress)
        resume = result.pop("_resume",None)
        with lock:
            job = jobs[id_]
            job.update(status="done", stage="Analyse terminée", result=result, sources=result["sources"], created=time.time())
            if resume:
                job.update(resume=resume, expires=time.time()+RESUME_TTL)
                result["continue_until"] = job["expires"]
            prune_jobs(time.time())
    except Exception as exc:
        status = getattr(exc, "code", None)
        if status == 429:
            message = "Quota Gemini atteint. Réessaie après renouvellement du quota."
        elif status in (401, 403):
            message = "Accès Gemini refusé. Vérifie la clé et l'éligibilité au quota gratuit."
        elif status == 404:
            message = "Modèle Gemini indisponible. Vérifie GEMINI_MODEL dans Render."
        else:
            message = "L'analyse Gemini a échoué. Vérifie le modèle, le quota et le format vidéo."
        with lock:
            jobs[id_].update(status="error", stage=message)

@app.post("/api/jobs", status_code=202)
async def start(url: str = Form(default=""),
                video: UploadFile | None = File(default=None), authorization: str = Header(default=""),
                description: str = Form(default="")):
    authorize(authorization)
    if not os.getenv("GEMINI_API_KEY"):
        raise HTTPException(503, "La clé GEMINI_API_KEY n'est pas encore configurée sur Render.")
    if os.getenv("GEMINI_FREE_CONFIRMED","").lower() != "true":
        raise HTTPException(503, "Mode zéro frais : confirme l'offre Free de Gemini avant de configurer GEMINI_FREE_CONFIRMED=true sur Render.")
    try:
        canonical = await asyncio.to_thread(reel_url,url) if url.strip() else ""
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not canonical and not description.strip() and not video:
        raise HTTPException(400, "Ajoute un lien, du texte ou une vidéo.")
    if len(description) > 16000:
        raise HTTPException(400, "Limite de 16 000 caractères.")
    media = None
    if video:
        try:
            if video.content_type not in ("video/mp4", "video/quicktime", "application/octet-stream"):
                raise HTTPException(400, "Choisis une vidéo MP4 ou MOV.")
            data = await video.read(MAX_VIDEO + 1)
            if len(data) > MAX_VIDEO:
                raise HTTPException(413, "Vidéo trop volumineuse (20 Mo maximum).")
            if len(data) < 12 or data[4:8] != b"ftyp":
                raise HTTPException(400, "Vidéo MP4/MOV invalide.")
            media = (data, video.content_type if video.content_type != "application/octet-stream" else "video/mp4")
        finally:
            await video.close()
    with lock:
        now = time.time()
        prune_jobs(now)
        starts[:] = [t for t in starts if now - t < 86400]
        if len(starts) >= 5:
            raise HTTPException(429, "Limite locale de 5 analyses par jour atteinte.")
        if any(j["status"] == "running" for j in jobs.values()):
            raise HTTPException(409, "Une analyse est déjà en cours.")
        id_ = secrets.token_urlsafe(24)
        jobs[id_] = {"status":"running", "stage":"Démarrage", "sources":{}, "created":now, "url":canonical}
        starts.append(now)
    executor.submit(worker, id_, canonical, description, media)
    return {"id": id_, "url": canonical}

@app.post("/api/jobs/{job_id}/continue", status_code=202)
def continue_job(job_id: str, authorization: str = Header(default="")):
    authorize(authorization)
    if os.getenv("GEMINI_FREE_CONFIRMED","").lower() != "true" or not os.getenv("GEMINI_API_KEY"):
        raise HTTPException(503,"Mode zéro frais : vérifie la configuration gratuite de Gemini.")
    with lock:
        prune_jobs(time.time())
        job = jobs.get(job_id)
        if not job or not job.get("resume"):
            raise HTTPException(404,"Analyse complémentaire expirée ou indisponible. Relance le Reel si nécessaire.")
        if any(j["status"] == "running" for j in jobs.values()):
            raise HTTPException(409,"Une analyse est déjà en cours.")
        state = job.pop("resume")
        # A continuation is one bounded extra pass, not a new Instagram extraction.
        job["result"].update(can_continue=False,remaining=[])
        job.update(status="running",stage="Analyse complémentaire",sources=dict(state["sources"]),created=time.time())
        url = job["url"]
    executor.submit(worker,job_id,state=state)
    return {"id":job_id,"url":url}

@app.get("/api/jobs/{job_id}")
def get_job(job_id: str, authorization: str = Header(default="")):
    authorize(authorization)
    with lock:
        prune_jobs(time.time())
        if job_id not in jobs:
            raise HTTPException(404, "Analyse expirée ou serveur redémarré. Relance le Reel.")
        return {k:v for k,v in jobs[job_id].items() if k not in ("created","resume","expires")}
