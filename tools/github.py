import json
import os
import re
from typing import Any

import requests
from generative_ai_toolkit.agent import registry

from tools.registries import web_research


@registry.tool(tool_registry=web_research)
def github_rest_api(
    endpoint: str,
    method: str = "GET",
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    accept_header: str = "application/vnd.github.v3+json",
) -> str:
    """
    Makes a generic request to the GitHub REST API.

    This is a flexible tool for making arbitrary GitHub API calls that aren't covered
    by the specialized tools. Use this when you need to access specific GitHub API
    endpoints that don't have dedicated tools.

    Examples of endpoints:
    - /repos/{owner}/{repo}/issues
    - /repos/{owner}/{repo}/branches
    - /repos/{owner}/{repo}/releases
    - /users/{username}
    - /search/repositories?q=...

    Full API documentation: https://docs.github.com/en/rest

    Parameters
    ----------
    endpoint : str
        The API endpoint path (e.g., "/repos/owner/repo/issues").
        Should start with a slash. Do not include the base URL (api.github.com).
    method : str
        The HTTP method to use: GET, POST, PUT, PATCH, or DELETE.
    params : dict, optional
        Query parameters to include in the request (e.g., {"state": "open", "per_page": 100}).
    body : dict, optional
        The request body for POST, PUT, or PATCH requests. Will be sent as JSON.
    accept_header : str
        The Accept header for the request. Defaults to the standard GitHub API v3 JSON format.
        For special formats use:
        - "application/vnd.github.v3.diff" for diffs
        - "application/vnd.github.v3.raw" for raw file content
        - "application/vnd.github.v3.full+json" for full representations

    Returns
    -------
    str
        The JSON response from the API as a formatted string, or raw text for non-JSON responses.

    Raises
    ------
    ValueError
        If the API request fails or returns an error status code.

    Examples
    --------
    Get a specific issue:
        github_rest_api("/repos/owner/repo/issues/123")

    List open pull requests:
        github_rest_api(
            "/repos/owner/repo/pulls",
            params={"state": "open"}
        )

    Post a comment on an issue:
        github_rest_api(
            "/repos/owner/repo/issues/123/comments",
            method="POST",
            body={"body": "Thanks for reporting this!"}
        )

    Create a new issue:
        github_rest_api(
            "/repos/owner/repo/issues",
            method="POST",
            body={"title": "Bug report", "body": "Description here"}
        )

    Update a pull request:
        github_rest_api(
            "/repos/owner/repo/pulls/456",
            method="PATCH",
            body={"state": "closed"}
        )

    Get repository information:
        github_rest_api("/repos/owner/repo")
    """
    if not endpoint.startswith("/"):
        endpoint = "/" + endpoint

    url = f"https://api.github.com{endpoint}"

    headers = {"Accept": accept_header}
    if "GITHUB_TOKEN" in os.environ:
        headers["Authorization"] = f'token {os.environ["GITHUB_TOKEN"]}'

    try:
        if method == "GET":
            resp = requests.get(url, headers=headers, params=params or {})
        elif method == "POST":
            resp = requests.post(url, headers=headers, params=params or {}, json=body)
        elif method == "PUT":
            resp = requests.put(url, headers=headers, params=params or {}, json=body)
        elif method == "PATCH":
            resp = requests.patch(url, headers=headers, params=params or {}, json=body)
        elif method == "DELETE":
            resp = requests.delete(url, headers=headers, params=params or {})
        else:
            raise ValueError(f"Unsupported HTTP method: {method}")

        # Check for errors
        if resp.status_code >= 400:
            raise ValueError(
                f"GitHub API request failed: HTTP {resp.status_code}\n"
                f"URL: {url}\n"
                f"Response: {resp.text}"
            )

        # Try to parse as JSON and format nicely
        try:
            data = resp.json()
            return json.dumps(data, indent=2)
        except json.JSONDecodeError:
            # Return raw text for non-JSON responses (like diffs)
            return resp.text

    except requests.RequestException as e:
        raise ValueError(f"GitHub API request failed: {str(e)}")


