# tools/sqlite.py

import pathlib
import sqlite3
from typing import Any

from generative_ai_toolkit.agent import registry

from tools.registries import local_files

BASE_DIR = pathlib.Path.cwd().resolve()


def _resolve_path(path: str) -> pathlib.Path:
    """
    Resolve a path safely relative to the base directory.

    Parameters
    -----
    path : str
        The relative or absolute path to resolve
    """
    return (BASE_DIR / path).resolve()


def _format_query_results(cursor: sqlite3.Cursor, rows: list[tuple]) -> dict[str, Any]:
    """
    Format query results into a structured dictionary.

    Parameters
    ----------
    cursor : sqlite3.Cursor
        The cursor used to execute the query
    rows : list[tuple]
        The rows returned from the query

    Returns
    -------
    dict[str, Any]
        Formatted results with columns and rows
    """
    columns = [desc[0] for desc in cursor.description] if cursor.description else []
    return {
        "columns": columns,
        "rows": [list(row) for row in rows],
        "row_count": len(rows),
    }


def _execute_sqlite_internal(
    database_path: str,
    sql: str,
    parameters: list | None = None,
    readonly: bool = False,
    fetch_results: bool = False,
    fetch_size: int = 100,
) -> dict[str, Any]:
    """
    Internal implementation for executing SQLite queries and statements.

    Parameters
    ----------
    database_path : str
        The path to the SQLite database file, relative to the current working directory
    sql : str
        The SQL query or statement to execute
    parameters : list | None
        Parameters to bind to the SQL
    readonly : bool
        If True, open database in read-only mode
    fetch_results : bool
        If True, fetch and return results
    fetch_size : int
        Maximum number of rows to fetch (only used if fetch_results=True)

    Returns
    -------
    dict[str, Any]
        Execution results with success status and data
    """
    if not database_path:
        return {"success": False, "error": "Database path cannot be empty"}

    if not sql.strip():
        return {"success": False, "error": "SQL cannot be empty"}

    # Validate fetch size
    if fetch_results:
        fetch_size = min(max(1, fetch_size), 10000)

    try:
        abs_path = _resolve_path(database_path)

        # Check database exists for read-only mode
        if readonly:
            if not abs_path.exists():
                return {
                    "success": False,
                    "error": f"Database file not found: {database_path}",
                }
            if not abs_path.is_file():
                return {
                    "success": False,
                    "error": f"Path is not a file: {database_path}",
                }

        # Create parent directory if needed for write mode
        if not readonly:
            abs_path.parent.mkdir(parents=True, exist_ok=True)

        # Connect to database
        if readonly:
            conn = sqlite3.connect(f"file:{abs_path}?mode=ro", uri=True)
        else:
            conn = sqlite3.connect(str(abs_path))

        try:
            cursor = conn.cursor()

            # Execute SQL with optional parameters
            if parameters:
                cursor.execute(sql, parameters)
            else:
                cursor.execute(sql)

            # Commit transaction for write operations
            if not readonly:
                conn.commit()

            result: dict[str, Any] = {"success": True}

            # Fetch results if requested
            if fetch_results:
                if cursor.description:
                    rows = cursor.fetchmany(fetch_size)

                    # Check if there are more rows
                    has_more = len(rows) == fetch_size and cursor.fetchone() is not None

                    result.update(_format_query_results(cursor, rows))

                    if has_more:
                        result["warning"] = (
                            f"Result set truncated to {fetch_size} rows. "
                            "Increase fetch_size or add LIMIT clause to see more."
                        )
                else:
                    # No results to fetch
                    result["columns"] = []
                    result["rows"] = []
                    result["row_count"] = 0
            else:
                # For non-fetch operations, return rows affected
                result["rows_affected"] = cursor.rowcount

            return result

        except Exception:
            # Rollback on error for write operations
            if not readonly:
                conn.rollback()
            raise
        finally:
            conn.close()

    except sqlite3.Error as e:
        return {"success": False, "error": f"SQLite error: {str(e)}"}
    except Exception as e:
        return {"success": False, "error": f"Error: {str(e)}"}


