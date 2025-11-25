import pathlib
import re
import subprocess
from typing import Any

from generative_ai_toolkit.agent import registry

from tools.registries import aws

BASE_DIR = pathlib.Path.cwd().resolve()


@registry.tool(tool_registry=aws)
def get_isengard_credentials(
    account: str,
    role: str | None = None,
    nocache: bool = False,
) -> dict[str, Any]:
    """
    Execute isengardcli to get temporary AWS credentials.

    Parameters
    ----------
    account : str
        The account name/identifier to use for retrieving credentials.
    role : str | None
        The IAM role to assume in the account.
        If None, uses the default role configured for the account.
        Examples: "PowerUser", "ReadOnly", "Admin"
    nocache : bool
        If True, disable caching for account list and session keys.
        Use this to force fresh credential retrieval (default: False).
    """

    # Build command
    command = ["isengardcli", "credentials", account]

    # Add optional arguments
    if role:
        command.extend(["--role", role])
    if nocache:
        command.append("--nocache")

    # Execute the isengardcli command
    result = subprocess.run(
        command,
        cwd=BASE_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
        timeout=5.0,
    )

    # Parse credentials from output
    if result.returncode != 0:
        return {
            "success": result.returncode == 0,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "returncode": result.returncode,
        }

    # Extract credentials using regex
    access_key_match = re.search(r"export AWS_ACCESS_KEY_ID=([^\s]+)", result.stdout)
    secret_key_match = re.search(
        r"export AWS_SECRET_ACCESS_KEY=([^\s]+)", result.stdout
    )
    session_token_match = re.search(r"export AWS_SESSION_TOKEN=([^\s]+)", result.stdout)

    if not access_key_match or not secret_key_match or not session_token_match:
        raise RuntimeError("Failed to parse credentials")

    return {
        "aws_access_key_id": access_key_match.group(1),
        "aws_secret_access_key": secret_key_match.group(1),
        "aws_session_token": session_token_match.group(1),
    }


@registry.tool(tool_registry=aws)
def list_isengard_accounts(
    show_all: bool = False,
    nocache: bool = False,
    debug: bool = False,
) -> dict[str, Any]:
    """
    List available Isengard accounts using isengardcli ls command.

    This tool executes the isengardcli ls command to retrieve a list of AWS accounts
    available through Isengard. The accounts can be filtered by folders and output
    in various formats.

    IMPORTANT: This tool requires isengardcli to be installed and configured.

    Parameters
    ----------
    show_all : bool
        If True, show all accounts ignoring folder structure.
        Equivalent to --all or -A flag (default: False).
    nocache : bool
        If True, disable caching for account list.
        Use this to get the most up-to-date account list (default: False).
    debug : bool
        If True, show debugging output from isengardcli (default: False).
    """
    # Build command
    command = ["isengardcli", "ls"]

    if show_all:
        command.append("--all")
    if nocache:
        command.append("--nocache")
    if debug:
        command.append("--debug")

    # Execute the isengardcli command
    result = subprocess.run(
        command,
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


@registry.tool(tool_registry=aws)
def describe_isengard_accounts(
    account: str,
    nocache: bool = False,
) -> dict[str, Any]:
    """
    Execute isengardcli to describe an Isengard account and get e.g. owenrship information

    Parameters
    ----------
    account : str
        The account name/identifier to describe.
    nocache : bool
        If True, disable caching for account list.
        Use this to force fresh account list (default: False).
    """

    # Build command
    command = ["isengardcli", "cat", account]

    # Add optional arguments
    if nocache:
        command.append("--nocache")

    # Execute the isengardcli command
    result = subprocess.run(
        command,
        cwd=BASE_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
        timeout=5,
    )

    return {
        "success": result.returncode == 0,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "returncode": result.returncode,
    }
