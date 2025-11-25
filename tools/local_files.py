import pathlib
import re
import secrets
import shlex
import string
import subprocess
import threading
from collections import defaultdict
from collections.abc import Hashable
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List, Literal

from generative_ai_toolkit.agent import registry
from generative_ai_toolkit.context import AgentContext
from mypy_boto3_bedrock_runtime.type_defs import ToolResultContentBlockUnionTypeDef

from tools.registries import local_files

BASE_DIR = pathlib.Path.cwd().resolve()


class FileAccessLock:
    """Thread-safe lock map with automatic cleanup of idle entries."""

    def __init__(self):
        self._global_lock = threading.Lock()
        self._locks: dict[Path, tuple[threading.Lock, int]] = {}

    @contextmanager
    def for_path(self, path: Path):
        with self._global_lock:
            lock, count = self._locks.get(path, (threading.Lock(), 0))
            self._locks[path] = (lock, count + 1)
        try:
            with lock:
                yield
        finally:
            with self._global_lock:
                lock, count = self._locks[path]
                if count <= 1:
                    del self._locks[path]
                else:
                    self._locks[path] = (lock, count - 1)


class FilesReadTracker:
    """Thread-safe tracker for files read per context."""

    def __init__(self):
        self._files_read: dict[Hashable, set[str]] = defaultdict(set)
        self._files_read_as_document: dict[Hashable, int] = defaultdict(int)
        self._lock = threading.Lock()

    def has_read(self, context_key: Hashable, path: str) -> bool:
        """Check if file has been read in this context."""
        with self._lock:
            return path in self._files_read[context_key]

    def mark_as_read(self, context_key: Hashable, path: str) -> None:
        """Mark file as read in this context."""
        with self._lock:
            self._files_read[context_key].add(path)

    def unmark_as_read(self, context_key: Hashable, path: str) -> None:
        """Remove file from read tracking (e.g., after update)."""
        with self._lock:
            self._files_read[context_key].discard(path)

    def get_document_count(self, context_key: Hashable) -> int:
        """Get number of documents read in this context."""
        with self._lock:
            return self._files_read_as_document[context_key]

    def increment_document_count(self, context_key: Hashable) -> None:
        """Increment document read count for this context."""
        with self._lock:
            self._files_read_as_document[context_key] += 1


# Global instances
files_tracker = FilesReadTracker()
file_access_lock = FileAccessLock()


def _list_git_ignored_folders() -> list[str]:
    """
    List all git-ignored folders in the current repository.

    Returns
    -------
    list[str]
        List of all ignored folder paths (without trailing slashes).
        Returns empty list if not in a git repository or if git command fails.
    """
    try:
        # Run: git status --ignored --short | grep '^!! .*/$'
        git_result = subprocess.run(
            ["git", "status", "--ignored", "--short"],
            cwd=BASE_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
            timeout=5,
        )

        if git_result.returncode != 0:
            return []

        # Filter for ignored folders (lines starting with "!! " and ending with "/")
        ignored_folders = []
        for line in git_result.stdout.strip().split("\n"):
            if line.startswith("!! ") and line.endswith("/"):
                # Remove "!! " prefix and trailing slash
                folder_path = line[3:].rstrip("/")
                if folder_path:
                    ignored_folders.append(folder_path)

        return sorted(ignored_folders)
    except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
        return []


# Get the list of git-ignored folders at import time
GIT_IGNORED_FOLDERS = _list_git_ignored_folders()
GIT_IGNORED_FOLDERS_STR = (
    ", ".join(GIT_IGNORED_FOLDERS) if GIT_IGNORED_FOLDERS else "none detected"
)


def _resolve_path(path: str) -> pathlib.Path:
    """
    Resolve a path safely relative to the base directory.

    Parameters
    -----
    path : str
        The relative or absolute path to resolve
    """
    return (BASE_DIR / path).resolve()


