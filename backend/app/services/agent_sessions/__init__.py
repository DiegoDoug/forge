"""Agent Sessions broker (docs/designs/agent-home-base.md).

``service`` is the package's only public module. ``_events``, and from T5/T6
``_http`` and ``_scrub``, are private: importing them from outside this
package fails the isolation test (Invariant 7).
"""
