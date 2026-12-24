"""The app."""

import os

from fastapi import FastAPI

app = FastAPI(title=os.environ["APP_TITLE"])
