"""Background worker: python -m app.worker

One job at a time. Re-renders after an edit go first, because somebody is waiting for them;
then new videos; then old source files are removed.
"""
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

from clipper import config, media
from clipper.pipeline import analyse
from clipper.render import render

from . import db

KEEP_SOURCE_DAYS = float(os.environ.get("KEEP_SOURCE_DAYS", "3"))


def render_clip(clip) -> None:
    with db.conn() as c:
        source = Path(c.execute("SELECT source FROM videos WHERE id=?", (clip["video_id"],)).fetchone()["source"] or "")
    if not source.is_file():
        raise RuntimeError("the source video was already removed")
    folder = config.DATA_DIR / "clips" / str(clip["id"])
    file = render(source, json.loads(clip["parts"]), folder / f"r{clip['revision']}.mp4", json.loads(clip["cues"]),
                  clip["title"], json.loads(clip["layout"]) if clip["layout"] else None)
    with db.conn() as c:
        # Edited while rendering? Then the revision has moved on, this file is stale and the clip stays queued.
        fresh = c.execute("UPDATE clips SET render_status='ready', render_error=NULL, file=? WHERE id=? AND revision=?",
                          (str(file), clip["id"], clip["revision"])).rowcount
    for old in folder.glob("r*.mp4"):
        if fresh and old != file:
            old.unlink(missing_ok=True)


def process_video(video) -> None:
    vid = video["id"]

    def step(name, message):
        with db.conn() as c:
            c.execute("UPDATE videos SET step=?, message=? WHERE id=?", (name, message, vid))
        db.log(name.upper(), f"video #{vid}: {message}")

    source, moments = analyse(video["input"], config.DATA_DIR / "jobs" / str(vid), step)
    layout = db.get_setting("default_layout")
    now = time.time()
    with db.conn() as c:
        for m in moments:
            c.execute("""INSERT INTO clips (video_id, kind, parts, words, cues, layout, title, reason, score,
                         editor_score, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                      (vid, m["kind"], json.dumps(m["parts"]), json.dumps(m["words"], ensure_ascii=False),
                       json.dumps(m["cues"], ensure_ascii=False), json.dumps(layout) if layout else None,
                       m["title"], m["reason"], m["score"], m.get("editor_score"), now))
        c.execute("UPDATE videos SET status='done', step='done', source=?, duration=?, finished_at=? WHERE id=?",
                  (str(source), media.duration(source), now, vid))


def next_job(table, column, busy, order):
    with db.conn() as c:
        row = c.execute(f"SELECT * FROM {table} WHERE {column}='queued' ORDER BY {order} LIMIT 1").fetchone()
        if row:
            c.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (busy, row["id"]))
        return row


def run_once() -> bool:
    """Do one job. False when the queue is empty."""
    clip = next_job("clips", "render_status", "rendering", "revision DESC, id")
    if clip:
        try:
            render_clip(clip)
            db.log("RENDER", f"clip #{clip['id']} is ready (revision {clip['revision']})")
        except Exception as e:  # noqa: BLE001 - one bad clip must not stop the queue
            with db.conn() as c:
                c.execute("UPDATE clips SET render_status='failed', render_error=? WHERE id=? AND revision=?",
                          (str(e)[:500], clip["id"], clip["revision"]))
            db.log("ERROR", f"clip #{clip['id']}: {e}")
        return True
    video = next_job("videos", "status", "running", "id")
    if video:
        try:
            process_video(video)
        except Exception as e:  # noqa: BLE001
            with db.conn() as c:
                c.execute("UPDATE videos SET status='failed', error=?, finished_at=? WHERE id=?",
                          (str(e)[:500], time.time(), video["id"]))
            db.log("ERROR", f"video #{video['id']}: {e}")
            traceback.print_exc()
        return True
    return False


def cleanup() -> None:
    """Remove source videos after KEEP_SOURCE_DAYS. Finished clips stay."""
    with db.conn() as c:
        old = c.execute("SELECT id, source FROM videos WHERE source IS NOT NULL AND finished_at < ?",
                        (time.time() - KEEP_SOURCE_DAYS * 86400,)).fetchall()
        for v in old:
            if config.DATA_DIR in Path(v["source"]).parents:
                Path(v["source"]).unlink(missing_ok=True)
            shutil.rmtree(config.DATA_DIR / "jobs" / str(v["id"]), ignore_errors=True)
            c.execute("UPDATE videos SET source=NULL WHERE id=?", (v["id"],))


def main(once: bool = False) -> None:
    db.init()
    with db.conn() as c:            # a restart puts unfinished jobs back in the queue
        c.execute("UPDATE clips SET render_status='queued' WHERE render_status='rendering'")
        c.execute("UPDATE videos SET status='queued' WHERE status='running'")
    db.log("WORKER", "started" + (" in test mode, no AI" if config.MOCK_AI else ""))
    last_cleanup = 0.0
    while True:
        if run_once():
            continue
        if time.time() - last_cleanup > 3600:
            cleanup()
            last_cleanup = time.time()
        if once:
            return
        time.sleep(2)


if __name__ == "__main__":
    main(once="--once" in sys.argv)
