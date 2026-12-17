#!/usr/bin/env python3
"""Passive DISC multicast discovery. No probes, connections or automatic control.

The V2.57 announcement is the literal product name, not a FiiO Link frame. V2.73
announces a small JSON object with the device name, MAC and Link ports.
Addresses are untrusted hints from UDP, not authenticated device identities.
"""
import argparse
import ipaddress
import json
import math
import socket
import time

GROUP = '224.0.0.255'
PORT = 12101
PAYLOAD = b'SNOWSKY DISC'


def interface_address(value):
    address = ipaddress.IPv4Address(value)
    if address.is_unspecified or address.is_multicast or int(address) == 0xffffffff:
        raise ValueError('choose a specific local unicast IPv4 interface address')
    return str(address)


JSON_FIELDS = {'device', 'mac', 'tcp_port', 'websocket_port', 'protocol'}


def _port(value):
    # The stock beacon prints ports with "%u" inside quotes.
    if not isinstance(value, str) or not value.isascii() or not value.isdigit() or len(value) > 5:
        raise ValueError('invalid port')
    port = int(value)
    if not 0 < port < 65536:
        raise ValueError('invalid port')
    return port


def _text(value, limit=32):
    if not isinstance(value, str) or not 0 < len(value) <= limit or not value.isprintable():
        raise ValueError('invalid text field')
    return value


def announcement(data, peer):
    """Recognize only the observed DISC payloads, without trusting arbitrary names.

    The HTTP port is not announced; 12103 is the stock default, not a claim.
    """
    if data == PAYLOAD:
        address = interface_address(peer[0])
        return {'name': PAYLOAD.decode('ascii'), 'host': address,
                'source_port': peer[1], 'tcp_port': 12100, 'http_port': 12103}
    if not data.startswith(b'{') or len(data) > 512:
        return None
    try:
        value = json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(value, dict) or set(value) != JSON_FIELDS or value['device'] != PAYLOAD.decode('ascii'):
        return None
    try:
        return {'name': value['device'], 'host': interface_address(peer[0]), 'source_port': peer[1],
                'tcp_port': _port(value['tcp_port']), 'websocket_port': _port(value['websocket_port']),
                'http_port': 12103, 'mac': _text(value['mac']), 'protocol': _text(value['protocol'])}
    except ValueError:
        return None


def listen(interface):
    interface = interface_address(interface)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # macOS multicast sockets need port reuse to coexist with other listeners.
        if hasattr(socket, 'SO_REUSEPORT'):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        sock.bind(('', PORT))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                        socket.inet_aton(GROUP) + socket.inet_aton(interface))
        return sock
    except BaseException:
        sock.close()
        raise


def observe(sock, seconds):
    """Bounded stream; unknown packets are ignored and never auto-connected."""
    if not math.isfinite(seconds) or not 0 < seconds <= 300:
        raise ValueError('observation duration must be in (0, 300] seconds')
    deadline = time.monotonic() + seconds
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        sock.settimeout(remaining)
        try:
            data, peer = sock.recvfrom(2048)
        except socket.timeout:
            return
        try:
            value = announcement(data, peer)
        except ValueError:
            continue
        if value is not None:
            yield time.monotonic(), value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--interface', required=True, help='local IPv4 address, not device IP')
    parser.add_argument('--seconds', type=float, default=15)
    args = parser.parse_args()
    started = time.monotonic()
    with listen(args.interface) as sock:
        for stamp, value in observe(sock, args.seconds):
            print(json.dumps(dict(value, elapsed=round(stamp - started, 3))), flush=True)


if __name__ == '__main__':
    main()
