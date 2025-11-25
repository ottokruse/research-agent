# tools/aws_cli.py
import os
import pathlib
import shlex
import subprocess
from typing import Any

from generative_ai_toolkit.agent import registry

from tools.isengard_cli import get_isengard_credentials
from tools.registries import aws

BASE_DIR = pathlib.Path.cwd().resolve()


@registry.tool(tool_registry=aws)
def execute_aws_command(
    command: str,
    timeout: int = 60,
    region: str | None = None,
    output_format: str = "json",
    account_name_isengard: str | None = None,
    profile: str | None = None,
    access_key_id: str | None = None,
    secret_access_key: str | None = None,
    session_token: str | None = None,
) -> dict[str, Any]:
    """
    Execute an arbitrary AWS CLI command and return the output.

    Uses shell-style parsing (shlex.split()) to properly handle quoted arguments.
    Command is executed in the current working directory.

    WARNING: Be cautious when executing commands that modify AWS resources.
    Always verify the command and its parameters before execution.
    Consider using read-only commands (describe*, list*, get*) when possible.

    Parameters
    ----------
    command : str
        The full AWS CLI command to execute, including "aws" prefix.
        Supports shell-style quoting for complex arguments.

        Examples:
        - "aws s3 ls"
        - "aws ec2 describe-instances"
        - "aws s3 cp s3://bucket/file.txt ./local-file.txt"
        - 'aws dynamodb query --table-name Users --key-condition-expression "UserId = :uid" --expression-attribute-values \'{":uid": {"S": "123"}}\'
        - "aws lambda list-functions --max-items 10"
        - "aws cloudformation describe-stacks --stack-name my-stack"
    timeout : int
        Command execution timeout in seconds (default: 60).
        Increase for long-running operations like large S3 uploads.
    region : str | None
        AWS region to use for the command (e.g., "us-east-1", "eu-west-1").
        If None, uses the default region from AWS config or environment.
    output_format : str
        Output format for AWS CLI. Options: "json" (default), "text", "table", "yaml".
        JSON is recommended for programmatic parsing.
    account_name_isengard : str | None
        The AWS Isengard account name. This is used for accounts that are managed by AWS Isengard.
        If provided, AWS credentials will be acquired for that account automatically via isengardcli,
        and in that case you should not provide a profile
    profile : str | None
        AWS CLI profile to use (from ~/.aws/credentials or ~/.aws/config).
    access_key_id : str | None
        AWS Access Key ID for temporary credentials (e.g., from assume-role).
        Must be used together with secret_access_key.
        If provided, these credentials take precedence over account_name_isengard, profile and environment variables.
    secret_access_key : str | None
        AWS Secret Access Key for temporary credentials (e.g., from assume-role).
        Must be used together with access_key_id.
    session_token : str | None
        AWS Session Token for temporary credentials (e.g., from assume-role).
        Optional, but typically required when using temporary credentials from assume-role.

    Additional Info
    ---------------

    **Common AWS Services:**
    - EC2: `aws ec2 describe-instances`, `aws ec2 start-instances`, `aws ec2 stop-instances`
    - S3: `aws s3 ls`, `aws s3 cp`, `aws s3 sync`
    - Lambda: `aws lambda list-functions`, `aws lambda invoke`
    - DynamoDB: `aws dynamodb scan`, `aws dynamodb query`, `aws dynamodb get-item`
    - CloudFormation: `aws cloudformation describe-stacks`, `aws cloudformation list-stacks`
    - IAM: `aws iam list-users`, `aws iam get-user`
    - RDS: `aws rds describe-db-instances`
    - CloudWatch: `aws cloudwatch get-metric-statistics`, `aws logs tail`
    - ECS: `aws ecs list-clusters`, `aws ecs describe-services`
    - EKS: `aws eks list-clusters`, `aws eks describe-cluster`

    **Tips:**
    - Use `--query` parameter for filtering JSON output
    - Use `--filters` for EC2 and other services to narrow results
    - Use `--max-items` to limit large result sets
    - Prefer the wait operation over polling, e.g.: `aws cloudformation wait stack-delete-complete --stack-name MyStack`
    - For S3 operations, consider using `--dryrun` for testing
    - Check AWS CLI documentation: https://awscli.amazonaws.com/v2/documentation/api/latest/index.html
    """
    # Use shlex.split() for proper shell-style parsing
    try:
        cmd_parts = shlex.split(command)
    except ValueError as e:
        raise ValueError(f"Failed to parse command: {command}") from e

    # Validate command starts with "aws"
    if not cmd_parts or cmd_parts[0] != "aws":
        raise RuntimeError("Command must start with 'aws'")

    # Add global AWS CLI options if specified
    if region:
        cmd_parts.extend(["--region", region])

    if profile:
        cmd_parts.extend(["--profile", profile])

    # Add output format if not already specified
    if "--output" not in cmd_parts:
        cmd_parts.extend(["--output", output_format])

    # Use isengard credentials
    if not access_key_id and account_name_isengard:
        credentials = get_isengard_credentials(account_name_isengard)
        if "success" in credentials and not credentials["success"]:
            # Credential retrieval failed
            return credentials
        access_key_id = credentials["aws_access_key_id"]
        secret_access_key = credentials["aws_secret_access_key"]
        session_token = credentials["aws_session_token"]

    # Prepare environment variables for temporary credentials
    env = os.environ.copy()

    if access_key_id and secret_access_key:
        env["AWS_ACCESS_KEY_ID"] = access_key_id
        env["AWS_SECRET_ACCESS_KEY"] = secret_access_key
        if session_token:
            env["AWS_SESSION_TOKEN"] = session_token

    # Execute the AWS command
    result = subprocess.run(
        cmd_parts,
        cwd=BASE_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
        timeout=timeout,
        env=env,
    )

    return {
        "success": result.returncode == 0,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "returncode": result.returncode,
    }
