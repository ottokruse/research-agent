import os
import pathlib
import secrets
import subprocess
import threading
import time
from typing import Any

from generative_ai_toolkit.agent import registry
from generative_ai_toolkit.context import AgentContext

from tools.registries import local_files

BASE_DIR = pathlib.Path.cwd().resolve()


def _process_terminal_output(text: str) -> str:
    """
    Process terminal control characters to simulate terminal display.
    Handles: \r (carriage return), \b (backspace), and \x1b[K (erase to end of line).
    """
    # First, handle \x1b[K (erase to end of line) by just removing it
    # (treating it as if the rest of the line is empty anyway)
    text = text.replace('\x1b[K', '')
    
    lines = text.split('\n')
    processed_lines = []
    
    for line in lines:
        # Handle carriage returns - only keep what's after the LAST \r
        if '\r' in line:
            segments = line.split('\r')
            line = segments[-1]  # Last segment wins
        
        # Handle backspaces
        if '\b' in line:
            result = []
            for char in line:
                if char == '\b':
                    if result:
                        result.pop()
                else:
                    result.append(char)
            line = ''.join(result)
        
        processed_lines.append(line)
    
    return '\n'.join(processed_lines)


@registry.tool(tool_registry=local_files)
def run_container(
    image: str,
    command: list[str],
    workspace_dir: str = "/workspace",
    workspace_output_dir: str = "/workspace_output",
    timeout: int = 300,
    cwd: str = "/tmp",
    uid: int = os.getuid(),
    gid: int = os.getgid(),
    environment: dict[str, str] | None = None,
) -> dict[str, Any]:
    """
    Run an ephemeral Docker container.

    The current workspace is mounted read-only at workspace_dir (default: /workspace).
    The current workspace is also mounted writable at workspace_output_dir (default: /workspace_output).
    Only output that needs to be persisted to the host should be written to workspace_output_dir.

    If you need to install dependencies, or create a new virtual environment etc., do not do so in the workspace_dir
    nor in the workspace_output_dir!
    The workspace_dir is read-only and doesn't allow any writes (such as creating node_modules).
    The workspace_output_dir must be kept clean; only add files there that must be persisted to the host.
    So, install dependencies in /tmp, and copy any necessary files from workspace_dir over.

    For installing Python dependencies, favor the use of Astral `uv`. Therefore, for Python operations,
    it may be best to use one of their container images instead of generic Python images.

    IMPORTANT: Using Git Commands
    ------------------------------
    When using git commands (like `git ls-files` for copying tracked files), git may complain about
    "dubious ownership" because the workspace is owned by the host user. You have two options:

    **Option A: Run as non-root with HOME=/tmp (RECOMMENDED)**
    Set environment variable HOME=/tmp, then use `git config --global --add safe.directory /workspace`.
    This writes the config to /tmp/.gitconfig instead of /.gitconfig, which non-root users can access.

    **Option B: Run as root (uid=0, gid=0)**
    Use when you also need to install system packages (apt-get/apk). The `git config --global` command
    will write to /.gitconfig, which requires root permissions.

    Both options must still run `git config --global --add safe.directory /workspace` before git commands.

    Parameters
    ----------
    image : str
        Docker image to run (e.g., "python:3.11", "node:20-alpine")
    command : list[str]
        Command to execute inside the container as a list of strings.
        E.g., ["python", "--version"]
    workspace_dir : str
        Path where the workspace is mounted read-only inside the container (default: "/workspace")
    workspace_output_dir : str
        Path where the workspace is mounted writable inside the container (default: "/workspace_output")
    timeout : int
        Timeout in seconds (default: 300)
    cwd : str | None
        The working directory of the container (default: workspace_dir if None).
    uid : int
        The user id to run with (default: same uid as the OS user who is running this tool)
        Set to 0 to run as root (only when needed for: apt-get/apk, or writing to system paths)
    gid : int
        The group id to run with (default: same gid as the OS user who is running this tool)
        Set to 0 to run as root (only when needed for: apt-get/apk, or writing to system paths)
    environment : dict[str, str] | None
        Environment variables to set in the container (e.g., {"DEBUG": "1"})

        For Node.js projects, you'll likely want to pass: {"HOME": "/tmp", "npm_config_cache": "/tmp/.npm"}
        For Python projects with Astral uv, you'll likely want to pass: {"UV_SYSTEM_PYTHON": "1","PYTHONUNBUFFERED": "1","HOME": "/tmp","UV_CACHE_DIR": "/tmp/.uv-cache"}

    Examples
    --------
    **Example 1: Simple Python script execution**

    >>> run_container(
    ...     image="python:3.13-slim",
    ...     command=["python", "-c", "print('Hello from Docker!')"]
    ... )

    **Example 2: Run Python tests with uv (copy workspace to /tmp)**

    >>> run_container(
    ...     image="ghcr.io/astral-sh/uv:python3.13-bookworm",
    ...     command=[
    ...         "bash", "-c",
    ...         "cp -r /workspace /tmp/project && "
    ...         "cd /tmp/project && "
    ...         "uv venv && "
    ...         "uv pip install -e '.[dev]' && "
    ...         "uv run pytest tests/"
    ...     ],
    ...     environment={
    ...         "XDG_CACHE_HOME": "/tmp/.cache",
    ...         "PYTHONUNBUFFERED": "1"
    ...     }
    ... )

    **Example 3: Copy only tracked files with git (non-root approach, RECOMMENDED)**

    >>> run_container(
    ...     image="ghcr.io/astral-sh/uv:python3.13-bookworm",
    ...     command=[
    ...         "bash", "-c",
    ...         # Configure git to allow /workspace (writes to /tmp/.gitconfig)
    ...         "git config --global --add safe.directory /workspace && "
    ...         "mkdir -p /tmp/project && "
    ...         "cd /workspace && "
    ...         "git ls-files -z | xargs -0 -I {} cp --parents {} /tmp/project/ && "
    ...         "cd /tmp/project && "
    ...         "uv venv && "
    ...         "uv pip install -e '.[dev]' && "
    ...         "uv run pytest"
    ...     ],
    ...     environment={
    ...         "HOME": "/tmp",  # Allows git config to write to /tmp/.gitconfig
    ...         "XDG_CACHE_HOME": "/tmp/.cache"
    ...     }
    ... )

    **Example 4: Run tests with Playwright (requires system packages, so must use root)**

    >>> run_container(
    ...     image="ghcr.io/astral-sh/uv:python3.13-bookworm",
    ...     uid=0,  # Required for apt-get
    ...     gid=0,
    ...     command=[
    ...         "bash", "-c",
    ...         # Install system dependencies for Chromium
    ...         "apt-get update -qq && "
    ...         "apt-get install -y -qq libnss3 libnspr4 libatk1.0-0 "
    ...         "libatk-bridge2.0-0 libcups2 libdrm2 libdbus-1-3 libxkbcommon0 "
    ...         "libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 "
    ...         "libpango-1.0-0 libcairo2 libasound2 libatspi2.0-0 && "
    ...         # Configure git safe.directory (writes to /.gitconfig as root)
    ...         "git config --global --add safe.directory /workspace && "
    ...         # Copy tracked files
    ...         "mkdir -p /tmp/project && "
    ...         "cd /workspace && "
    ...         "git ls-files -z | xargs -0 -I {} cp --parents {} /tmp/project/ && "
    ...         # Install dependencies and run tests
    ...         "cd /tmp/project && "
    ...         "uv venv && "
    ...         "uv pip install -e '.[dev]' && "
    ...         "uv run playwright install chromium && "
    ...         "uv run pytest"
    ...     ],
    ...     environment={
    ...         "XDG_CACHE_HOME": "/tmp/.cache",
    ...         "DEBIAN_FRONTEND": "noninteractive"
    ...     }
    ... )

    **Example 5: Node.js project with npm**

    >>> run_container(
    ...     image="node:20-alpine",
    ...     command=[
    ...         "sh", "-c",
    ...         "cp -r /workspace /tmp/project && "
    ...         "cd /tmp/project && "
    ...         "npm install && "
    ...         "npm test"
    ...     ],
    ...     environment={
    ...         "HOME": "/tmp",
    ...         "npm_config_cache": "/tmp/.npm"
    ...     }
    ... )

    **Example 6: Generate output file to persist to host**

    >>> run_container(
    ...     image="python:3.13-slim",
    ...     command=[
    ...         "bash", "-c",
    ...         "cd /workspace && "
    ...         "python generate_report.py && "
    ...         "cp report.html /workspace_output/"
    ...     ]
    ... )
    # The report.html file will now be available in the host workspace

    **Example 7: Run linter and save results**

    >>> run_container(
    ...     image="ghcr.io/astral-sh/uv:python3.13-bookworm",
    ...     command=[
    ...         "bash", "-c",
    ...         "cd /workspace && "
    ...         "uvx ruff check . --output-format=json > /workspace_output/lint-results.json"
    ...     ]
    ... )

    **Tips:**
    - **Git operations**: Set HOME=/tmp and run `git config --global --add safe.directory /workspace` first (no root needed!)
    - Do not use `cp -r` to copy the workspace to /tmp as that will include git ignored files!
    - Use `git ls-files` to copy only tracked files (excludes .venv, __pycache__, etc.)
    - Always install dependencies in /tmp, never in /workspace (read-only)
    - Only use uid=0, gid=0 when truly needed: installing system packages (apt-get/apk) or writing to system paths
    - Set HOME=/tmp for both git config and cache directories (npm, uv, etc.)
    - Set XDG_CACHE_HOME=/tmp/.cache for uv to avoid permission issues
    - Use Astral uv images (ghcr.io/astral-sh/uv:python3.X-bookworm) for Python projects
    - Only write to workspace_output_dir for files that must persist to the host
    """

    if cwd is None:
        cwd = workspace_dir

    # Generate a unique container name so we can stop it if needed
    container_name = (
        f"research-agent-{os.getpid()}-{threading.get_ident()}-{secrets.token_hex(1)}"
    )

    # main container run
    docker_cmd = [
        "docker",
        "run",
        "--rm",
        f"--name={container_name}",
        f"--user={uid}:{gid}",
        f"-v={BASE_DIR}:{workspace_dir}:ro",
        f"-v={BASE_DIR}:{workspace_output_dir}:rw",
        f"-w={cwd}",
    ]

    if environment:
        for k, v in environment.items():
            docker_cmd.extend(["-e", f"{k}={v}"])

    docker_cmd.append(image)
    docker_cmd.extend(command)

    process = subprocess.Popen(
        docker_cmd,
        cwd=BASE_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,  # Use binary mode to preserve \r characters
    )

    context = AgentContext.current()
    context.tracer.current_trace.add_attribute("ai.tool.pid", process.pid)
    context.tracer.current_trace.emit_snapshot()

    started_at = time.monotonic()
    elapsed = 0.0
    stdout_parts = []
    stderr_parts = []
    try:
        while elapsed < timeout:
            if context.stop_event.is_set():
                raise RuntimeError("Stop event was set")

            try:
                # Try to communicate with 1 second timeout
                # This continuously reads from stdout/stderr, preventing pipe buffer deadlock
                stdout, stderr = process.communicate(timeout=1)

                # Decode from bytes to string, preserving control characters
                stdout = stdout.decode('utf-8', errors='replace') if stdout else ""
                stderr = stderr.decode('utf-8', errors='replace') if stderr else ""

                # Process finished - combine accumulated parts with final output
                full_stdout = "".join(stdout_parts) + stdout
                full_stderr = "".join(stderr_parts) + stderr

                # If we get here, process finished successfully
                context.tracer.current_trace.add_attribute(
                    "ai.tool.return.code", process.returncode
                )
                context.tracer.current_trace.emit_snapshot()

                return {
                    "returncode": process.returncode,
                    "stdout": _process_terminal_output(full_stdout),
                    "stderr": _process_terminal_output(full_stderr),
                }
            except subprocess.TimeoutExpired:
                # Process still running after 1 second, continue loop
                elapsed = round(time.monotonic() - started_at, 1)
                context.tracer.current_trace.add_attribute("ai.tool.elapsed", elapsed)
                context.tracer.current_trace.emit_snapshot()

        # If we exit the loop, we've hit the total timeout
        raise TimeoutError(f"Container execution exceeded {timeout} seconds")

    except (TimeoutError, RuntimeError):
        subprocess.run(
            ["docker", "kill", container_name], timeout=10, capture_output=True
        )
        raise
