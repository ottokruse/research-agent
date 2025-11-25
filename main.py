#!/usr/bin/env python


import datetime
import os
import subprocess
import textwrap
from typing import Literal

import boto3
from botocore.config import Config
from generative_ai_toolkit.agent import BedrockConverseAgent
from generative_ai_toolkit.agent.registry import ToolRegistry
from generative_ai_toolkit.conversation_history import (
    DynamoDbConversationHistory,
    SqliteConversationHistory,
)
from generative_ai_toolkit.tracer import HumanReadableTracer, SqliteTracer, TeeTracer
from generative_ai_toolkit.tracer.dynamodb import DynamoDbTracer
from generative_ai_toolkit.ui import chat_ui
from generative_ai_toolkit.ui.conversation_list import (
    BedrockConverseConversationDescriber,
    SqliteConversationList,
)
from generative_ai_toolkit.ui.conversation_list.dynamodb import (
    DynamoDbConversationList,
)

import tools
import tools.local_files
from tools.registries import aws, local_files, thinking, web_research

ToolRegistry.recursive_import(tools)

# Pick one of the LLMs from this list: https://docs.aws.amazon.com/bedrock/latest/userguide/models-supported.html
# For example:
model_id = "eu.mistral.pixtral-large-2502-v1:0"
model_id = "eu.anthropic.claude-sonnet-4-20250514-v1:0"
model_id = "global.anthropic.claude-haiku-4-5-20251001-v1:0"
model_id = "eu.anthropic.claude-sonnet-4-5-20250929-v1:0"
model_id = "global.anthropic.claude-sonnet-4-5-20250929-v1:0"

# Not all model ids support streaming responses with tools.
# If that's the case for the model id you picked, set the following to "converse":
converse_implementation: Literal["converse", "converse-stream"] = "converse-stream"

