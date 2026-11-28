"""Allowlisting forward proxy, the only network path of a browser worker container.

Standard library only so it can run as a sidecar from a minimal image. It permits HTTP CONNECT
(HTTPS) and plain HTTP requests solely to allowlisted domains and only when every address the
name resolves to is globally routable, which blocks SSRF to loopback, private ranges, link-local
(cloud metadata) and carrier NAT. The connection is made to the address that was checked, so DNS
rebinding between check and connect is not possible. Every decision is logged as one JSON line.

Environment: EGRESS_ALLOWED_DOMAINS (comma list, `example.com` or `*.example.com`),
EGRESS_ALLOW_HTTP=1 to also allow port 80, EGRESS_PORT (default 3128), EGRESS_ALLOW_PRIVATE=1
(tests only: lets the proxy reach private addresses such as a local fixture server).
"""
import asyncio
import fnmatch
import ipaddress
import json
import os
import socket
import sys
import time
from urllib.parse import urlsplit

MAX_HEADER_BYTES = 65_536
IDLE_SECONDS = 30
MAX_BYTES_PER_CONNECTION = 50_000_000
MAX_CONNECTIONS = 64


def host_allowed(host: str, patterns: list[str]) -> bool:
    host = host.lower().rstrip(".")
    return any(
        host == pattern or (pattern.startswith("*.") and fnmatch.fnmatch(host, pattern))
        for pattern in patterns
    )


class Denied(Exception):
    pass


class Policy:
    def __init__(self, patterns: list[str], allow_http: bool = False,
                 allow_private: bool = False) -> None:
        self.patterns = [item.strip().lower() for item in patterns if item.strip()]
        self.allow_http = allow_http
        self.allow_private = allow_private

    def check(self, host: str, port: int) -> str:
        """Return the address to connect to, or raise Denied with the reason."""
        if port not in ({443, 80} if self.allow_http else {443}):
            raise Denied(f"port {port} is not permitted")
        if not host_allowed(host, self.patterns):
            raise Denied("domain is not on the allowlist")
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise Denied("name does not resolve") from exc
        addresses = [info[4][0] for info in infos]
        if not addresses:
            raise Denied("name does not resolve")
        if not self.allow_private:
            for address in addresses:
                if not ipaddress.ip_address(address).is_global:
                    raise Denied("resolves to a non-public address")
        return str(addresses[0])


def log(**fields: object) -> None:
    print(json.dumps({"t": round(time.time(), 3), **fields}), flush=True)


async def pipe(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, budget: list[int]
) -> None:
    try:
        while True:
            data = await asyncio.wait_for(reader.read(65536), IDLE_SECONDS)
            if not data:
                break
            budget[0] -= len(data)
            if budget[0] < 0:
                break
            writer.write(data)
            await writer.drain()
    except (TimeoutError, ConnectionError, OSError):
        pass
    finally:
        writer.close()


async def refuse(writer: asyncio.StreamWriter, status: str = "403 Forbidden") -> None:
    writer.write(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
    try:
        await writer.drain()
    finally:
        writer.close()


class Proxy:
    def __init__(self, policy: Policy) -> None:
        self.policy = policy
        self._slots = asyncio.Semaphore(MAX_CONNECTIONS)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async with self._slots:
            try:
                await self._serve(reader, writer)
            except (TimeoutError, ConnectionError, OSError, ValueError):
                writer.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        if len(head) > MAX_HEADER_BYTES:
            await refuse(writer, "431 Request Header Fields Too Large")
            return
        request_line, _, rest = head.partition(b"\r\n")
        method, target, _version = request_line.decode("latin-1").split(" ", 2)
        if method.upper() == "CONNECT":
            host, _, port_text = target.rpartition(":")
            port = int(port_text)
            tunnel = True
        else:
            parts = urlsplit(target)
            if parts.scheme != "http" or not parts.hostname:
                await refuse(writer, "400 Bad Request")
                return
            host, port, tunnel = parts.hostname, parts.port or 80, False
        host = host.strip("[]")
        try:
            address = self.policy.check(host, port)
        except Denied as exc:
            log(event="denied", method=method, host=host, port=port, reason=str(exc))
            await refuse(writer)
            return
        try:
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(address, port), 10
            )
        except (TimeoutError, OSError):
            log(event="unreachable", host=host, port=port)
            await refuse(writer, "502 Bad Gateway")
            return
        log(event="allowed", method=method, host=host, port=port)
        if tunnel:
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
        else:
            path = (urlsplit(target).path or "/") + (
                "?" + urlsplit(target).query if urlsplit(target).query else "")
            lines = [f"{method} {path} HTTP/1.1"] + [
                line.decode("latin-1") for line in rest.split(b"\r\n")
                if line and not line.lower().startswith((b"proxy-", b"connection:"))
            ] + ["Connection: close", "", ""]
            upstream_writer.write("\r\n".join(lines).encode("latin-1"))
        budget = [MAX_BYTES_PER_CONNECTION]
        await asyncio.gather(pipe(reader, upstream_writer, budget),
                             pipe(upstream_reader, writer, budget))


async def serve(policy: Policy, port: int) -> None:
    proxy = Proxy(policy)
    server = await asyncio.start_server(proxy.handle, "0.0.0.0", port)  # noqa: S104 - sidecar
    log(event="listening", port=port, allowlist=policy.patterns)
    async with server:
        await server.serve_forever()


def main() -> int:
    policy = Policy(
        os.environ.get("EGRESS_ALLOWED_DOMAINS", "").split(","),
        allow_http=os.environ.get("EGRESS_ALLOW_HTTP") == "1",
        allow_private=os.environ.get("EGRESS_ALLOW_PRIVATE") == "1",
    )
    asyncio.run(serve(policy, int(os.environ.get("EGRESS_PORT", "3128"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
