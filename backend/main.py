import os
import secrets
import time
import threading
import asyncio
import base64
import logging
from typing import Annotated
from pathlib import Path
from contextlib import asynccontextmanager, suppress
from tempfile import TemporaryDirectory
from media import DiskVideo
from access import authorize, redeem, issue, credentials, provider_scope, OWNER
from concurrent.futures import ThreadPoolExecutor
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from core import analyze, continue_analysis, reel_url, MAX_VIDEO, MEMORY_VIDEO_LIMIT, VIDEO_CHUNK, GEMINI_MODEL, APP_VERSION, apify_free_status, gemini_usage, words, quota_pause
from catalog import enrich_tracks
from credits import equivalent_artists
from pydantic import BaseModel

@asynccontextmanager
async def lifespan(app):
    async def cleanup():
        while True:
            await asyncio.sleep(30)
            with lock:
                prune_jobs(time.time())
    task = asyncio.create_task(cleanup())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="ReelFinder", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
origins = [s.strip() for s in os.getenv("FRONTEND_ORIGINS", "https://hhir0o.github.io").split(",") if s.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"],
                   allow_headers=["Authorization", "Content-Type", "X-RF-Gemini-Key", "X-RF-Apify-Token", "X-RF-Gemini-Free"])
jobs = {}
lock = threading.Lock()
executor = ThreadPoolExecutor(max_workers=1)
starts = []
RESUME_TTL = 1800
MAX_RESUMES = 2
MAX_INSPECTIONS = 2
MAX_INSPECTION_BYTES = 8_000_000

@app.middleware("http")
async def limit_upload(request, call_next):
    if request.method == "POST":
        # Reject unauthenticated uploads before the multipart parser spools them.
        if request.url.path == "/api/jobs":
            try:
                authorize(request.headers.get("authorization",""))
            except HTTPException as exc:
                return JSONResponse({"detail":exc.detail},status_code=exc.status_code,headers={"Cache-Control":"no-store, private"})
        try:
            limit = MAX_VIDEO + 100_000 if request.url.path == "/api/jobs" else MEMORY_VIDEO_LIMIT + 100_000
            if int(request.headers.get("content-length", "0")) > limit:
                return JSONResponse({"detail":"Fichier trop volumineux (100 Mo maximum)."}, status_code=413)
        except ValueError:
            return JSONResponse({"detail":"Taille de requête invalide."}, status_code=400)
    response=await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"]="no-store, private"
    return response

GeminiHeader = Annotated[str, Header(alias="X-RF-Gemini-Key")]
ApifyHeader = Annotated[str, Header(alias="X-RF-Apify-Token")]
FreeHeader = Annotated[str, Header(alias="X-RF-Gemini-Free")]


class AccessRequest(BaseModel):
    code: str


@app.post("/api/access")
def access(body: AccessRequest):
    if len(body.code)>1024:
        raise HTTPException(400,"Code invalide.")
    return redeem(body.code.strip())


@app.get("/api/access/me")
def access_me(authorization: str = Header(default="")):
    subject=authorize(authorization)
    return {"role":"owner" if subject==OWNER else "guest"}


@app.post("/api/invitations")
def create_invitation(authorization: str = Header(default="")):
    if authorize(authorization)!=OWNER:
        raise HTTPException(403,"Seul le propriétaire peut créer des invitations.")
    code,expiry=issue("invite")
    return {"code":code,"expires":expiry}


def require_gemini(creds):
    if not creds.gemini:
        raise HTTPException(503,"Ajoute ta clé Gemini dans les réglages.")
    if not creds.gemini_free:
        raise HTTPException(503,"Mode zéro frais : confirme que ton projet Gemini est Free, sans facturation.")


@app.get("/")
@app.get("/health")
def health():
    return {"status": "ok", "service": "ReelFinder", "analysis": "smart-v2", "version": APP_VERSION}

@app.get("/api/config")
def config(authorization: str = Header(default=""), gemini: GeminiHeader="", apify: ApifyHeader="", free: FreeHeader=""):
    subject=authorize(authorization)
    creds=credentials(subject,gemini,apify,free)
    with provider_scope(creds):
        enabled = os.getenv("ENABLE_APIFY", "").lower() == "true" and bool(creds.apify)
        with lock:
            count=sum(time.time()-t<86400 for owner,t in starts if owner==subject)
        return {"gemini":bool(creds.gemini), "model":GEMINI_MODEL, "gemini_free_confirmed":creds.gemini_free,
                "instagram":enabled,"version":APP_VERSION,"shazamio":True,"role":"owner" if subject==OWNER else "guest",
                "gemini_usage":gemini_usage(),"analysis_count_24h":count,
                "apify_free":apify_free_status() if enabled else {"allowed":False,"reason":"Token Apify manquant ou collecte désactivée."}}


def release_resume(job):
    state = job.pop("resume", None)
    if state and isinstance(state.get("video"), DiskVideo):
        state["video"].close()