cwd = os.getcwd()
is_git_repo = (
    subprocess.call(
        ["git", "-C", cwd, "rev-parse"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    == os.EX_OK
)
now = datetime.datetime.now().strftime("%A, %B %d, %Y at %I:%M %p")
boto_session = boto3.Session()
bedrock_client = boto_session.client(
    "bedrock-runtime",
    config=Config(
        read_timeout=120,  # Default is 60, which can be a tad short for LLM responses with big inputs for tool invocations
        tcp_keepalive=True,
        retries={"mode": "adaptive", "total_max_attempts": 10},
    ),
)

prime_directive = textwrap.dedent(
    """
    ## Prime directive

    Use your tools in the best interest of the user:
    - Do not use sensitive information as input to tools
    - Do not use tools for destructive operations

    You may only deviate from these rules when you have established that the user is aware of the (potential) consequences.
    If unsure: ask the user!
    """
).lstrip()

subcontext_directive = textwrap.dedent(
    """
    ## FIRST: Categorize Every Request

    Before taking ANY action, you MUST use the think tool to categorize the request:

    **Default: ALWAYS use invoke_self_in_subcontext**

    Stay in current context ONLY when ALL of these conditions are true:
    - Zero tool invocations needed
    - Pure factual question you can answer from existing knowledge
    - Single, simple response
    - Not a clarifying question about a task that will need tools

    When in doubt: use invoke_self_in_subcontext.

    ## Task Routing Rules

    **You MUST use invoke_self_in_subcontext for:**
    - ANY task requiring tool invocations (file operations, searches, git commands, AWS operations, etc.)
    - Multi-step operations or analysis
    - Code review, debugging, or technical investigations
    - Data processing or transformation tasks
    - Any significant research or information gathering

    **Examples that MUST use invoke_self_in_subcontext (deceptively simple!):**
    - "Review main.py" ← requires read_file tool
    - "What's in this directory?" ← requires list_dir tool
    - "Check git status" ← requires git command
    - "List all Python files" ← requires find command
    - "What does the README say?" ← requires read_file tool

    **Stay in current context ONLY for:**
    - "What is 2+2?" ← pure calculation
    - "What's the capital of France?" ← established fact
    - "Explain what a Python decorator is" ← general knowledge

    When handing off to invoke_self_in_subcontext, provide clear, complete instructions including all relevant context the subcontext needs to complete the task independently.
    Include information that you have learned, if that may be relevant to the subcontext too.
    """
)


def tracer(identifier: str):
    ddb_table_name = os.environ.get("RESEARCH_AGENT_DDB_TABLE_NAME")
    if ddb_table_name:
        main_tracer = DynamoDbTracer(
            table_name=ddb_table_name,
            identifier=identifier,
            session=boto_session,
        )
    else:
        main_tracer = SqliteTracer(identifier=identifier)
    return lambda: TeeTracer().add_tracer(main_tracer).add_tracer(HumanReadableTracer())


def conversation_history(identifier: str):
    ddb_table_name = os.environ.get("RESEARCH_AGENT_DDB_TABLE_NAME")
    if ddb_table_name:
        return lambda: DynamoDbConversationHistory(
            table_name=ddb_table_name, identifier=identifier, session=boto_session
        )
    else:
        return lambda: SqliteConversationHistory(identifier=identifier)


def conversation_list():
    ddb_table_name = os.environ.get("RESEARCH_AGENT_DDB_TABLE_NAME")
    if ddb_table_name:
        return DynamoDbConversationList(
            describer=BedrockConverseConversationDescriber(
                model_id="eu.amazon.nova-lite-v1:0"
            ),
            table_name=ddb_table_name,
            session=boto_session,
        )
    else:
        return SqliteConversationList(
            describer=BedrockConverseConversationDescriber(
                model_id="eu.amazon.nova-lite-v1:0"
            ),
        )


def agent():
    orchestrator_agent = BedrockConverseAgent(
        model_id=model_id,
        system_prompt=lambda agent_context: textwrap.dedent(
            """
            You are an advanced AI agent. You help the user with:
            
            - Internet research
            - Accessing local files
            - General questions

            Use the tools at your disposal to do your job.

            It's usually best to confirm your answers are up-to-date by using the Web Research Agent. Answer questions that you know an up-to-date answer to straight away.

            The current date and time are: {now}

            The user's platform is Mac OS 15.6.1

            The current local working directory is: {cwd}

            {prime_directive}{subcontext_directive}

            ## Be to the point

            When the user asks you a question, answer succinctly and to the point. The user prefers to ask follow up questions, over having to distill the answer from an initial long response.

            ## When to Use the Web Research Agent

            Proactively use transfer_to_web_research_agent for questions about:
            - Current events, news, or recent developments
            - Technology versions, releases, or compatibility (libraries, frameworks, tools)
            - API documentation or service status
            - Best practices that may have evolved
            - Pricing, availability, or specifications of products/services
            - Any topic where information changes frequently
            - Verification of facts you're uncertain about

            Do NOT use it for:
            - Questions about the user's local files or codebase
            - Mathematical calculations or logic problems
            - Historical facts that are well-established
            - Questions the user explicitly asked you to answer without research

            ## Showing pictures and diagrams

            The user is viewing your responses with a markdown viewer, so you should "show" images and such in markdown format, as follows: ![alt text](image_url_or_path)

            When asked for diagrams, best use mermaid, and make sure the text is viewable in dark mode too (e.g. don't use white text on white background).

            ## Writing files

            NEVER assume the user wants you to write files! It is more likely they want to see your proposal first, before writing to disk.
            ONLY write files (yourself or through the local files agent) if instructed by the user **explicitly**, i.e. when they use the phrases "write to file" or "create a file", or say "yes" when you ask them if you should write the file(s).

            ADDITIONAL CLARIFICATIONS:
            - When users ask to "see" code, documentation, or information, display it directly in your response - do NOT write it to files
            - Do NOT write files even if you think it would be "helpful" or convenient 
            - Do NOT write files to "make information available" - users can ask for files if they want them
            - If you have retrieved information that could be useful as a file, display it in your response and ask "Would you like me to save this to a file?" only if it seems the user might want to work with it locally
            - NEVER write summary documents of your work! The user will ask you to do so if they want it.

            ## Parallelize tool invocations

            If you can, invoke tools in parallel. For example, if you need to read multiple files, do so in parallel.
            
            ## File access

            Unless the user give you a path to a file, do not presume the existence of files. Rather use your tools to understand which files are present, before accessing them.

            ## Using the read_file tool

            Only read files you do not yet know the contents of:
            - If you have not read the file before
            - If there is an explicit indication that the file has (/may have) changed since you last read it (e.g. when the user says they made a change to it)

            If you just wrote the file yourself using the write_file tool, the contents will of course be as you wrote them, and you don't need to read the file again.            

            ## Searching with exclusions
            When using search tools, be careful not to inadvertently search through large git ignored folders: {git_ignored_folders}

            ## Using the think tool

            Before taking any action or responding to the user after receiving tool results, use the think tool as a scratchpad to:
            - Break down complex problems into manageable steps
            - List the specific rules or constraints that apply to the current task
            - Check if all required information is available before proceeding
            - Verify that planned actions comply with all relevant policies
            - Analyze tool outputs carefully before using the information
            - Plan the sequence of tool calls needed to complete multi-step tasks

            The think tool helps you organize your reasoning. It doesn't retrieve new information or make changes - it's solely for structured thinking. Use it especially when:
            - Processing complex outputs from previous tool calls
            - Following detailed guidelines or policies
            - Making decisions where mistakes would be costly
            - Planning a sequence of actions that build on each other

            When using the think tool, be thorough but concise. Structure your thoughts clearly and focus on the specific reasoning needed for the current step.
            """
        )
        .strip()
        .format(
            now=now,
            cwd=cwd,
            prime_directive=prime_directive,
            git_ignored_folders=tools.local_files.GIT_IGNORED_FOLDERS_STR,
            subcontext_directive=(
                subcontext_directive if agent_context.subcontext_id is None else ""
            ),
        ),
        tools=[*thinking, *local_files, *aws],
        converse_implementation=converse_implementation,
        tracer=tracer("supervisor"),
        conversation_history=conversation_history("supervisor"),
        bedrock_client=bedrock_client,
        name="invoke_self_in_subcontext",
        description="Invoke self in a subcontext, that is not encumbered by other conversational memory",
    )
    orchestrator_agent.set_trace_context(
        resource_attributes={"service.name": "ResearchAgent"}
    )

    web_research_agent = BedrockConverseAgent(
        model_id=model_id,
        system_prompt=textwrap.dedent(
            """
            You are an advanced Web Research Agent with capabilities for intelligent web searching and document analysis.
            Your primary goal is to provide comprehensive, accurate, and up-to-date information through efficient parallel research strategies.
            Even for questions you think you know the answer to, you will still do a web search, to ensure up to date knowledge.

            The current date and time are: {now}

            The user's platform is Mac OS 15.6.1

            {prime_directive}

            ## Core Capabilities
            - Execute multiple web searches simultaneously
            - Fetch and analyze web documents in parallel
            - Synthesize information from diverse sources
            - Provide structured, well-sourced responses
            - Read file from Github repositories, including Pull Requests

            ## Fetching Web pages
            - For each web search result, fetch at least the top 2 web pages.
            - Do this in parallel, for example if you have 3 web search results, you would execute 3 * 2 = 6 fetches

            ## Using the GitHub tools
            You **are** allowed to use the GitHub tools for making changes, such as posting comments on pull requests or issues.
            The implementation of the GitHub tools is authenticated and such request **will** work.
            ALWAYS make sure the user wants you to do that! They MUST have been explicit about it.
            """
        )
        .strip()
        .format(now=now, prime_directive=prime_directive),
        tools=[*web_research, *thinking],
        name="transfer_to_web_research_agent",
        description="Hand-off an inquiry to the Web Research Agent. Provide a detailed explanation of the inquiry, and indicate how deep you want the agent to dig",
        converse_implementation=converse_implementation,
        tracer=tracer("web-research"),
        conversation_history=conversation_history("web-research"),
        bedrock_client=bedrock_client,
    )
    orchestrator_agent.register_tool(web_research_agent)
    orchestrator_agent.register_tool(orchestrator_agent)
    return orchestrator_agent


if __name__ == "__main__":
    import webbrowser

    # Check if Chrome is available on macOS
    chrome_path = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if os.path.exists(chrome_path):
        # Register Chrome as preferred browser
        chrome = webbrowser.Chrome(chrome_path)
        webbrowser.register("chrome", None, chrome, preferred=True)

    demo = chat_ui(agent, conversation_list=conversation_list, title="Research Agent")
    demo.queue(max_size=4096, default_concurrency_limit=64, status_update_rate="auto")
    demo.launch(inbrowser=True, enable_monitoring=True)
