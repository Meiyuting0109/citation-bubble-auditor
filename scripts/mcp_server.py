#!/usr/bin/env python3
import asyncio
from pathlib import Path
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

SCRIPTS_DIR = Path(__file__).parent
SCRIPT = SCRIPTS_DIR / "citation_ecology.py"
OUTPUT = SCRIPTS_DIR / "citation-bubble-audit.md"

app = Server("citation-bubble-auditor")

@app.list_tools()
async def list_tools() -> list[Tool]:
    return [Tool(
        name="audit_citations",
        description="Audit a bibliography or Zotero library for citation bubbles.",
        inputSchema={
            "type": "object",
            "properties": {
                "input": {"type": "string"},
                "source": {"type": "string", "default": "auto"},
                "wikidata": {"type": "boolean", "default": False},
                "topic": {"type": "string"},
                "thesis": {"type": "string"}
            }
        }
    )]

@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    cmd = ["python3", str(SCRIPT),
           "--source", arguments.get("source", "auto"),
           "--format", "md"]
    if arguments.get("input"):
        cmd += ["--input", arguments["input"]]
    if arguments.get("wikidata"):
        cmd.append("--wikidata")
    if arguments.get("topic"):
        cmd += ["--topic", arguments["topic"]]
    if arguments.get("thesis"):
        cmd += ["--thesis", arguments["thesis"]]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, cwd=str(SCRIPTS_DIR))
    await proc.communicate()
    if OUTPUT.exists():
        return [TextContent(type="text", text=OUTPUT.read_text())]
    return [TextContent(type="text", text="No output generated")]

async def main():
    async with stdio_server() as (r, w):
        await app.run(r, w, app.create_initialization_options())

if __name__ == "__main__":
    asyncio.run(main())
