"""Logging filters that keep request query strings out of server logs.

Search fields send the user's query as `?q=...`, and a pasted value can be a
token or a connection string. uvicorn's access logger records the full path
with its query string, so `StripQueryFilter` rewrites that path to the bare
path before the record is formatted. It is installed on `uvicorn.access` by
the log-config file (`app/core/logging.json`) that the backend's uvicorn
command passes with `--log-config`; a filter added at app import could be
replaced by uvicorn's own logger setup.
"""

from __future__ import annotations

import logging


def strip_query(path: str) -> str:
    """`/api/search?q=secret` -> `/api/search`."""
    return path.split("?", 1)[0]


class StripQueryFilter(logging.Filter):
    """Drops the query string from uvicorn access-log records.

    uvicorn logs `'%s - "%s %s HTTP/%s" %d'` with args
    `(client_addr, method, full_path, http_version, status_code)`.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            record.args = (*args[:2], strip_query(args[2]), *args[3:])
        return True