@registry.tool(tool_registry=local_files)
def write_file(path: str, content: str, overwrite: bool = False) -> None:
    """
    Write a (text-based) file to the local filesystem, restricted to current working directory and below.

    ALWAYS ask the user for consent, before writing a file.

    Parameters
    -----
    path : str
        The path to the file, relative to the current working directory
    content : str
        The content to write to the file
    overwrite : bool
        Should the file be overwritten in case it already exists? (optional, default False)
    """
    if not path:
        raise ValueError("File path cannot be empty")

    abs_path = _resolve_path(path)

    if abs_path.exists() and not overwrite:
        raise FileExistsError(f"File {path} already exists")

    abs_path.parent.mkdir(parents=True, exist_ok=True)

    with abs_path.open("w") as f:
        f.write(content)
    agent_context = AgentContext.current()
    files_tracker.mark_as_read(agent_context.context_key, str(abs_path))


@registry.tool(tool_registry=local_files)
def update_file(
    path: str,
    search: str,
    replace: str,
    nr_of_occurences: int | None = None,
    occurrence_nr: int | None = None,
) -> int:
    """
    Update a file by replacing a search pattern with replacement text.

    This tool searches for a specific pattern in a file and replaces it with new content.
    You can control how many occurrences to replace, or target a specific occurrence.

    Parameters
    ----------
    path : str
        The path to the file, relative to the current working directory
    search : str
        The text pattern to search for in the file
    replace : str
        The text to replace the search pattern with
    nr_of_occurences : int | None
        Number of occurrences to replace (starting from the beginning):
        - None: replace the one and only occurrence; if there's more occurrence an error is raised
        - Positive number: Replace that many occurrences (from the beginning)
        - -1: Replace all occurrences
        - Default: None
        Cannot be used together with occurrence_nr.
    occurrence_nr : int | None
        Zero-based index specifying which specific occurrence to replace.
        For example, occurrence_nr=2 replaces the 3rd occurrence.
        Cannot be used together with nr_of_occurences (when nr_of_occurences != 1).

    Returns
    -------
    int
        The number of replacements made
    """
    if not path:
        raise ValueError("File path cannot be empty")

    if not search:
        raise ValueError("Search pattern cannot be empty")

    # Check for conflicting parameters
    if (
        occurrence_nr is not None
        and nr_of_occurences is not None
        and nr_of_occurences != 1
    ):
        raise ValueError(
            "Cannot specify both occurrence_nr and nr_of_occurences (when nr_of_occurences != 1). "
            "Use occurrence_nr to replace a specific occurrence, or nr_of_occurences to replace multiple."
        )

    abs_path = _resolve_path(path)

    if not abs_path.exists():
        raise FileNotFoundError(f"File {path} does not exist")

    with file_access_lock.for_path(abs_path):

        # Read the file content
        with abs_path.open("r") as f:
            content = f.read()

        # Find all occurrences of the search pattern
        occurrences = []
        start = 0
        while True:
            index = content.find(search, start)
            if index == -1:
                break
            occurrences.append(index)
            start = index + 1

        # Handle cases based on occurrence count
        if len(occurrences) == 0:
            raise ValueError(f"Search pattern not found in file {path}")

        # Determine replacement strategy
        if occurrence_nr is not None:
            # Replace a specific occurrence by index
            if occurrence_nr < 0 or occurrence_nr >= len(occurrences):
                raise ValueError(
                    f"occurrence_nr {occurrence_nr} is out of range. "
                    f"Valid range: 0-{len(occurrences)-1} ({len(occurrences)} occurrence(s) found)"
                )
            # Replace only the specified occurrence
            index = occurrences[occurrence_nr]
            new_content = content[:index] + replace + content[index + len(search) :]
            replacements_to_make = 1
        elif nr_of_occurences == -1:
            # Replace all occurrences
            replacements_to_make = len(occurrences)
            new_content = content.replace(search, replace)
        elif nr_of_occurences is None:
            # Replace the one and only occurrence
            if len(occurrences) > 1:
                raise ValueError(
                    f"the search pattern occurs {len(occurrences)} times, so you must specify either nr_of_occurences or occurrence_nr"
                )
            replacements_to_make = 1
            new_content = content.replace(search, replace)
        elif nr_of_occurences > 0:
            # Replace specified number of occurrences from the beginning
            replacements_to_make = min(nr_of_occurences, len(occurrences))
            new_content = content.replace(search, replace, replacements_to_make)
        else:
            raise ValueError(
                f"nr_of_occurences must be a positive number or -1, got {nr_of_occurences}"
            )

        # Write the updated content back to the file
        if new_content == content:
            # No actual change occurred
            return 0

        # Write the updated content back to the file
        with abs_path.open("w") as f:
            f.write(new_content)

        agent_context = AgentContext.current()
        files_tracker.unmark_as_read(agent_context.context_key, str(abs_path))

        return replacements_to_make


