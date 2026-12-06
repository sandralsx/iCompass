"""Run the same bounded public-page refresh as the service maintenance loop."""

import asyncio, os, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / 'backend/.env')
from app.program_catalog import ProgramCatalog
from app.workflow_web import fetch_page

url = os.getenv('CATALOG_DATABASE_URL')
if not url:
    raise SystemExit('Set CATALOG_DATABASE_URL to the existing shared catalogue URL.')
store = ProgramCatalog(url, seed=False)
try:
    print(asyncio.run(store.revalidate_due(fetch_page)))
finally:
    store.close()
