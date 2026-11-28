from fastapi import FastAPI

from jarvis_core.schemas import TaskRecord, TaskRequest

app = FastAPI(
    title="JARVIS 2030 Core API",
    version="0.1.0",
    description="Initial control-plane API. Tool execution is intentionally not exposed yet.",
)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "jarvis-core-api"}


@app.get("/v1/system", tags=["system"])
async def system_info() -> dict[str, str]:
    return {"name": "JARVIS 2030", "stage": "foundation", "execution": "disabled"}


@app.post("/v1/tasks", response_model=TaskRecord, status_code=202, tags=["tasks"])
async def submit_task(request: TaskRequest) -> TaskRecord:
    """Accept a goal without executing it. Persistent orchestration comes later."""
    return TaskRecord(goal=request.goal)
