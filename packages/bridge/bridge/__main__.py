"""Run AirKVM as a web server or an MCP stdio subprocess."""

import argparse


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stdio", action="store_true", help="run only the MCP stdio transport")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8030, help="HTTP port (default: 8030)")
    arguments = parser.parse_args()
    if arguments.stdio:
        from .mcp_server import create_mcp
        from .targets import TargetService

        service = TargetService.from_env()
        try:
            create_mcp(service).run(transport="stdio")
        finally:
            service.close()
    else:
        import uvicorn

        uvicorn.run("bridge.app:app", host=arguments.host, port=arguments.port)


if __name__ == "__main__":
    main()
