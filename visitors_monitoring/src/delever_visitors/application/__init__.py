"""Application services: business operations and transaction boundaries.

Each public service method is one database transaction
(`async with session.begin()`), committed on success and rolled back on any
exception. Services receive a request-scoped `AsyncSession` and return domain
objects; they never return ORM records or raise HTTP errors.
"""