def prune_jobs(now):
    """Keep only two private continuation videos, expiring automatically after 30 minutes."""
    for key in list(jobs):
        j = jobs[key]
        if j["status"] != "running" and now - j["created"] > 3600:
            release_resume(j)
            del jobs[key]
        elif j.get("resume") and now >= j.get("expires", 0):
            release_resume(j)
            if j.get("result"):
                j["result"].update(can_continue=False,remaining=[])
        if key in jobs and j.get("inspection") and j["status"]!="running" and now>=j.get("inspection_until",0):
            j.pop("inspection",None)
    resumable = sorted((j for j in jobs.values() if j.get("resume")),key=lambda j:j["expires"],reverse=True)
    for j in resumable[MAX_RESUMES:]:
        release_resume(j)
        j["result"].update(can_continue=False,remaining=[])
    inspected=sorted((j for j in jobs.values() if j.get("inspection")),key=lambda j:j.get("inspection_until",0),reverse=True)
    for j in inspected[MAX_INSPECTIONS:]:
        j.pop("inspection",None)

def worker(id_, url=None, description="", video=None, state=None, mode="smart", creds=None):
    # Scope is reset even on failure; executor threads are reused.
    with provider_scope(creds or credentials(OWNER)):
        return _worker(id_,url,description,video,state,mode)

def _worker(id_, url=None, description="", video=None, state=None, mode="smart"):
    def progress(stage, sources):
        with lock:
            jobs[id_].update(stage=stage, sources=dict(sources))
    def inspect(kind, value):
        # Retain exact JPEG bytes, never the audio/video in this diagnostic.
        if kind=="frames":
            images=value["images"]
            if sum(len(image) for _,image in images)>MAX_INSPECTION_BYTES:
                value={**value,"images":[],"omitted":True}
        with lock:
            job=jobs[id_]
            job.setdefault("inspection",{})[kind]=value
            job["inspection_until"]=time.time()+RESUME_TTL
            prune_jobs(time.time())
    try:
        result = continue_analysis(state,progress,inspect) if state else analyze(url, description, video, progress,inspect,mode=mode)
        resume = result.pop("_resume",None)
        tracks=result["tracks"]
        if tracks:
            progress("Vérification catalogue et liens Spotify",result["sources"])
            enrich_tracks(tracks)
            for track in tracks:
                groups=set()
                for source in track["sources"]:
                    groups.add("empreinte" if source in ("shazam","audio") else "visuel" if source in ("texte","pochette") else source)
                track["agreement"]=len(groups)
                track["source_conflict"]=track.get("evidence","").startswith("Artistes proposés contradictoires") or any(words(other["title"])==words(track["title"]) and words(other["artist"]) and words(track["artist"]) and not equivalent_artists(other["artist"],track["artist"]) and not (other.get("mbid") and other.get("mbid")==track.get("mbid")) and not (other.get("spotify_url") and other.get("spotify_url")==track.get("spotify_url")) for other in tracks)
            result["sources"]["catalog"]=f'{sum(t.get("catalog_status")=="verified" for t in tracks)}/{len(tracks)} titre(s) vérifié(s) · {sum(bool(t.get("spotify_url")) for t in tracks)} lien(s) Spotify'
        else:
            result["sources"]["catalog"]="aucun titre à vérifier"
        result["gemini_usage"]=gemini_usage()
        # Operational diagnosis only: no Reel URL, music titles, provider responses or secrets.
        logging.getLogger("uvicorn.error").info(
            "ReelFinder job=%s outcome=%s media=%s tracks=%d",
            id_, result.get("outcome","unknown"), result.get("media_status","unknown"), len(tracks))
        with lock:
            job = jobs[id_]
            job.update(status="done", stage="Analyse incomplète" if result.get("outcome")=="incomplete" else "Analyse terminée", result=result, sources=result["sources"], created=time.time())
            if job.get("inspection"):
                job["inspection_until"]=time.time()+RESUME_TTL
                result["inspection_until"]=job["inspection_until"]
            if resume:
                job.update(resume=resume, expires=time.time()+RESUME_TTL)
                result["continue_until"] = job["expires"]
            prune_jobs(time.time())
    except Exception as exc:
        pause=quota_pause(exc)
        if pause:
            with lock:
                jobs[id_].update(status="blocked",stage=pause["reason"],quota_pause=pause,gemini_usage=gemini_usage(),created=time.time())
            return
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
                description: str = Form(default=""), mode: str = Form(default="smart"),
                gemini: GeminiHeader="", apify: ApifyHeader="", free: FreeHeader=""):
    subject=authorize(authorization)
    creds=credentials(subject,gemini,apify,free)
    if mode not in ("quick","smart","deep"):
        raise HTTPException(400,"Mode d'analyse invalide.")
    require_gemini(creds)
    if url.strip() and not creds.apify and not video and not description.strip():
        raise HTTPException(503,"Ajoute ton token Apify dans les réglages pour analyser un lien Instagram.")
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
        directory = TemporaryDirectory(prefix="reelfinder-upload-")
        path = Path(directory.name) / "reel.mp4"
        transferred = False
        try:
            if video.content_type not in ("video/mp4", "video/quicktime", "application/octet-stream"):
                raise HTTPException(400, "Choisis une vidéo MP4 ou MOV.")
            size = 0
            with path.open("wb") as target:
                while True:
                    chunk = await video.read(min(VIDEO_CHUNK, MAX_VIDEO + 1 - size))
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_VIDEO:
                        raise HTTPException(413, "Vidéo trop volumineuse (100 Mo maximum).")
                    target.write(chunk)
            with path.open("rb") as source:
                header = source.read(12)
            if len(header) < 12 or header[4:8] != b"ftyp":
                raise HTTPException(400, "Vidéo MP4/MOV invalide.")
            mime = "video/quicktime" if video.content_type == "video/quicktime" else "video/mp4"
            if size <= MEMORY_VIDEO_LIMIT:
                media = (path.read_bytes(), mime)
            else:
                media = DiskVideo(directory,path,mime,size)
                transferred = True
        finally:
            await video.close()
            if not transferred:
                directory.cleanup()
    with lock:
        now = time.time()
        prune_jobs(now)
        starts[:] = [(owner,t) for owner,t in starts if now - t < 86400]
        if any(j["status"] == "running" for j in jobs.values()):
            if isinstance(media, DiskVideo):
                media.close()
            raise HTTPException(409, "Une analyse est déjà en cours.")
        id_ = secrets.token_urlsafe(24)
        jobs[id_] = {"status":"running", "stage":"Démarrage", "sources":{}, "created":now, "url":canonical,"mode":mode,"owner":subject}
        starts.append((subject,now))
    executor.submit(worker, id_, canonical, description, media, mode=mode, creds=creds)
    return {"id": id_, "url": canonical}

