from asyncpg.exceptions import (
    InterfaceError,
    InternalClientError,
    PostgresError,
)
from sqlalchemy.exc import SQLAlchemyError

DATABASE_ERRORS = (
    SQLAlchemyError,
    PostgresError,
    InterfaceError,
    InternalClientError,
    OSError,
    TimeoutError,
)
