#!/usr/bin/env python3
"""
Pomera MCP Server - Exposes Pomera text tools via Model Context Protocol

This is a standalone MCP server that exposes Pomera's text manipulation tools
to external AI assistants like Claude Desktop, Cursor, and other MCP clients.

Usage:
    python pomera_mcp_server.py

Configuration for Claude Desktop (claude_desktop_config.json):
    {
        "mcpServers": {
            "pomera": {
                "command": "python",
                "args": ["C:/path/to/Pomera-AI-Commander/pomera_mcp_server.py"],
                "timeout": 3600
            }
        }
    }

Configuration for Cursor (.cursor/mcp.json):
    {
        "mcpServers": {
            "pomera": {
                "command": "python",
                "args": ["C:/path/to/Pomera-AI-Commander/pomera_mcp_server.py"],
                "timeout": 3600
            }
        }
    }

Timeout: The "timeout": 3600 prevents request timeouts during long-running
AI operations (research, deepreasoning). Default MCP client timeout is 60s,
but AI calls with web search + reasoning can take 60-300s.

Available Tools:
    Run `python pomera_mcp_server.py --list-tools` for the current tool list.
    The public MCP surface is consolidated into 12 tools; legacy tool names
    still work as hidden execution aliases for backwards compatibility.

Author: Pomera AI Commander
License: MIT
"""

import sys
import os

# deepdiff (used by smart_diff) imports numpy (helper.py) and pandas/polars
# (deephash.py) when they are installed.
# numpy's OpenBLAS commits ~30 MB per CPU core (~740 MB on 24 cores);
# Pomera uses neither for MCP work.
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")
for _mod in ("pandas", "polars"):
    sys.modules.setdefault(_mod, None)  # deepdiff treats this as "not installed"

import json
import logging
import argparse

# Add project root to path for imports
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Configure logging to stderr (stdout is used for MCP communication)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stderr
)
logger = logging.getLogger(__name__)

# Import version from unified version module
try:
    from pomera.version import __version__
except ImportError:
    __version__ = "unknown"


def main():
    """Main entry point for the Pomera MCP server."""
    # MCP JSON-RPC is UTF-8, and several tool descriptions/results contain
    # Unicode symbols. Windows consoles can default to cp1252 and fail on print().
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="Pomera MCP Server - Expose text tools via Model Context Protocol"
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug logging"
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"pomera-mcp-server {__version__}"
    )
    parser.add_argument(
        "--list-tools",
        action="store_true",
        help="List available tools and exit"
    )
    parser.add_argument(
        "--call",
        metavar="TOOL_NAME",
        help="Call a tool directly and exit (bypasses MCP protocol)"
    )
    parser.add_argument(
        "--args",
        metavar="JSON",
        default="{}",
        help="JSON arguments for --call (default: {})"
    )
    parser.add_argument(
        "--data-dir",
        metavar="PATH",
        help="Explicit data directory path (overrides config). Sets POMERA_DATA_DIR env var."
    )
    parser.add_argument(
        "--config-dir",
        metavar="PATH",
        help="Explicit config directory path. Sets POMERA_CONFIG_DIR env var."
    )
    
    args = parser.parse_args()
    
    # Set environment variables from CLI arguments BEFORE importing modules
    if args.data_dir:
        os.environ["POMERA_DATA_DIR"] = args.data_dir
        logger.info(f"Using explicit data directory: {args.data_dir}")
    if args.config_dir:
        os.environ["POMERA_CONFIG_DIR"] = args.config_dir
        logger.info(f"Using explicit config directory: {args.config_dir}")
    
    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)
        logger.debug("Debug logging enabled")
    
    # Import MCP modules
    try:
        from core.mcp.tool_registry import ToolRegistry
        from core.mcp.server_stdio import StdioMCPServer
    except ImportError as e:
        logger.error(f"Failed to import MCP modules: {e}")
        logger.error("Make sure you're running from the Pomera-AI-Commander directory")
        sys.exit(1)
    
    # Create tool registry
    try:
        registry = ToolRegistry()
        logger.info(f"Loaded {len(registry)} tools")
    except Exception as e:
        logger.error(f"Failed to create tool registry: {e}")
        sys.exit(1)
    
    # Startup dependency check — log missing optional deps to stderr.
    # Skipped in the frozen exe: it has no package metadata, so the check would
    # import every optional package and reload the GUI stack.
    if not getattr(sys, "frozen", False):
        try:
            from core.dependency_registry import get_startup_summary
            dep_summary = get_startup_summary()
            if dep_summary:
                print(dep_summary, file=sys.stderr, flush=True)
        except Exception:
            pass  # Non-critical — don't block startup
    
    # List tools mode
    if args.list_tools:
        print("Available Pomera MCP Tools:")
        print("-" * 60)
        for tool in registry.list_tools():
            print(f"\n{tool.name}")
            print(f"  {tool.description}")
            if "properties" in tool.inputSchema:
                print("  Parameters:")
                for prop_name, prop_def in tool.inputSchema["properties"].items():
                    prop_type = prop_def.get("type", "any")
                    prop_desc = prop_def.get("description", "")
                    required = prop_name in tool.inputSchema.get("required", [])
                    req_marker = "*" if required else ""
                    print(f"    - {prop_name}{req_marker} ({prop_type}): {prop_desc}")
        return
    
    # One-shot call mode
    if args.call:
        try:
            tool_args = json.loads(args.args)
        except json.JSONDecodeError as e:
            print(f"Error: Invalid JSON in --args: {e}", file=sys.stderr)
            sys.exit(1)
        
        if args.call not in registry:
            print(f"Error: Unknown tool '{args.call}'", file=sys.stderr)
            print(f"Available tools: {', '.join(registry.get_tool_names())}", file=sys.stderr)
            sys.exit(1)
        
        try:
            result = registry.execute(args.call, tool_args)
            output = result.to_dict()
            # For simple text results, just print the text
            if len(output.get('content', [])) == 1 and output['content'][0].get('type') == 'text':
                print(output['content'][0]['text'])
            else:
                print(json.dumps(output, indent=2, ensure_ascii=False))
            sys.exit(1 if result.isError else 0)
        except Exception as e:
            print(f"Error executing tool: {e}", file=sys.stderr)
            sys.exit(1)
        return
    
    # Create and run server
    server = StdioMCPServer(
        tool_registry=registry,
        server_name="pomera-mcp-server",
        server_version=__version__
    )
    
    logger.info("Starting Pomera MCP Server...")
    logger.info(f"Available tools: {', '.join(registry.get_tool_names())}")
    
    try:
        # Run synchronously (simpler for stdio)
        server.run_sync()
    except KeyboardInterrupt:
        logger.info("Server interrupted by user")
    except Exception as e:
        logger.exception(f"Server error: {e}")
        sys.exit(1)
    
    logger.info("Server shutdown complete")


if __name__ == "__main__":
    main()

