"""FTS5 query helpers shared by the notes and documents search."""

from __future__ import annotations


def prefix_phrase(query: str) -> str:
    """`query` as one FTS5 phrase with prefix matching: `"<query>"*`.

    A `"` inside the query is doubled, which is how FTS5 escapes it inside a
    string. Left as is, it ended the phrase early and the rest of the query
    became FTS syntax (`a" b:c` -> no such column: b), a 500 whose driver
    message carried the user's words into the server log.
    """
    return '"' + query.replace('"', '""') + '"*'
