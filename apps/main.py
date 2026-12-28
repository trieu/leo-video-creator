from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="LEO Video Creator")
# Add the /api routes from README.md above this mount.
app.mount("/", StaticFiles(directory="web", html=True), name="web")