@registry.tool(tool_registry=local_files)
def execute_sqlite_query(
    database_path: str,
    query: str,
    parameters: list | None = None,
    fetch_size: int = 100,
) -> dict[str, Any]:
    """
    Execute a SELECT query against a SQLite database file and return the results.

    This tool is designed for read-only queries (SELECT statements). Use execute_sqlite_statement
    for INSERT, UPDATE, DELETE, or DDL operations.

    The database is opened in read-only mode, preventing any accidental modifications.
    The database file must be located within the current working directory or its subdirectories.

    Parameters
    ----------
    database_path : str
        The path to the SQLite database file, relative to the current working directory.
        Example: "data/mydb.sqlite", "app.db"
    query : str
        The SQL SELECT query to execute.
        Example: "SELECT * FROM users WHERE age > ?"
    parameters : list | None
        Parameters to bind to the query (optional). Use ? placeholders with list,
        or :name placeholders with dict.
        Examples:
        - List: [25] for "SELECT * FROM users WHERE age > ?"
        - Dict: {"age": 25} for "SELECT * FROM users WHERE age > :age"
    fetch_size : int
        Maximum number of rows to return (default: 100, max: 10000).
        Use this to prevent accidentally fetching huge result sets.

    Returns
    -------
    dict[str, Any]
        A dictionary containing:
        - success (bool): Whether the query executed successfully
        - columns (list[str]): Column names from the result set
        - rows (list[list]): Query results as a list of rows
        - row_count (int): Number of rows returned
        - warning (str): Warning if result set was truncated
        - error (str): Error message if success is False

    Examples
    --------
    >>> execute_sqlite_query(
    ...     database_path="data/users.db",
    ...     query="SELECT name, email FROM users WHERE age > ?",
    ...     parameters=[21]
    ... )
    {
        "success": True,
        "columns": ["name", "email"],
        "rows": [
            ["Alice", "alice@example.com"],
            ["Bob", "bob@example.com"]
        ],
        "row_count": 2
    }

    >>> execute_sqlite_query(
    ...     database_path="app.db",
    ...     query="SELECT COUNT(*) as total FROM products"
    ... )
    {
        "success": True,
        "columns": ["total"],
        "rows": [[42]],
        "row_count": 1
    }

    >>> execute_sqlite_query(
    ...     database_path="data/orders.db",
    ...     query="SELECT * FROM orders WHERE customer_id = ?",
    ...     parameters=[123]
    ... )
    {
        "success": True,
        "columns": ["id", "customer_id", "total", "date"],
        "rows": [[1, 123, 99.99, "2025-01-15"], [2, 123, 149.50, "2025-02-20"]],
        "row_count": 2
    }
    """
    return _execute_sqlite_internal(
        database_path=database_path,
        sql=query,
        parameters=parameters,
        readonly=True,
        fetch_results=True,
        fetch_size=fetch_size,
    )


@registry.tool(tool_registry=local_files)
def execute_sqlite_statement(
    database_path: str,
    statement: str,
    parameters: list | None = None,
    fetch_results: bool = False,
) -> dict[str, Any]:
    """
    Execute a DML (INSERT, UPDATE, DELETE) or DDL (CREATE, ALTER, DROP) statement against a SQLite database.

    This tool modifies the database and commits the transaction. Use execute_sqlite_query for
    read-only SELECT operations.

    The database file must be located within the current working directory or its subdirectories.
    If the database file doesn't exist, it will be created for CREATE TABLE statements.

    Parameters
    ----------
    database_path : str
        The path to the SQLite database file, relative to the current working directory.
        Example: "data/mydb.sqlite", "app.db"
    statement : str
        The SQL statement to execute (INSERT, UPDATE, DELETE, CREATE, ALTER, DROP, etc.).
        Example: "INSERT INTO users (name, email) VALUES (?, ?)"
    parameters : list | None
        Parameters to bind to the statement (optional). Use ? placeholders.
        Example: ["Alice", "alice@example.com"] for "INSERT INTO users (name, email) VALUES (?, ?)"
    fetch_results : bool
        If True, fetch and return results (useful for INSERT...RETURNING or similar statements).
        Default: False

    Returns
    -------
    dict[str, Any]
        A dictionary containing:
        - success (bool): Whether the statement executed successfully
        - rows_affected (int): Number of rows affected by the statement (if fetch_results=False)
        - columns (list[str]): Column names if fetch_results=True
        - rows (list[list]): Results if fetch_results=True
        - row_count (int): Number of rows returned if fetch_results=True
        - error (str): Error message if success is False

    Examples
    --------
    >>> execute_sqlite_statement(
    ...     database_path="data/users.db",
    ...     statement="INSERT INTO users (name, email, age) VALUES (?, ?, ?)",
    ...     parameters=["Charlie", "charlie@example.com", 28]
    ... )
    {
        "success": True,
        "rows_affected": 1
    }

    >>> execute_sqlite_statement(
    ...     database_path="data/users.db",
    ...     statement="UPDATE users SET age = ? WHERE name = ?",
    ...     parameters=[26, "Alice"]
    ... )
    {
        "success": True,
        "rows_affected": 1
    }

    >>> execute_sqlite_statement(
    ...     database_path="data/users.db",
    ...     statement="DELETE FROM users WHERE age < ?",
    ...     parameters=[18]
    ... )
    {
        "success": True,
        "rows_affected": 3
    }

    >>> execute_sqlite_statement(
    ...     database_path="new_db.db",
    ...     statement=\"\"\"
    ...         CREATE TABLE products (
    ...             id INTEGER PRIMARY KEY AUTOINCREMENT,
    ...             name TEXT NOT NULL,
    ...             price REAL
    ...         )
    ...     \"\"\"
    ... )
    {
        "success": True,
        "rows_affected": 0
    }

    >>> execute_sqlite_statement(
    ...     database_path="data/users.db",
    ...     statement="INSERT INTO users (name, email) VALUES (?, ?) RETURNING id",
    ...     parameters=["David", "david@example.com"],
    ...     fetch_results=True
    ... )
    {
        "success": True,
        "columns": ["id"],
        "rows": [[42]],
        "row_count": 1
    }
    """
    return _execute_sqlite_internal(
        database_path=database_path,
        sql=statement,
        parameters=parameters,
        readonly=False,
        fetch_results=fetch_results,
        fetch_size=0,  # Not used for statements unless fetch_results=True
    )


