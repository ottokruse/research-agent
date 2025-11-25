# tools/clipboard.py

import os
import platform
import subprocess
import tempfile
from typing import Any

from generative_ai_toolkit.agent import registry

from tools.registries import local_files


@registry.tool(tool_registry=local_files)
def copy_to_clipboard(text: str, format_markdown: bool = False) -> dict[str, Any]:
    """
    Copy text to the system clipboard.

    Works cross-platform using the appropriate clipboard command for each OS:
    - macOS: pbcopy (or pandoc + pbcopy for markdown)
    - Linux: xclip or xsel (or pandoc + xclip/wl-copy for markdown)
    - Windows: clip (or pandoc + PowerShell for markdown)

    When format_markdown=True, converts markdown to rich text format:
    - macOS: Converts to HTML using osascript (works with Word, Pages, Outlook, etc.)
    - Linux: Converts to HTML with proper MIME type
    - Windows: Converts to HTML using PowerShell

    Parameters
    ----------
    text : str
        The text content to copy to the clipboard.
    format_markdown : bool, optional
        If True, treat the text as markdown and convert to rich format.
        Requires pandoc to be installed. Default is False.

    Returns
    -------
    dict[str, Any]
        A dictionary containing:
        - success (bool): Whether the operation succeeded
        - message (str): Success or error message
        - platform (str): The detected operating system
        - conversion_used (str): "markdown-to-html", or "none"

    Examples
    --------
    >>> copy_to_clipboard("Hello, World!")
    {"success": True, "message": "Text copied to clipboard successfully", "platform": "Darwin", "conversion_used": "none"}

    >>> copy_to_clipboard("# Heading\\n\\n**Bold text**", format_markdown=True)
    {"success": True, "message": "Markdown copied to clipboard as HTML", "platform": "Darwin", "conversion_used": "markdown-to-html"}

    >>> copy_to_clipboard("[Link](https://example.com)", format_markdown=True)
    {"success": True, "message": "Markdown copied to clipboard as HTML", "platform": "Linux", "conversion_used": "markdown-to-html"}
    """
    system = platform.system()
    conversion_used = "none"
    
    try:
        # Check if markdown conversion is requested
        if format_markdown:
            if not _command_exists("pandoc"):
                return {
                    "success": False,
                    "message": "Pandoc is required for markdown conversion but not found. Please install pandoc.",
                    "platform": system,
                    "conversion_used": "none",
                }
            
            # Handle markdown conversion per platform
            if system == "Darwin":  # macOS
                return _copy_markdown_macos(text, system)
            elif system == "Linux":
                return _copy_markdown_linux(text, system)
            elif system == "Windows":
                return _copy_markdown_windows(text, system)
            else:
                return {
                    "success": False,
                    "message": f"Markdown conversion not supported for platform: {system}",
                    "platform": system,
                    "conversion_used": "none",
                }
        
        # Plain text mode (original implementation)
        if system == "Darwin":  # macOS
            cmd = ["pbcopy"]
        elif system == "Linux":
            # Try xclip first, then xsel as fallback
            if _command_exists("xclip"):
                cmd = ["xclip", "-selection", "clipboard"]
            elif _command_exists("xsel"):
                cmd = ["xsel", "--clipboard", "--input"]
            else:
                return {
                    "success": False,
                    "message": "No clipboard utility found. Please install xclip or xsel.",
                    "platform": system,
                    "conversion_used": "none",
                }
        elif system == "Windows":
            cmd = ["clip"]
        else:
            return {
                "success": False,
                "message": f"Unsupported platform: {system}",
                "platform": system,
                "conversion_used": "none",
            }

        # Execute the clipboard command
        result = subprocess.run(
            cmd,
            input=text,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )

        return {
            "success": True,
            "message": "Text copied to clipboard successfully",
            "platform": system,
            "conversion_used": "none",
        }

    except subprocess.CalledProcessError as e:
        return {
            "success": False,
            "message": f"Failed to copy to clipboard: {e.stderr}",
            "platform": system,
            "conversion_used": conversion_used,
        }
    except FileNotFoundError:
        return {
            "success": False,
            "message": f"Clipboard command not found for {system}",
            "platform": system,
            "conversion_used": conversion_used,
        }
    except Exception as e:
        return {
            "success": False,
            "message": f"Unexpected error: {str(e)}",
            "platform": system,
            "conversion_used": conversion_used,
        }


