from __future__ import annotations

from typing import Any, Dict
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.deps import AppContainer, get_container
from app.graph.planner import plan_task_graph
from app.voice.stt import clean_dictation_text, transcribe_wispr_local, warmup_whisper_async, whisper_status

router = APIRouter(prefix="/api", tags=["voice-and-graph"])


class GraphRunRequest(BaseModel):
    command: str
    dry_run: bool = False
    source: str = "desktop"


class SpeakRequest(BaseModel):
    text: str


@router.get("/voice/status")
def voice_status(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.voice.status()


@router.post("/voice/warmup")
def voice_warmup() -> Dict[str, Any]:
    warmup_whisper_async()
    return {"ok": True, "whisper": whisper_status()}


@router.post("/voice/transcribe")
async def voice_transcribe(
    file: UploadFile = File(...),
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty audio upload.")
    suffix = ".webm"
    if file.filename and "." in file.filename:
        suffix = "." + file.filename.rsplit(".", 1)[-1].lower()
    # Offload CPU-bound STT inference to worker thread so /api/health never freezes.
    # Pass keyring-loaded Groq key & strict_gemini from settings (not just os.environ).
    return await run_in_threadpool(
        transcribe_wispr_local,
        data,
        suffix,
        groq_api_key=container.settings.groq_api_key,
        strict_gemini=container.settings.nexus_strict_gemini,
    )


@router.post("/voice/clean")
def voice_clean(payload: SpeakRequest) -> Dict[str, Any]:
    return {"raw": payload.text, "cleaned": clean_dictation_text(payload.text)}


@router.post("/voice/speak")
def voice_speak(payload: SpeakRequest, container: AppContainer = Depends(get_container)):
    wav = container.voice.synthesize_to_wav(payload.text)
    if wav is None or not wav.exists():
        raise HTTPException(status_code=503, detail="Offline TTS audio could not be generated on this host.")
    return FileResponse(str(wav), media_type="audio/wav")


@router.get("/graph/status")
def graph_status(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.graph.status()


@router.get("/graph/history")
def graph_history(container: AppContainer = Depends(get_container)):
    return container.graph.list_history()


@router.delete("/graph/history")
def graph_clear_history(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.graph.clear_history()


@router.post("/graph/plan")
def graph_plan(payload: GraphRunRequest, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return plan_task_graph(payload.command, llm=container.llm)


@router.post("/graph/run")
def graph_run(payload: GraphRunRequest, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.graph.run_command(payload.command, dry_run=payload.dry_run, source=payload.source)


@router.post("/graph/stop")
def graph_stop(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.graph.stop()
