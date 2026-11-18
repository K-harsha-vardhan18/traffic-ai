from fastapi import FastAPI

app = FastAPI(title="Predictive Traffic Management System", version="0.1.0")

@app.get("/healthz")
def health() -> dict[str, str]:
    """Process liveness only; does not claim database or pipeline readiness."""
    return {"status": "ok"}
