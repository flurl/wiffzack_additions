from collections.abc import Iterable
import logging
from typing import Any, LiteralString
import pymssql

logger = logging.getLogger(__name__)


def render_query(query: str, params: Iterable[Any] = ()) -> str:
    """
    Human-readable form of a parameterized query for logs and mails.
    Only for display: the database always gets the query and parameters separately.
    """
    def literal(value: Any) -> str:
        if value is None:
            return "NULL"
        if isinstance(value, str):
            return "'" + value.replace("'", "''") + "'"
        return str(value)

    parts: list[str] = " ".join(query.split()).split("%s")
    values: list[Any] = list(params)
    text: str = parts[0]
    for index, part in enumerate(parts[1:]):
        text += (literal(values[index]) if index < len(values) else "%s") + part
    return text


class DatabaseConnection:
    """Handles the low-level connection and transaction management with the database."""

    def __init__(self) -> None:
        self.connection: pymssql.Connection | None = None
        self.cursor: pymssql.Cursor | None = None

    def connect_to_database(self, server: str, username: str, password: str, database: str) -> None:
        self.connection = pymssql.connect(server=server, user=username,
                                          password=password, database=database, tds_version=r"7.0")
        if not self.connection:
            raise ConnectionError(
                f"Failed to connect to database {database} on {server}")
        self.cursor = self.connection.cursor()
        if not self.cursor:
            raise ConnectionError(
                "Failed to create a cursor for the database connection.")

    def close(self) -> None:
        """Closes the database connection and cursor."""
        if self.cursor:
            self.cursor.close()
            self.cursor = None
        if self.connection:
            self.connection.close()
            self.connection = None

    def execute_query(self, query: LiteralString, params: Iterable[Any] = ()) -> list[tuple[Any, ...]] | None:
        """Executes a SQL query and returns the result."""
        if self.cursor is None:
            raise ConnectionError(
                "Database cursor is not initialized. Call connect_to_database first.")
        try:
            self.cursor.execute(query, params)
            try:
                return self.cursor.fetchall()
            # Handles cases where statement has no resultset (e.g. INSERT, UPDATE)
            except pymssql.OperationalError:
                return None
            except Exception:
                logger.error(
                    f"Error fetching results for query: {query} with params: {params}.", exc_info=True)
                raise
        except Exception:
            logger.error(
                f"Error executing query: {query} with params: {params}.", exc_info=True)
            raise

    def execute_write(self, query: LiteralString, params: Iterable[Any] = (), *,
                      dry_run: bool) -> list[tuple[Any, ...]] | None:
        """
        Executes a writing statement, or with ``dry_run`` only logs it (nothing is sent to the
        database). The caller is responsible for commit/rollback.
        """
        if dry_run:
            logger.info(f"DRY-RUN, not executed: {render_query(query, params)}")
            return None
        logger.info(f"Executing: {render_query(query, params)}")
        return self.execute_query(query, params)

    def commit(self) -> None:
        assert self.connection is not None, "Connection is not initialized."
        self.connection.commit()

    def rollback(self) -> None:
        assert self.connection is not None, "Connection is not initialized."
        self.connection.rollback()