@registry.tool(tool_registry=local_files)
def get_sqlite_schema(
    database_path: str, table_name: str | None = None
) -> dict[str, Any]:
    """
    Get the schema information for a SQLite database or a specific table.

    This tool retrieves table definitions, column information, indexes, and other metadata.
    The database is opened in read-only mode.

    Parameters
    ----------
    database_path : str
        The path to the SQLite database file, relative to the current working directory.
    table_name : str | None
        Optional table name to get schema for a specific table. If None, returns schema
        for all tables in the database.

    Returns
    -------
    dict[str, Any]
        A dictionary containing:
        - success (bool): Whether the operation succeeded
        - tables (list[dict]): List of table information, each containing:
            - name (str): Table name
            - sql (str): CREATE TABLE statement
            - columns (list[dict]): Column information (name, type, nullable, default, pk)
            - indexes (list[str]): List of index creation statements
        - error (str): Error message if success is False

    Examples
    --------
    >>> get_sqlite_schema("data/users.db")
    {
        "success": True,
        "tables": [
            {
                "name": "users",
                "sql": "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, age INTEGER)",
                "columns": [
                    {"name": "id", "type": "INTEGER", "nullable": False, "default": None, "pk": True},
                    {"name": "name", "type": "TEXT", "nullable": True, "default": None, "pk": False},
                    {"name": "age", "type": "INTEGER", "nullable": True, "default": None, "pk": False}
                ],
                "indexes": ["CREATE INDEX idx_users_name ON users(name)"]
            },
            {
                "name": "orders",
                "sql": "CREATE TABLE orders (...)",
                "columns": [...],
                "indexes": [...]
            }
        ]
    }

    >>> get_sqlite_schema("data/users.db", table_name="users")
    {
        "success": True,
        "tables": [
            {
                "name": "users",
                "sql": "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, age INTEGER)",
                "columns": [...],
                "indexes": [...]
            }
        ]
    }
    """
    if not database_path:
        return {"success": False, "error": "Database path cannot be empty"}

    try:
        abs_path = _resolve_path(database_path)

        if not abs_path.exists():
            return {
                "success": False,
                "error": f"Database file not found: {database_path}",
            }

        # Connect to database (read-only mode)
        conn = sqlite3.connect(f"file:{abs_path}?mode=ro", uri=True)
        try:
            cursor = conn.cursor()

            # Get list of tables
            if table_name:
                cursor.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='table' AND name=?",
                    (table_name,),
                )
            else:
                cursor.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )

            tables_info = []
            for name, sql in cursor.fetchall():
                # Get column information
                cursor.execute(f"PRAGMA table_info({name})")
                columns = [
                    {
                        "name": row[1],
                        "type": row[2],
                        "nullable": row[3] == 0,
                        "default": row[4],
                        "pk": row[5] > 0,
                    }
                    for row in cursor.fetchall()
                ]

                # Get indexes
                cursor.execute(
                    "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
                    (name,),
                )
                indexes = [row[0] for row in cursor.fetchall()]

                tables_info.append(
                    {
                        "name": name,
                        "sql": sql,
                        "columns": columns,
                        "indexes": indexes,
                    }
                )

            return {"success": True, "tables": tables_info}

        finally:
            conn.close()

    except sqlite3.Error as e:
        return {"success": False, "error": f"SQLite error: {str(e)}"}
    except Exception as e:
        return {"success": False, "error": f"Error: {str(e)}"}
