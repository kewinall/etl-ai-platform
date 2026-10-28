from fastapi import FastAPI

app = FastAPI(title="ETL AI Platform", version="0.1.0")


@app.get("/api/health/live", tags=["health"])
def liveness() -> dict[str, str]:
    return {"status": "ok"}
