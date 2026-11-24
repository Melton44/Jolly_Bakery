"""
Request timing, so slow pages can be measured instead of guessed at.

For every /api request this adds two response headers you can see in the browser
(DevTools -> Network -> click a request -> Timing / Headers):
    Server-Timing: total;dur=412.0, db;dur=380.5     how long the server took, and how much of that was the database
    X-DB-Queries: 164                                 how many database queries the request made

and prints a line in the Flask console for every slow request (default: 250 ms or more):
    [perf] SLOW GET /api/payroll/Sales/2026/11 -> 200 in 412 ms (db 380 ms over 164 queries)

Settings (environment variables):  SLOW_REQUEST_MS=250   PERF_LOG=1 (print every request)
"""
import os
import time

from flask import g, has_request_context, request
from sqlalchemy import event
from sqlalchemy.engine import Engine

SLOW_MS = float(os.getenv('SLOW_REQUEST_MS', '250'))
LOG_ALL = os.getenv('PERF_LOG') == '1'
_listeners_installed = False


def install_timing(app):
    global _listeners_installed
    if not _listeners_installed:
        @event.listens_for(Engine, 'before_cursor_execute')
        def _query_start(conn, cursor, statement, parameters, context, executemany):
            context._perf_t0 = time.perf_counter()

        @event.listens_for(Engine, 'after_cursor_execute')
        def _query_end(conn, cursor, statement, parameters, context, executemany):
            if has_request_context():
                g.db_ms = getattr(g, 'db_ms', 0.0) + (time.perf_counter() - context._perf_t0) * 1000
                g.db_queries = getattr(g, 'db_queries', 0) + 1

        _listeners_installed = True

    @app.before_request
    def _request_start():
        g.req_t0 = time.perf_counter()
        g.db_ms = 0.0
        g.db_queries = 0

    @app.after_request
    def _request_end(response):
        t0 = g.get('req_t0')
        if t0 is None or not request.path.startswith('/api/'):
            return response
        total = (time.perf_counter() - t0) * 1000
        db_ms = g.get('db_ms', 0.0)
        queries = g.get('db_queries', 0)
        response.headers['Server-Timing'] = f'total;dur={total:.1f}, db;dur={db_ms:.1f}'
        response.headers['X-DB-Queries'] = str(queries)
        if LOG_ALL or total >= SLOW_MS:
            tag = 'SLOW ' if total >= SLOW_MS else ''
            print(f'[perf] {tag}{request.method} {request.path} -> {response.status_code} '
                  f'in {total:.0f} ms (db {db_ms:.0f} ms over {queries} queries)')
        return response