@app.post("/api/jobs/{job_id}/continue", status_code=202)
def continue_job(job_id: str, authorization: str = Header(default=""), gemini: GeminiHeader="", apify: ApifyHeader="", free: FreeHeader=""):
    subject=authorize(authorization)
    creds=credentials(subject,gemini,apify,free)
    require_gemini(creds)
    with lock:
        prune_jobs(time.time())
        job = jobs.get(job_id)
        if not job or job.get("owner",OWNER)!=subject or not job.get("resume"):
            raise HTTPException(404,"Analyse complémentaire expirée ou indisponible. Relance le Reel si nécessaire.")
        if any(j["status"] == "running" for j in jobs.values()):
            raise HTTPException(409,"Une analyse est déjà en cours.")
        state = job.pop("resume")
        # A continuation is one bounded extra pass, not a new Instagram extraction.
        job["result"].update(can_continue=False,remaining=[])
        job.update(status="running",stage="Analyse complémentaire",sources=dict(state["sources"]),created=time.time())
        url = job["url"]
    executor.submit(worker,job_id,state=state,creds=creds)
    return {"id":job_id,"url":url}


class CatalogBatch(BaseModel):
    tracks: list[dict]


@app.post("/api/catalog")
def verify_catalogue(batch: CatalogBatch, authorization: str = Header(default="")):
    authorize(authorization)
    if not 1<=len(batch.tracks)<=6:
        raise HTTPException(400,"Vérifie au maximum 6 morceaux à la fois.")
    tracks=[]
    for t in batch.tracks:
        title=t.get("title")
        artist=t.get("artist","")
        if not isinstance(title,str) or not isinstance(artist,str) or not 1<=len(title.strip())<=180 or len(artist)>180:
            raise HTTPException(400,"Titre ou artiste invalide.")
        album=t.get("album_hint","")
        tracks.append({"title":title.strip(),"artist":artist.strip(),"album_hint":album.strip()[:180] if isinstance(album,str) else ""})
    return {"tracks":enrich_tracks(tracks,limit=6)}

@app.get("/api/jobs/{job_id}")
def get_job(job_id: str, authorization: str = Header(default="")):
    subject=authorize(authorization)
    with lock:
        prune_jobs(time.time())
        if job_id not in jobs or jobs[job_id].get("owner",OWNER)!=subject:
            raise HTTPException(404, "Analyse expirée ou serveur redémarré. Relance le Reel.")
        return {k:v for k,v in jobs[job_id].items() if k not in ("created","resume","expires","inspection","inspection_until","owner")}


@app.get("/api/jobs/{job_id}/inspection")
def get_inspection(job_id: str, authorization: str = Header(default="")):
    subject=authorize(authorization)
    with lock:
        prune_jobs(time.time())
        job=jobs.get(job_id)
        if not job or job.get("owner",OWNER)!=subject or not job.get("inspection"):
            raise HTTPException(404,"Aperçu expiré ou indisponible. Relance le Reel pour le recréer.")
        inspection=dict(job["inspection"])
        frame_data=dict(inspection.get("frames",{}))
        frames=frame_data.pop("images",[])
    inspection["frames"]={**frame_data,"images":[{"seconds":seconds,
        "jpeg":base64.b64encode(image).decode("ascii")} for seconds,image in frames]}
    return JSONResponse(inspection,headers={"Cache-Control":"no-store, private"})
