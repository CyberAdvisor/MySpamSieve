"""Importing this stops the program from reaching anything but this Mac, so a
mistake in a test can't contact a real mail server."""
import socket


class Blocked(OSError):
    pass


def _check(address):
    if isinstance(address, tuple) and address[0] != "127.0.0.1":
        raise Blocked(f"A test tried to reach {address[0]}")


class Socket(socket.socket):
    def connect(self, address):
        _check(address)
        return super().connect(address)

    def connect_ex(self, address):
        _check(address)
        return super().connect_ex(address)

    def sendto(self, data, *rest):
        _check(rest[-1])
        return super().sendto(data, *rest)


_look_up = socket.getaddrinfo


def getaddrinfo(host, *rest, **more):
    _check((host,))
    return _look_up(host, *rest, **more)


socket.socket, socket.getaddrinfo = Socket, getaddrinfo
