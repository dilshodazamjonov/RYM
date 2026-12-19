"""PostgreSQL persistence: SQLAlchemy 2 (async) with psycopg 3.

Importing these modules never opens a connection; engines are created
explicitly by `engine.Database` from an application entry point.
Alembic (`visitors_monitoring/migrations/`) is the only schema authority: no
module here calls `create_all`.
"""
