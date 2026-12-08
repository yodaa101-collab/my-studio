"""Restrict Python socket calls in the separately installed worker runtime."""

import os
import sys

def _check_address(address):
    if (
        not isinstance(address, tuple)
        or not address
        or address[0] not in ("127.0.0.1", "::1")
    ):
        raise PermissionError("My Studio workers can use only local loopback addresses.")


def _isolate(event, args):
    if event in ("socket.bind", "socket.connect"):
        _check_address(args[1])
    if event in ("socket.sendto", "socket.sendmsg"):
        _check_address(args[1])
    if event == "socket.getaddrinfo":
        _check_address((args[0], args[1]))
    if event in ("socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo"):
        raise PermissionError("DNS is disabled for My Studio workers.")


sys.addaudithook(_isolate)

# Keep the packaged worker location from being shadowed by another site hook.
os.environ["MYSTUDIO_ISOLATION"] = "enabled"
