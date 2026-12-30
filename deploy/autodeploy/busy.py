"""Runs inside the app container: prints what is being worked on for people right now, nothing when the services may restart."""
import asyncio
import os
import time
from pathlib import Path

now, found = time.time(), []
root = Path(os.environ.get("JOBS_DIR", "/app/job_data"))
beats = 0
for folder, dirs, files in os.walk(root):
    fresh = 45 if os.path.basename(folder) == ".busy" else 150             # chat work beats every 4 s, films and long videos more slowly
    for name in files if os.path.basename(folder) == ".busy" else [f for f in files if f == ".alive"]:
        try: beats += now - os.stat(os.path.join(folder, name)).st_mtime < fresh
        except OSError: pass
if beats: found.append(f"{beats} running piece(s) of work")

from app.celery_app import celery
active = celery.control.inspect(timeout=5).active() or {}
tasks = sum(len(v) for v in active.values())
if tasks: found.append(f"{tasks} worker task(s)")


async def rows():
    import asyncpg
    db = await asyncpg.connect(os.environ["DATABASE_URL"].replace("+asyncpg", ""), timeout=10)
    try:
        # A row nobody has touched for an hour is a leftover of a crash, not work.
        for table, states in (("studio_agent_runs", ["queued", "running"]), ("studio_projects", ["queued", "running", "rendering", "generating", "processing"])):
            n = await db.fetchval(f"select count(*) from {table} where status = any($1::text[]) and updated_at > now() - interval '1 hour'", states)
            if n: found.append(f"{n} in {table}")
    finally:
        await db.close()

asyncio.run(rows())
print(", ".join(found))