@registry.tool(tool_registry=web_research)
def github_graphql(
    query: str,
    variables: dict[str, Any] | None = None,
) -> str:
    """
    Executes a GraphQL query against the GitHub GraphQL API.

    The GitHub GraphQL API provides a more flexible and efficient way to retrieve
    exactly the data you need in a single request. Use this when:
    - You need to fetch related data in one request (reducing API calls)
    - You want to avoid over-fetching data
    - The REST API doesn't provide the data you need

    GraphQL API documentation: https://docs.github.com/en/graphql
    GraphQL Explorer: https://docs.github.com/en/graphql/overview/explorer

    Common query examples:

    # Get repository information:
    query {
      repository(owner: "owner", name: "repo") {
        name
        description
        stargazerCount
        forkCount
      }
    }

    # Get issue information with comments:
    query {
      repository(owner: "owner", name: "repo") {
        issue(number: 123) {
          title
          body
          comments(first: 10) {
            nodes {
              author { login }
              body
            }
          }
        }
      }
    }

    # Search repositories:
    query {
      search(query: "language:python stars:>1000", type: REPOSITORY, first: 10) {
        nodes {
          ... on Repository {
            name
            owner { login }
            stargazerCount
          }
        }
      }
    }

    Parameters
    ----------
    query : str
        The GraphQL query or mutation string.
    variables : dict, optional
        Variables to use in the query. These are referenced in the query with $variableName.

    Returns
    -------
    str
        The JSON response from the GraphQL API as a formatted string.

    Raises
    ------
    ValueError
        If the API request fails or returns errors.
    """
    url = "https://api.github.com/graphql"

    headers = {"Accept": "application/json"}
    if "GITHUB_TOKEN" not in os.environ:
        raise ValueError(
            "GITHUB_TOKEN environment variable is required for GraphQL API access. "
            "The GraphQL API requires authentication."
        )

    headers["Authorization"] = f'token {os.environ["GITHUB_TOKEN"]}'

    payload: dict[str, Any] = {"query": query}
    if variables:
        payload["variables"] = variables

    try:
        resp = requests.post(url, headers=headers, json=payload)

        # Check for HTTP errors
        if resp.status_code >= 400:
            raise ValueError(
                f"GitHub GraphQL API request failed: HTTP {resp.status_code}\n"
                f"Response: {resp.text}"
            )

        data = resp.json()

        # Check for GraphQL errors
        if "errors" in data:
            errors = data["errors"]
            error_messages = "\n".join(
                [f"- {err.get('message', str(err))}" for err in errors]
            )
            raise ValueError(
                f"GitHub GraphQL API returned errors:\n{error_messages}\n\n"
                f"Full response: {json.dumps(data, indent=2)}"
            )

        return json.dumps(data, indent=2)

    except requests.RequestException as e:
        raise ValueError(f"GitHub GraphQL API request failed: {str(e)}")


@registry.tool(tool_registry=web_research)
def fetch_github_file(repo_url: str, file_path: str, branch: str | None = None) -> str:
    """
    Specialized tool to fetch the contents of a specific file from a repository on GitHub.
    
    For fetching file content from GitHub, prefer this tool over the generic REST API tool. Reasons:
    - This tool returns the actual content of the file as human readable string (not base64 encoded)
    - This tool is authenticated with a token, and thus less prone to rate limits than fetches of the "raw" URLs

    Parameters
    ----------
    repo_url : str
        The URL of the GitHub repository (e.g., https://github.com/user/repo).
    file_path : str
        The relative path to the file within the repo (e.g., README.md, src/main.py).
    branch : str, optional
        The branch name to use. If None, will use the default branch.
    """
    # Normalize and validate repo URL
    match = re.match(r"https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$", repo_url)
    if not match:
        raise ValueError(f"Invalid GitHub repo URL: {repo_url}")

    user, repo = match.groups()
    api_url = f"https://api.github.com/repos/{user}/{repo}"
    headers = {"Accept": "application/vnd.github.v3+json"}
    if "GITHUB_TOKEN" in os.environ:
        headers["Authorization"] = f'token {os.environ["GITHUB_TOKEN"]}'

    if branch is None:
        resp = requests.get(api_url, headers=headers)
        if resp.status_code != 200:
            raise ValueError(
                f"Unable to fetch repo metadata: HTTP {resp.status_code}, {resp.text}"
            )
        branch = resp.json().get("default_branch", "main")

    raw_url = f"https://raw.githubusercontent.com/{user}/{repo}/{branch}/{file_path}"
    resp = requests.get(raw_url, headers=headers)

    if resp.status_code != 200:
        raise ValueError(
            f"Unable to fetch file '{file_path}' on branch '{branch}': "
            f"HTTP {resp.status_code}, {resp.text}"
        )

    return resp.text
