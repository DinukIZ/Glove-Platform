"""Start the ItZorix Industrial AI Platform locally:  python run.py  →  http://localhost:8080"""
import os
import uvicorn

if __name__ == "__main__":
    host = os.environ.get("ITZORIX_HOST", "127.0.0.1")
    port = int(os.environ.get("ITZORIX_PORT", "8080"))
    print(f"ItZorix Industrial AI Platform → http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}")
    uvicorn.run("app.main:app", host=host, port=port, log_level="warning")
