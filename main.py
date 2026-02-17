import os
import uvicorn
import yt_dlp
from fastapi import FastAPI, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from typing import Optional
import shutil
import logging
from starlette.websockets import WebSocket, WebSocketDisconnect

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI()

# Check for FFmpeg
if not shutil.which("ffmpeg"):
    logger.warning("FFmpeg not found in PATH! Merging video+audio will fail.")

# Create downloads directory if it doesn't exist
DOWNLOAD_DIR = "downloads"
if not os.path.exists(DOWNLOAD_DIR):
    os.makedirs(DOWNLOAD_DIR)

# Mount templates
templates = Jinja2Templates(directory="templates")

class VideoInfo(BaseModel):
    url: str

@app.get("/", response_class=HTMLResponse)
async def read_root(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return HTMLResponse("")

# Dummy WebSocket endpoint to silence legacy frontend errors
@app.websocket("/ws/progress")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass

@app.post("/info")
async def get_video_info(video: VideoInfo):
    """
    Fetches metadata for a given YouTube URL.
    Returns: Title, Thumbnail, Duration, Views, and Available Formats.
    """
    try:
        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(video.url, download=False)
            
            # Extract relevant formats (mp4 video with audio, or separate streams)
            formats = []
            seen_resolutions = set()
            
            # Simple logic to filter useful formats for the user
            for f in info.get('formats', []):
                # We want video files that are mp4 and have a resolution
                if f.get('vcodec') != 'none' and f.get('height'):
                    res = f"{f.get('height')}p"
                    if res not in seen_resolutions:
                        formats.append({
                            'format_id': f['format_id'],
                            'resolution': res,
                            'ext': f['ext'],
                            'note': f.get('format_note', '')
                        })
                        seen_resolutions.add(res)
            
            # Sort formats by height (resolution) descending
            formats.sort(key=lambda x: int(x['resolution'][:-1]) if x['resolution'][:-1].isdigit() else 0, reverse=True)

            return JSONResponse(content={
                "status": "success",
                "title": info.get('title'),
                "thumbnail": info.get('thumbnail'),
                "duration": info.get('duration_string'),
                "views": info.get('view_count'),
                "formats": formats
            })

    except Exception as e:
        logger.error(f"Info fetch failed: {str(e)}")
        return JSONResponse(content={"status": "error", "message": str(e)}, status_code=500)

import uuid
from fastapi import BackgroundTasks

# Store active jobs: job_id -> {status, progress, speed, eta, filename, error}
jobs = {}

def progress_hook(d, job_id):
    if d['status'] == 'downloading':
        try:
            p = d.get('_percent_str', '0%').replace('%','')
            speed = d.get('_speed_str', '0 B/s')
            eta = d.get('_eta_str', '00:00')
            jobs[job_id].update({
                'status': 'downloading',
                'progress': float(p),
                'speed': speed,
                'eta': eta,
                'current_task': 'Downloading video data'
            })
        except:
            pass
    elif d['status'] == 'finished':
        jobs[job_id].update({
            'status': 'processing',
            'progress': 100,
            'current_task': 'Merging audio/video'
        })

def run_download_task(job_id: str, url: str, type: str, quality: str):
    logger.info(f"Task started: {job_id}")
    try:
        # Define hook closure to capture job_id
        def hook(d):
            progress_hook(d, job_id)

        ydl_opts = {
            'outtmpl': f'{DOWNLOAD_DIR}/%(id)s - %(title)s.%(ext)s',
            'noplaylist': True,
            'restrictfilenames': True,
            'progress_hooks': [hook],
            'overwrites': False,
            # Prefer Node (if available). Installing a JS runtime (node/deno) is recommended.
            'js_runtimes': {'node': {'path': None}},
        }

        if type == "audio":
            ydl_opts.update({
                'format': 'bestaudio/best',
                'postprocessors': [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }],
            })
        else:
            # Video: Force H.264 (avc1) + AAC
            format_spec = f"bestvideo[vcodec^=avc]+bestaudio[acodec^=mp4a]/best[ext=mp4]/best"
            if quality != "best" and quality != "best_video" and quality.endswith("p"):
                target_height = quality.replace('p', '')
                if target_height.isdigit():
                     format_spec = f"bestvideo[height<={target_height}][vcodec^=avc]+bestaudio[acodec^=mp4a]/best[height<={target_height}][ext=mp4]/best"

            ydl_opts.update({
                'format': format_spec,
                'merge_output_format': 'mp4',
            })

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            # First, extract metadata to compute the expected filename and avoid re-downloading
            info = ydl.extract_info(url, download=False)
            predicted = ydl.prepare_filename(info)
            if type == "audio":
                base, _ = os.path.splitext(predicted)
                predicted = base + ".mp3"

            if os.path.exists(predicted):
                jobs[job_id].update({
                    'status': 'completed',
                    'progress': 100,
                    'filename': os.path.basename(predicted),
                    'current_task': 'Already downloaded'
                })
                logger.info(f"Task finished: {job_id} -> {predicted} (skipped, exists)")
                return

            # Not found locally: perform the actual download
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)
            if type == "audio":
                base, _ = os.path.splitext(filename)
                filename = base + ".mp3"

            # Final success update
            jobs[job_id].update({
                'status': 'completed',
                'progress': 100,
                'filename': os.path.basename(filename),
                'current_task': 'Done'
            })
            logger.info(f"Task finished: {job_id} -> {filename}")

    except Exception as e:
        logger.error(f"Task failed: {job_id} -> {str(e)}")
        jobs[job_id].update({
            'status': 'error',
            'error': str(e)
        })

@app.get("/status/{job_id}")
async def get_status(job_id: str):
    return JSONResponse(content=jobs.get(job_id, {'status': 'not_found'}))

@app.post("/download")
async def start_download(
    background_tasks: BackgroundTasks,
    url: str = Form(...), 
    type: str = Form("video"), 
    quality: str = Form("best"),
):
    job_id = str(uuid.uuid4())
    jobs[job_id] = {
        'status': 'starting', 
        'progress': 0, 
        'speed': '0 B/s', 
        'eta': '00:00',
        'current_task': 'Initializing...',
        'filename': None
    }
    
    background_tasks.add_task(run_download_task, job_id, url, type, quality)
    
    return JSONResponse(content={"status": "queued", "job_id": job_id})


@app.get('/files/{filename}')
async def serve_file(filename: str):
    # Prevent directory traversal
    base_dir = os.path.abspath(DOWNLOAD_DIR)
    full_path = os.path.abspath(os.path.normpath(os.path.join(base_dir, filename)))
    # Ensure the resulting path is inside the downloads directory
    try:
        if os.path.commonpath([base_dir, full_path]) != base_dir:
            raise HTTPException(status_code=400, detail='Invalid filename')
    except ValueError:
        # In case paths are on different drives or invalid
        raise HTTPException(status_code=400, detail='Invalid filename')

    if not os.path.exists(full_path):
        raise HTTPException(status_code=404, detail='File not found')

    return FileResponse(full_path, filename=os.path.basename(full_path))

if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
