"""Serve FastAPI on both IP families for Railway healthchecks and private networking."""

import logging
import os
import socket

import uvicorn

logger = logging.getLogger("server")


def _listen(family: int, address: str, port: int) -> socket.socket:
    listener = socket.socket(family, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if family == socket.AF_INET6:
            listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        listener.bind((address, port))
        listener.listen(socket.SOMAXCONN)
        listener.setblocking(False)
        return listener
    except Exception:
        listener.close()
        raise


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    listeners: list[socket.socket] = []
    try:
        for family, address in ((socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::")):
            try:
                listeners.append(_listen(family, address, port))
            except OSError:
                logger.exception("Could not bind the API listener for %s", address)
        if not listeners:
            raise RuntimeError("Could not bind an API listener on IPv4 or IPv6.")

        server = uvicorn.Server(uvicorn.Config("app.main:app", host="::", port=port, log_level="info"))
        server.run(sockets=listeners)
    finally:
        for listener in listeners:
            listener.close()


if __name__ == "__main__":
    main()
