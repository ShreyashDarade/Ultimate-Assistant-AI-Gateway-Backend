"""Gunicorn settings. Run with: gunicorn -c gunicorn.conf.py "app.main:create_app()" """

import os
import shutil
import tempfile

# Set before the app is imported: prometheus_client reads it at import time.
_metrics_dir = os.environ.setdefault(
    "PROMETHEUS_MULTIPROC_DIR", os.path.join(tempfile.gettempdir(), "prometheus")
)
os.makedirs(_metrics_dir, exist_ok=True)

bind = "0.0.0.0:8000"
worker_class = "uvicorn.workers.UvicornWorker"
workers = int(os.environ.get("WORKERS", "4"))
accesslog = "-"
# Model calls can take two minutes; let them finish when an instance is replaced.
graceful_timeout = 120
timeout = 120


def on_starting(server):
    # Counters left by a previous run would be added to this one.
    shutil.rmtree(_metrics_dir, ignore_errors=True)
    os.makedirs(_metrics_dir, exist_ok=True)


def child_exit(server, worker):
    from prometheus_client import multiprocess

    multiprocess.mark_process_dead(worker.pid)
