"""Keeps this branch off the production Supabase project.

The production project holds the live study's data. Owner's instruction,
26 Dec 2026: the next-phase backend must not be able to talk to it. There is
deliberately no environment variable that switches this off. If the next study
phase is to use that database, the owner lifts the block here, in code.

`main` must not receive this as it is: the live server would refuse to start.
"""

PRODUCTION_PROJECT_REF = "mwiaqjjribxrywpmlkik"


def refuse_production(url: str) -> str:
    """Returns `url`, or raises if it points at the production project."""
    if PRODUCTION_PROJECT_REF in (url or "").lower():
        raise RuntimeError(
            "Refusing to use the production Supabase project (see core/supabase_guard.py)"
        )
    return url
