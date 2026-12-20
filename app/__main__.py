import os
import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host=os.getenv("SERVER__HOST", "127.0.0.1"),
                port=int(os.getenv("SERVER__PORT", "8001")), access_log=False)
