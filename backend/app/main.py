from fastapi import FastAPI


app = FastAPI(title="NexusAI")


@app.get("/health")
def health():
    return {"status" : "ok"}