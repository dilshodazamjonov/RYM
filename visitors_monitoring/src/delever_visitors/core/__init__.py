"""Cross-cutting foundation: settings, logging and application errors.

`core.errors` is dependency-free and may be imported by the domain layer.
`core.settings` and `core.logging_config` are application wiring and must not
be imported by `domain`.
"""
