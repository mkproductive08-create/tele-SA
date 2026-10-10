# gunicorn.conf.py — production WSGI config for Averis
# Usage: gunicorn -c gunicorn.conf.py server:app
#
# Install: pip install gunicorn
# Deploy behind Nginx with HTTPS. Set AVERIS_COOKIE_SECURE=1.

import multiprocessing
import os

# ── Binding ────────────────────────────────────────────────────────────────
bind            = os.environ.get("GUNICORN_BIND", "127.0.0.1:5000")

# ── Workers ────────────────────────────────────────────────────────────────
# (2 × CPU cores) + 1 is the standard formula for I/O-bound apps.
workers         = int(os.environ.get("WEB_CONCURRENCY", multiprocessing.cpu_count() * 2 + 1))
worker_class    = "sync"      # Use "gevent" if you add gevent to requirements

# ── Timeouts ───────────────────────────────────────────────────────────────
timeout         = 30          # Kill worker after 30 s of silence
graceful_timeout = 20         # Allow in-flight requests to finish on reload
keepalive       = 5

# ── Logging ────────────────────────────────────────────────────────────────
accesslog       = "logs/gunicorn-access.log"
errorlog        = "logs/gunicorn-error.log"
loglevel        = "info"
access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s "%(f)s" "%(a)s"'

# ── Security ───────────────────────────────────────────────────────────────
limit_request_line   = 4094
limit_request_fields = 100
forwarded_allow_ips  = os.environ.get("GUNICORN_FORWARDED_IPS", "127.0.0.1")
# Set to "*" only when Nginx is the trusted reverse proxy on the same machine.

# ── Process ────────────────────────────────────────────────────────────────
preload_app     = True        # Load the app once; fork workers (saves RAM)
proc_name       = "averis"
pidfile         = "/tmp/averis.pid"

# ── Hooks ──────────────────────────────────────────────────────────────────
def on_starting(server):
    server.log.info("Averis starting with %d workers", workers)

def worker_exit(server, worker):
    server.log.info("Worker %d exited", worker.pid)
