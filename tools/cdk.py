# tools/cdk.py

import pathlib
import shlex
import subprocess
from typing import Any

from generative_ai_toolkit.agent import registry

from tools.registries import local_files

BASE_DIR = pathlib.Path.cwd().resolve()


@registry.tool(tool_registry=local_files)
def execute_cdk_command(command: str) -> dict[str, Any]:
    """
    Execute an arbitrary AWS CDK command safely and return the output.

    Uses shell-style parsing (shlex.split()) to properly handle quoted arguments.
    Command is executed in the current working directory using npx cdk.

    Parameters
    ----------
    command : str
        The full CDK command to execute, including "npx cdk" prefix.
        Supports shell-style quoting for complex arguments.

        Examples:
        - "npx cdk list"
        - "npx cdk synth"
        - "npx cdk deploy MyStack"
        - "npx cdk diff"
        - "npx cdk destroy MyStack --force"
        - 'npx cdk deploy --context key=value'
        - "npx cdk bootstrap aws://123456789012/us-east-1"
    """
    # Use shlex.split() for proper shell-style parsing
    try:
        cmd_parts = shlex.split(command)
    except ValueError as e:
        raise ValueError(f"Failed to parse command: {command}") from e

    # Validate command starts with "npx cdk"
    if len(cmd_parts) < 2 or cmd_parts[0] != "npx" or cmd_parts[1] != "cdk":
        raise RuntimeError("Command must start with 'npx cdk'")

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