LLM_SUPPORTED_DOC_EXTENSIONS: set[
    Literal[
        "csv",
        "doc",
        "docx",
        "html",
        "md",
        "pdf",
        "txt",
        "xls",
        "xlsx",
    ]
] = set(["csv", "doc", "docx", "html", "md", "pdf", "txt", "xls", "xlsx"])

LLM_SUPPORTED_IMAGE_EXTENSIONS: set[Literal["gif", "jpeg", "png", "webp"]] = set(
    ["gif", "jpeg", "png", "webp"]
)


@registry.tool(tool_registry=local_files)
def read_file(
    path: str, force_as_text: bool = False, force_read: bool = False
) -> str | list[ToolResultContentBlockUnionTypeDef]:
    """
    Read a file from the local filesystem, restricted to current working directory and below.

    Only textual files (e.g. source code) or files with one of the following extensions are supported:

    - .csv
    - .doc
    - .docx
    - .html
    - .md
    - .pdf
    - .txt
    - .xls
    - .xlsx
    - .gif
    - .jpg
    - .jpeg
    - .png
    - .webp

    Parameters
    -----
    path : str
        The path to the file, relative to the current working directory
    force_as_text : bool
        Force reading the file as text, not as document
    force_read : bool
        Force reading the file, despite having read it already
    """
    if not path:
        raise ValueError("File path cannot be empty")

    abs_path = _resolve_path(path)
    ext = abs_path.suffix.lower().lstrip(".").replace("jpg", "jpeg")
    agent_context = AgentContext.current()

    if not force_read and files_tracker.has_read(
        agent_context.context_key, str(abs_path)
    ):
        raise RuntimeError(
            f"You have already read or written file {path} and know its contents. If you want to read the file again, set force_read=True"
        )

    # Replace any character that's NOT alphanumeric, space, hyphen, parentheses, or square brackets with an underscore.
    # Also, When reading files as document, a filename can only be used once per context, so we add a random suffix.
    suffix = "".join(
        secrets.choice(string.ascii_lowercase + string.digits) for _ in range(6)
    )
    filename = re.sub(r"[^a-zA-Z0-9 \-\(\)\[\]]", "_", str(abs_path.with_stem(suffix)))

    res: str | list[ToolResultContentBlockUnionTypeDef] | None = None
    if not force_as_text:
        if ext in LLM_SUPPORTED_DOC_EXTENSIONS:
            files_read_as_document = files_tracker.get_document_count(
                agent_context.context_key
            )
            if files_read_as_document >= 5:
                raise RuntimeError(
                    f"You have already read the maximum of {files_read_as_document} files as document. If the file is textual, set force_as_text=True to read the file"
                )
            with abs_path.open("rb") as f:
                res = [
                    {
                        "document": {
                            "format": ext,
                            "source": {"bytes": f.read()},
                            "name": filename,
                        }
                    }
                ]
                files_tracker.increment_document_count(agent_context.context_key)
        elif ext in LLM_SUPPORTED_IMAGE_EXTENSIONS:
            with abs_path.open("rb") as f:
                res = [
                    {
                        "image": {
                            "format": ext,
                            "source": {"bytes": f.read()},
                        }
                    }
                ]
    if res is None:
        with abs_path.open("r") as f:
            res = f.read()
    files_tracker.mark_as_read(agent_context.context_key, str(abs_path))
    return res


