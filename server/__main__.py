"""python -m server  starts the demo server on port 8000"""
import os

import uvicorn

uvicorn.run("server.app:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")), log_level="warning")
