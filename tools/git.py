# tools/git_inspect.py

import pathlib
import shlex
import subprocess
from typing import Any

from generative_ai_toolkit.agent import registry

from tools.registries import local_files

BASE_DIR = pathlib.Path.cwd().resolve()


@registry.tool(tool_registry=local_files)
def execute_git_command(command: str) -> dict[str, Any]:
    """
    Execute an arbitrary git command safely and return the output.

    Uses shell-style parsing (shlex.split()) to properly handle quoted arguments.
    Command is executed in the current working directory.

    Parameters
    ----------
    command : str
        The full git command to execute, including "git" prefix.
        Supports shell-style quoting for complex arguments.

        Examples:
        - "git status"
        - "git log --oneline -5"
        - 'git log --pretty=format:"%H %s" -1'
        - 'git log --grep="Initial commit"'
        - "git diff HEAD~1 HEAD"
        - 'git commit -m "My commit message"'
    """
    # Use shlex.split() for proper shell-style parsing
    try:
        cmd_parts = shlex.split(command)
    except ValueError as e:
        raise ValueError(f"Failed to parse command: {command}") from e

    # Validate command starts with "git"
    if not cmd_parts or cmd_parts[0] != "git":
        raise RuntimeError("Command must start with 'git'")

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