@registry.tool(tool_registry=local_files)
def list_dir(path: str) -> List[Dict[str, Any]]:
    """
    List the files and directories in the specified local directory, restricted to current working directory and below.

    Parameters
    -----
    path : str
        The path to the directory, relative to the current working directory
    """
    abs_path = _resolve_path(path)

    return [
        {
            "path": str(p),
            "type": "dir" if p.is_dir() else "file",
            "size_kb": None if p.is_dir() else int(p.stat().st_size / 1024),
        }
        for p in abs_path.glob("*")
    ]


@registry.tool(tool_registry=local_files)
def execute_grep_command(command: str) -> dict[str, Any]:
    """
    Execute an arbitrary grep command safely and return the output.

    Uses shell-style parsing (shlex.split()) to properly handle quoted arguments.
    Command is executed in the current working directory.

    WARNING: You should exclude git-ignored directories to avoid searching through
    dependency directories (node_modules, venv, __pycache__, etc.) and version control
    (.git). Use --exclude-dir flags to skip these directories.

    Parameters
    ----------
    command : str
        The full grep command to execute, including "grep" prefix.

        Examples:
        - Basic search: "grep pattern file.txt"
        - Quoted pattern: 'grep "hello world" file.txt'
        - Recursive with exclusions: 'grep -r "function.*test" . --exclude-dir=node_modules --exclude-dir=.git --exclude-dir=venv'
        - Case-insensitive: "grep -n -i error *.log --exclude-dir=__pycache__"

        Common directories to exclude: node_modules, .git, venv, .venv, __pycache__,
        dist, build, .pytest_cache, .mypy_cache, .tox, vendor
    """
    # Use shlex.split() for proper shell-style parsing
    try:
        cmd_parts = shlex.split(command)
    except ValueError as e:
        raise ValueError(f"Failed to parse command: {command}") from e

    # Validate command starts with "grep"
    if not cmd_parts or cmd_parts[0] != "grep":
        raise RuntimeError("Command must start with 'grep'")

    # Execute the command
    result = subprocess.run(
        cmd_parts,
        cwd=BASE_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )

    return {
        "success": result.returncode == 0,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "returncode": result.returncode,
    }


@registry.tool(tool_registry=local_files)
def execute_find_command(command: str) -> dict[str, Any]:
    """
    Execute an arbitrary find command safely and return the output.

    Uses shell-style parsing (shlex.split()) to properly handle quoted arguments.
    Command is executed in the current working directory.

    WARNING: You should exclude git-ignored directories to avoid searching through
    dependency directories (node_modules, venv, __pycache__, etc.) and version control
    (.git). Use -prune to skip directories.

    Parameters
    ----------
    command : str
        The full find command to execute, including "find" prefix.

        Examples:
        - Basic find: "find . -name '*.py'"
        - With exclusions: "find . -name node_modules -prune -o -name .git -prune -o -name '*.py' -print"
        - By size: 'find . -name venv -prune -o -type f -size +1M -print'
        - With exec: 'find . -name __pycache__ -prune -o -name "*.log" -exec grep error {} \\;'

        Common directories to exclude: node_modules, .git, venv, .venv, __pycache__,
        dist, build, .pytest_cache, .mypy_cache, .tox, vendor

        Note: When using -prune, typically structure as:
        find . -name <excluded_dir> -prune -o <your conditions> -print
    """
    # Use shlex.split() for proper shell-style parsing
    try:
        cmd_parts = shlex.split(command)
    except ValueError as e:
        raise ValueError(f"Failed to parse command: {command}") from e

    # Validate command starts with "find"
    if not cmd_parts or cmd_parts[0] != "find":
        raise RuntimeError("Command must start with 'find'")

    # Execute the command
    result = subprocess.run(
        cmd_parts,
        cwd=BASE_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )

    return {
        "success": result.returncode == 0,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "returncode": result.returncode,
    }