def _copy_markdown_macos(text: str, system: str) -> dict[str, Any]:
    """Copy markdown as HTML on macOS using pandoc + osascript."""
    temp_file = None
    try:
        # Convert markdown to HTML
        pandoc_result = subprocess.run(
            ["pandoc", "-f", "markdown", "-t", "html"],
            input=text,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        
        html_content = pandoc_result.stdout
        
        # Write HTML to temporary file
        with tempfile.NamedTemporaryFile(mode='w', suffix='.html', delete=False, encoding='utf-8') as f:
            f.write(html_content)
            temp_file = f.name
        
        # Use osascript to set clipboard with HTML format
        osascript_cmd = [
            "osascript",
            "-e",
            f'set the clipboard to (read (POSIX file "{temp_file}") as «class HTML»)'
        ]
        
        osascript_result = subprocess.run(
            osascript_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        
        return {
            "success": True,
            "message": "Markdown copied to clipboard as HTML",
            "platform": system,
            "conversion_used": "markdown-to-html",
        }
        
    except subprocess.CalledProcessError as e:
        return {
            "success": False,
            "message": f"Failed to copy markdown: {e.stderr}",
            "platform": system,
            "conversion_used": "none",
        }
    except Exception as e:
        return {
            "success": False,
            "message": f"Failed to copy markdown: {str(e)}",
            "platform": system,
            "conversion_used": "none",
        }
    finally:
        # Clean up temporary file
        if temp_file and os.path.exists(temp_file):
            try:
                os.unlink(temp_file)
            except Exception:
                pass  # Ignore cleanup errors


def _copy_markdown_linux(text: str, system: str) -> dict[str, Any]:
    """Copy markdown as HTML on Linux using pandoc + xclip or wl-copy."""
    try:
        # Check for Wayland (wl-copy) or X11 (xclip)
        if _command_exists("wl-copy"):
            clipboard_cmd = ["wl-copy", "--type", "text/html"]
        elif _command_exists("xclip"):
            clipboard_cmd = ["xclip", "-t", "text/html", "-selection", "clipboard"]
        else:
            return {
                "success": False,
                "message": "No clipboard utility found. Please install xclip (X11) or wl-clipboard (Wayland).",
                "platform": system,
                "conversion_used": "none",
            }
        
        # Convert markdown to HTML and pipe to clipboard
        pandoc_proc = subprocess.Popen(
            ["pandoc", "-f", "markdown", "-t", "html"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        
        clipboard_proc = subprocess.Popen(
            clipboard_cmd,
            stdin=pandoc_proc.stdout,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        
        # Close pandoc's stdout in parent
        pandoc_proc.stdout.close()
        
        # Send input and wait
        pandoc_proc.stdin.write(text)
        pandoc_proc.stdin.close()
        
        # Wait for both processes
        clipboard_proc.wait()
        pandoc_proc.wait()
        
        if pandoc_proc.returncode != 0:
            stderr = pandoc_proc.stderr.read().decode("utf-8")
            return {
                "success": False,
                "message": f"Pandoc conversion failed: {stderr}",
                "platform": system,
                "conversion_used": "none",
            }
        
        if clipboard_proc.returncode != 0:
            stderr = clipboard_proc.stderr.read().decode("utf-8")
            return {
                "success": False,
                "message": f"Clipboard command failed: {stderr}",
                "platform": system,
                "conversion_used": "markdown-to-html",
            }
        
        return {
            "success": True,
            "message": "Markdown copied to clipboard as HTML",
            "platform": system,
            "conversion_used": "markdown-to-html",
        }
        
    except Exception as e:
        return {
            "success": False,
            "message": f"Failed to copy markdown: {str(e)}",
            "platform": system,
            "conversion_used": "none",
        }


def _copy_markdown_windows(text: str, system: str) -> dict[str, Any]:
    """Copy markdown as HTML on Windows using pandoc + PowerShell."""
    try:
        # Convert markdown to HTML first
        pandoc_result = subprocess.run(
            ["pandoc", "-f", "markdown", "-t", "html"],
            input=text,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        
        html_content = pandoc_result.stdout
        
        # Use PowerShell to set clipboard with HTML
        # Escape single quotes in HTML content for PowerShell
        html_escaped = html_content.replace("'", "''")
        
        powershell_cmd = [
            "powershell.exe",
            "-Command",
            f"Set-Clipboard -AsHtml -Value '{html_escaped}'",
        ]
        
        ps_result = subprocess.run(
            powershell_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        
        return {
            "success": True,
            "message": "Markdown copied to clipboard as HTML",
            "platform": system,
            "conversion_used": "markdown-to-html",
        }
        
    except subprocess.CalledProcessError as e:
        return {
            "success": False,
            "message": f"Failed to copy markdown: {e.stderr}",
            "platform": system,
            "conversion_used": "none",
        }
    except Exception as e:
        return {
            "success": False,
            "message": f"Failed to copy markdown: {str(e)}",
            "platform": system,
            "conversion_used": "none",
        }




def _command_exists(command: str) -> bool:
    """Check if a command exists in the system PATH."""
    try:
        subprocess.run(
            ["which", command],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False
