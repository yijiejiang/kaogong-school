"""Stdio MCP server exposing Kaogong business tools to DeepSeek Harness.

The Harness runtime launches this process through its mcp-manager plugin. The
backend interpreter (with all application dependencies) is used so tool calls
share the same database, OCR pipeline and validation as the web app.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from typing import Any

from app.db.session import SessionLocal, engine
from app.services.dsh_tools import TOOL_SPECS, DshToolError, dispatch_tool

logger = logging.getLogger("kaogong.dsh_mcp")


def _write(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result(message_id: Any, result: dict[str, Any]) -> None:
    _write({"jsonrpc": "2.0", "id": message_id, "result": result})


def _error(message_id: Any, code: int, text: str) -> None:
    _write({"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": text}})


async def _call_tool(name: str, arguments: Any) -> dict[str, Any]:
    try:
        async with SessionLocal() as db:
            payload = await dispatch_tool(db, name, arguments)
        return {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "isError": False,
        }
    except DshToolError as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    except Exception as exc:
        logger.exception("DeepSeek Harness tool %s failed", name)
        return {
            "content": [
                {"type": "text", "text": f"工具执行失败：{type(exc).__name__}: {str(exc)[:300]}"}
            ],
            "isError": True,
        }


async def serve() -> None:
    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        method = message.get("method")
        message_id = message.get("id")
        if message_id is None:
            # Notifications such as notifications/initialized need no response.
            continue
        if method == "initialize":
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            _result(message_id, {
                "protocolVersion": params.get("protocolVersion") or "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "kaogong-business-tools", "version": "0.1.0"},
            })
        elif method == "ping":
            _result(message_id, {})
        elif method == "tools/list":
            _result(message_id, {"tools": TOOL_SPECS})
        elif method == "tools/call":
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            name = str(params.get("name") or "")
            arguments = params.get("arguments")
            _result(message_id, await _call_tool(name, arguments))
        else:
            _error(message_id, -32601, f"Method not found: {method}")
    await engine.dispose()


def main() -> None:
    logging.basicConfig(
        level=logging.WARNING,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(serve())


if __name__ == "__main__":
    main()
