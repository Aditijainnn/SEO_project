"""In-process background jobs. State lives in the reports table, so the UI just polls.

Jobs run on a thread pool inside the web process. Run gunicorn with a single worker and
several threads (see Dockerfile); a restart marks interrupted reports as FAILED.
"""
import json
import logging
from concurrent.futures import ThreadPoolExecutor

from . import db
from .llm import LLMError
from .utils import utcnow_iso

log = logging.getLogger(__name__)

_ALLOWED = {"status", "progress", "current_step", "result", "error"}


class JobRunner:
    def __init__(self, db_path, workers=4, sync=False):
        self.db_path = db_path
        self.sync = sync
        self.pool = None if sync else ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="job")

    def submit(self, report_id, fn):
        if self.sync:
            self._run(report_id, fn)
        else:
            self.pool.submit(self._run, report_id, fn)

    def _update(self, conn, report_id, **fields):
        cols = [k for k in fields if k in _ALLOWED]
        sql = "UPDATE reports SET " + ", ".join(f"{c} = ?" for c in cols) + ", updated_at = ? WHERE id = ?"
        conn.execute(sql, [fields[c] for c in cols] + [utcnow_iso(), report_id])
        conn.commit()

    def _run(self, report_id, fn):
        conn = db.connect(self.db_path)
        try:
            self._update(conn, report_id, status="PROCESSING", progress=5, current_step="Starting")

            def progress(pct, step):
                self._update(conn, report_id, progress=max(0, min(99, int(pct))), current_step=step)

            result = fn(progress)
            self._update(conn, report_id, status="COMPLETED", progress=100, current_step="Done",
                         result=json.dumps(result), error=None)
        except LLMError as exc:
            self._update(conn, report_id, status="FAILED", current_step="Failed", error=str(exc))
        except Exception:
            log.exception("Report %s failed", report_id)
            self._update(conn, report_id, status="FAILED", current_step="Failed",
                         error="Something went wrong while building this report. Try again.")
        finally:
            conn.close()
