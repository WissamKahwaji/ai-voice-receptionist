# prompts/

Versioned system prompts live here as plain files (Phase 1), e.g. `receptionist.v1.md`.

Why files and not Python strings: a prompt change is a behaviour change, so it
deserves its own diff, its own review, and a version number we can log on every
call trace. When an eval score moves, we can tell which prompt version moved it.
