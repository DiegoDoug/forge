"""Agent Sessions broker (docs/designs/agent-home-base.md).

``service`` is the package's only public module. ``_events``, ``_hosts``,
``_http`` and, from T6, ``_scrub`` are private: importing them from outside
this package fails the isolation test (Invariant 7).
"""
