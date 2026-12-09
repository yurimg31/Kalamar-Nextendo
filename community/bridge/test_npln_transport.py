import io
import struct
import subprocess
import sys
import threading
import unittest
from unittest.mock import MagicMock, patch

import npln_transport as transport


class NetworkTransportTest(unittest.TestCase):
    def test_slow_nat_dns_allows_other_commands_and_reuses_the_lookup(self):
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]))
        pending = threading.Event()
        release = threading.Event()

        def resolve(*args):
            pending.set()
            if not release.wait(3):
                return []
            return [(2, 2, 17, "", ("8.8.4.4", 0))]

        with patch.object(transport.socket, "getaddrinfo", side_effect=resolve) as dns:
            try:
                self.assertIsNone(streams.nat_host(primary=False))
                self.assertTrue(pending.wait(1))
                self.assertEqual(streams.command(b"D", 0, 4, b""), (-11, b""))
                with patch.object(transport.socket, "socket"):
                    fd, _ = streams.command(b"O", 0, 2, b"")
                    self.assertGreater(fd, 0)
                    streams.close()
            finally:
                release.set()
                streams.nat_lookups[False].join(2)
            self.assertEqual(streams.command(b"D", 0, 4, b""), (4, bytes([8, 8, 4, 4])))
            dns.assert_called_once()

    def test_room_datagrams_use_the_games_endpoint_and_deliver_the_reply(self):
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]), io.StringIO(), online_play=True)
        remote = ("8.8.4.4", 6351)  # socket calls below are mocked
        endpoint = struct.pack("!H", remote[1]) + transport.socket.inet_aton(remote[0])
        with patch.object(transport.socket, "socket") as create, patch("builtins.print"):
            sock = create.return_value
            sock.connect_ex.return_value = 0
            sock.getsockname.return_value = ("192.0.2.22", 61558)
            sock.sendto.return_value = 4
            fd, _ = streams.command(b"O", 0, 2, b"")
            streams.command(b"B", fd, 61558, b"")
            def send():
                return streams.command(b"U", fd, 10, endpoint + b"game")[0]
            self.assertEqual(send(), -13)
            lobby, _ = streams.command(b"O", 0, 0, b"")
            streams.command(b"C", lobby, 443, b"")
            sock.recv.return_value = b"lobby"
            streams.command(b"R", lobby, 5, b"")
            sync, _ = streams.command(b"O", 0, 0, b"")
            streams.command(b"S", sync, int.from_bytes(bytes([8, 8, 8, 8]), "little"), b"")
            self.assertEqual(send(), -13)
            sock.recv.return_value = b"sync"
            streams.command(b"R", sync, 4, b"")
            sock.recvfrom.return_value = (b"in", remote)
            self.assertEqual(streams.command(b"V", fd, 32, b"")[0], -11)
            other, _ = streams.command(b"O", 0, 2, b"")
            self.assertEqual(streams.command(b"B", other, 0, b"")[0], 0)
            self.assertEqual(send(), 4)
            sock.sendto.assert_called_once_with(b"game", remote)
            self.assertEqual(streams.command(b"V", other, 32, b"")[0], -11)
            self.assertEqual(streams.command(b"V", fd, 32, b""), (8, endpoint + b"in"))
            last_packet = streams.peer_routes[fd][remote]
            with patch.object(transport.time, "monotonic", return_value=last_packet + 121):
                self.assertEqual(streams.command(b"V", fd, 32, b"")[0], -11)
            sock.recvfrom.return_value = (b"other", (remote[0], remote[1] + 1))
            self.assertEqual(streams.command(b"V", fd, 32, b"")[0], -11)
            for code in (10052, 10054):
                exc = OSError()
                exc.winerror = code
                sock.recvfrom.side_effect = exc
                self.assertEqual(streams.command(b"V", fd, 32, b"")[0], -11)
            sock.recvfrom.side_effect = None
            sock.recv.return_value = b""
            streams.command(b"R", sync, 4, b"")
            self.assertEqual(send(), -13)
            self.assertFalse(streams.peer_routes[fd])
            streams.command(b"X", fd, 0, b"")
            self.assertNotIn(fd, streams.peer_routes)

    def test_udp_self_send_requires_own_address_and_bound_port(self):
        log = io.StringIO()
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]), log)
        fd, _ = streams.command(b"O", 0, 2, b"")
        try:
            self.assertEqual(streams.command(b"B", fd, 0, b"")[0], 0)
            port = streams.sockets[fd].getsockname()[1]
            def send(host, target_port):
                packet = struct.pack("!H", target_port) + transport.socket.inet_aton(host) + b"local-test"
                return streams.command(b"U", fd, len(packet), packet)[0]
            self.assertEqual(send("127.0.0.1", port), -13)
            streams.lobby_replied = True
            self.assertEqual(send("192.168.7.9", port), -13)
            self.assertEqual(send("127.0.0.1", port - 1), -13)
            self.assertEqual(send("127.0.0.1", port), len(b"local-test"))
            self.assertTrue(transport.select.select([streams.sockets[fd]], [], [], 1)[0])
            size, reply = streams.command(b"V", fd, 128, b"")
            self.assertEqual(size, len(reply))
            self.assertEqual(reply, struct.pack("!H4B", port, 127, 0, 0, 1) + b"local-test")
            self.assertIn("pacote local recebido", log.getvalue())
            self.assertNotIn("192.168.7.9", log.getvalue())
        finally:
            streams.close()

    def test_denial_distinguishes_lost_address_from_registered_services_and_other_public_hosts(self):
        log = io.StringIO()
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]), log)
        streams.gamesync_hosts[42] = "192.0.2.5"
        streams.stun_hosts["192.0.2.6"] = True
        cases = (("0.0.0.0", "sem IPv4 de destino"), ("192.0.2.5", "Gamesync"),
                 ("192.0.2.6", "STUN"), ("8.8.4.4", "IPv4 público diferente"))
        for host, label in cases:
            streams.record_udp_denial(23, "envio", host, 13985)
            self.assertIn(label, log.getvalue().splitlines()[-1])
            self.assertNotIn(host, log.getvalue())

    def test_udp_ttl_keeps_the_integer_requested_by_the_game(self):
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]))
        fd, _ = streams.command(b"O", 0, 2, b"")
        try:
            for ttl in (1, 64, 255):
                self.assertEqual(streams.command(b"I", fd, ttl, b""), (0, b""))
                self.assertEqual(streams.command(b"G", fd, 8, b""), (ttl, b""))
            self.assertEqual(streams.command(b"I", fd, 256, b""), (-22, b""))
        finally:
            streams.close()

    def test_udp_diagnostic_distinguishes_directions_without_recording_address_or_payload(self):
        log = io.StringIO()
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]), log)
        peer = "192.0.2.87"
        with patch.object(transport.socket, "socket") as create:
            fd, _ = streams.command(b"O", 0, 2, b"")
            create.return_value.recvfrom.return_value = (b"private-data", (peer, 54000))
            packet = struct.pack("!H", 54000) + transport.socket.inet_aton(peer) + b"private-data"
            for _ in range(2):
                self.assertEqual(streams.command(b"U", fd, len(packet), packet)[0], -13)
                self.assertEqual(streams.command(b"V", fd, 64, b"")[0], -11)
            create.return_value.sendto.assert_not_called()
        lines = log.getvalue()
        self.assertEqual(len(lines.splitlines()), 2)
        self.assertIn("envio bloqueado", lines)
        self.assertIn("recebimento bloqueado", lines)
        self.assertNotIn(peer, lines)
        self.assertNotIn("private-data", lines)

    def test_route_uses_only_public_provider_addresses_and_the_configured_root(self):
        trust = MagicMock()
        trust.get_ca_certs.return_value = [b"example root"]
        def record(ip):
            return (2, 1, 6, "", (ip, 443))
        with patch.object(transport, "tenant_endpoint", return_value=("configured.test", trust)), \
             patch.object(transport.socket, "getaddrinfo", return_value=[record("127.0.0.1")]) as resolve:
            with self.assertRaises(transport.LoginError):
                transport.lobby_route({})
            resolve.return_value += [record("8.8.8.8")]
            self.assertEqual(transport.lobby_route({}), (bytes([8] * 4), b"example root"))
            self.assertEqual(resolve.call_args.args[:2], ("configured.test", 443))

    def test_stream_can_only_connect_to_the_configured_address(self):
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]))
        with patch.object(transport.socket, "socket") as create:
            sock = create.return_value
            sock.connect_ex.return_value = 10035
            fd, _ = streams.command(b"O", 0, 0, b"")
            self.assertEqual(streams.command(b"C", fd, 0, b""), (-115, b""))
            sock.connect_ex.assert_called_once_with(("192.0.2.1", 443))
            self.assertEqual(streams.command(b"C", fd, 7575, b""), (-115, b""))
            sock.connect_ex.assert_called_with(("192.0.2.1", 7575))
            self.assertEqual(streams.command(b"C", fd, 80, b""), (-13, b""))
            self.assertEqual(sock.connect_ex.call_count, 2)
            streams.command(b"X", fd, 0, b"")
            self.assertEqual(streams.command(b"R", fd, 1, b""), (-9, b""))
            sock.close.assert_called_once()

    def test_gamesync_uses_the_session_address_after_the_lobby_replies(self):
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]))
        def address(ip):
            return int.from_bytes(transport.socket.inet_aton(ip), "little")
        with patch.object(transport.socket, "socket") as create:
            sock = create.return_value
            sock.connect_ex.return_value = 10035
            lobby, _ = streams.command(b"O", 0, 0, b"")
            fd, _ = streams.command(b"O", 0, 0, b"")
            self.assertEqual(streams.command(b"S", fd, address("8.8.8.8"), b"")[0], -13)
            streams.command(b"C", lobby, 443, b"")
            sock.recv.return_value = b"lobby"
            streams.command(b"R", lobby, 10, b"")
            for ip in ("0.0.0.0", "127.0.0.1", "10.1.2.3", "169.254.169.254", "224.0.0.1"):
                self.assertEqual(streams.command(b"S", fd, address(ip), b"")[0], -13)
            self.assertEqual(streams.command(b"S", fd, address("8.8.8.8"), b"")[0], -115)
            sock.connect_ex.assert_called_with(("8.8.8.8", 7575))

    def test_nat_check_preserves_datagram_boundaries_and_source(self):
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]))
        streams.nat_primary = "192.0.2.1"
        endpoint = struct.pack("!H4B", 10025, 192, 0, 2, 1)
        with patch.object(transport.socket, "socket") as create:
            sock = create.return_value
            fd, _ = streams.command(b"O", 0, 2, b"")
            self.assertEqual(streams.command(b"B", fd, 0, b""), (0, b""))
            sock.bind.assert_called_once_with(("0.0.0.0", 0))
            sock.sendto.return_value = 3
            self.assertEqual(streams.command(b"U", fd, 9, endpoint+b"abc"), (3, b""))
            sock.sendto.assert_called_once_with(b"abc", ("192.0.2.1", 10025))
            self.assertEqual(streams.command(b"U", fd, 6, bytes(6))[0], -13)
            sock.recvfrom.return_value = (b"xyz", ("192.0.2.1", 10025))
            self.assertEqual(streams.command(b"V", fd, 8, b""), (8, endpoint+b"xy"))
            sock.recvfrom.return_value = (b"xyz", ("127.0.0.1", 10025))
            self.assertEqual(streams.command(b"V", fd, 8, b"")[0], -11)
            self.assertEqual(streams.command(b"S", fd, 0, b"")[0], -95)
            streams.command(b"X", fd, 0, b"")
            self.assertFalse(streams.udp)

    def test_pia_reachability_ports_are_scoped_to_provider(self):
        streams = transport.LobbyStreams(bytes([192, 0, 2, 9]))
        streams.nat_primary = "192.0.2.1"
        streams.nat_secondary = "192.0.2.2"
        with patch.object(transport.socket, "socket") as create, patch("builtins.print"):
            fd, _ = streams.command(b"O", 0, 2, b"")
            sock = create.return_value
            sock.sendto.return_value = 4
            for port in (33334, 33335):
                for host in (streams.nat_primary, streams.nat_secondary):
                    endpoint = struct.pack("!H", port) + transport.socket.inet_aton(host)
                    self.assertEqual(streams.command(b"U", fd, 10, endpoint + b"test"), (4, b""))
                    sock.sendto.assert_called_with(b"test", (host, port))
                    sock.recvfrom.return_value = (b"test", (host, port))
                    self.assertEqual(streams.command(b"V", fd, 10, b""), (10, endpoint + b"test"))
                self.assertEqual(streams.command(b"U", fd, 6, struct.pack("!H4B", port, 192, 0, 2, 8))[0], -13)
            self.assertEqual(streams.command(b"U", fd, 6, struct.pack("!H4B", 33336, 192, 0, 2, 1))[0], -13)
            primary = struct.pack("!H4B", 34343, 192, 0, 2, 1)
            secondary = struct.pack("!H4B", 34343, 192, 0, 2, 2)
            self.assertEqual(streams.command(b"U", fd, 10, primary + b"test")[0], -13)
            streams.lobby_replied = True
            lobby = struct.pack("!H4B", 34343, 192, 0, 2, 9)
            self.assertEqual(streams.command(b"U", fd, 10, lobby + b"test")[0], -13)
            self.assertEqual(streams.command(b"U", fd, 10, primary + b"test")[0], 4)
            self.assertEqual(streams.command(b"U", fd, 10, secondary + b"test")[0], -13)
            sock.recvfrom.return_value = (b"test", (streams.nat_primary, 34343))
            self.assertEqual(streams.command(b"V", fd, 10, b"")[0], -11)
            streams.command(b"X", fd, 0, b"")
            self.assertFalse(streams.udp_denials)

    def test_nat_names_resolve_independently_of_the_lobby_and_are_cached(self):
        streams = transport.LobbyStreams(bytes([192, 0, 2, 9]))
        with patch.object(transport.socket, "getaddrinfo") as dns:
            dns.side_effect = [[(2, 2, 17, "", (address, 0))] for address in ("8.8.8.8", "8.8.4.4")]
            for _ in range(2):
                for role, address in ((1, "8.8.8.8"), (0, "8.8.4.4")):
                    self.assertEqual(streams.command(b"D", role, 4, b""), (4, transport.socket.inet_aton(address)))
            self.assertEqual([call.args[0] for call in dns.call_args_list], ["nex.nextendo.network", "nat.nextendo.network"])

    def test_early_stun_checks_secondary_before_the_game_resolves_its_name(self):
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]))
        with patch.object(transport.socket, "getaddrinfo", return_value=[(2, 2, 17, "", ("8.8.8.8", 0))]) as dns, \
             patch.object(transport.socket, "socket") as create, patch("builtins.print"):
            fd, _ = streams.command(b"O", 0, 2, b"")
            create.return_value.sendto.return_value = 1
            for ip, result in (("8.8.4.4", -13), ("8.8.8.8", 1)):
                endpoint = struct.pack("!H", 3478) + transport.socket.inet_aton(ip)
                self.assertEqual(streams.command(b"U", fd, 7, endpoint + b"x")[0], result)
            dns.assert_called_once_with("nat.nextendo.network", None, transport.socket.AF_INET, transport.socket.SOCK_DGRAM)
            create.return_value.sendto.assert_called_once_with(b"x", ("8.8.8.8", 3478))

    def test_session_stun_recovers_only_3478_and_matches_the_reply(self):
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]))
        streams.nat_secondary = "192.0.2.2"
        def address(ip):
            return int.from_bytes(transport.socket.inet_aton(ip), "little")
        def endpoint(ip, port):
            return struct.pack("!H", port) + transport.socket.inet_aton(ip)
        host = "8.8.4.4"
        request = struct.pack("!HHI12s", 1, 0, 0x2112a442, b"transaction1")
        reply = b"\x01\x01" + request[2:]
        self.assertEqual(streams.command(b"A", 0, address(host), b"")[0], -13)
        streams.lobby_replied = True
        for ip in ("0.0.0.0", "127.0.0.1", "192.168.0.1", "224.0.0.1"):
            self.assertEqual(streams.command(b"A", 0, address(ip), b"")[0], -13)
        with patch.object(transport.socket, "socket") as create, patch("builtins.print"):
            sock = create.return_value
            sock.sendto.return_value = len(request)
            fd, _ = streams.command(b"O", 0, 2, b"")
            def send(ip, port, packet):
                body = endpoint(ip, port) + packet
                return streams.command(b"U", fd, len(body), body)[0]
            def receive(ip, packet):
                sock.recvfrom.return_value = (packet, (ip, 3478))
                return streams.command(b"V", fd, 128, b"")
            self.assertEqual(send(host, 3478, request), -13)
            for ip in ("8.8.8.8", host):
                self.assertEqual(streams.command(b"A", 0, address(ip), b""), (0, b""))
            self.assertEqual(send("8.8.8.8", 3478, request), len(request))
            sock.sendto.assert_called_with(request, ("8.8.8.8", 3478))
            self.assertEqual(send("0.0.0.0", 3478, request), len(request))
            sock.sendto.assert_called_with(request, (host, 3478))
            self.assertEqual(send("0.0.0.0", 33334, request), -13)
            self.assertEqual(send("1.1.1.1", 3478, request), -13)
            self.assertEqual(send(host, 3478, request[:-1]), -13)
            self.assertEqual(receive("1.1.1.1", reply)[0], -11)
            self.assertEqual(receive(host, reply[:-1] + b"2")[0], -11)
            self.assertEqual(receive(host, reply)[1], endpoint(host, 3478) + reply)
            self.assertEqual(receive(host, reply)[0], -11)
            streams.command(b"X", fd, 0, b"")
            self.assertFalse(streams.stun_requests)

    def test_windows_udp_bind_and_broadcast_option(self):
        streams = transport.LobbyStreams(bytes([192, 0, 2, 1]))
        self.addCleanup(streams.close)
        fd, _ = streams.command(b"O", 0, 2, b"")
        for enabled in (1, 0):
            self.assertEqual(streams.command(b"T", fd, 6 | enabled, b""), (0, b""))
            self.assertEqual(streams.command(b"G", fd, 6, b""), (enabled, b""))
            broadcast = struct.pack("!H4B", 10025, 255, 255, 255, 255)
            self.assertEqual(streams.command(b"U", fd, 6, broadcast)[0], -13)
        self.assertEqual(streams.command(b"B", fd, 0, b""), (0, b""))
        _, endpoint = streams.command(b"L", fd, 0, b"")
        port = struct.unpack_from("!H", endpoint)[0]
        self.assertGreater(port, 0)
        self.assertEqual(streams.command(b"B", fd, port, b"")[0], -22)
        other, _ = streams.command(b"O", 0, 2, b"")
        self.assertEqual(streams.command(b"B", other, port, b"")[0], -98)

    def test_stream_transfers_short_reads_and_writes(self):
        req = io.BytesIO()
        fd = 1 << 28
        for op, arg, body in ((b"O", 0, b""), (b"W", 3, b"abc"), (b"R", 12, b""), (b"X", 0, b"")):
            req.write(op + struct.pack("<II", 0 if op == b"O" else fd, arg) + body)
        req.seek(0)
        replies = io.BytesIO()
        with patch.object(transport.socket, "socket") as create, patch("builtins.print"):
            create.return_value.send.return_value = 2
            create.return_value.recv.return_value = b"ok"
            transport.serve(req, replies, None, bytes([192, 0, 2, 1]))
            create.return_value.send.assert_called_once_with(b"abc")
        self.assertEqual(replies.getvalue(), struct.pack("<iii", fd, 2, 2) + b"ok" + bytes(4))

    def test_clock_handoff_keeps_only_a_recent_sample(self):
        for sampled_at, accepted in ((98, True), (12, False), (101, False)):
            with self.subTest(sampled_at=sampled_at), patch.object(transport, "tenant_channel"), \
                 patch.object(transport.time, "monotonic", return_value=100):
                with transport.start_game_process([sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
                                                  b"KNA1fixture", {}, clock_sample=(1700000000, sampled_at)) as (p, data):
                    self.assertEqual(data[:4], b"KNA3" if accepted else b"KNA2")
                    if accepted:
                        self.assertEqual(struct.unpack("<Q", data[-8:])[0], 1700000002)
                    p.communicate(data, timeout=5)
                    self.assertEqual(p.returncode, 0)

    def test_friends_handoff_preserves_older_launch_format_when_unavailable(self):
        for friends, version in ((None, b"KNA5"), (bytes(2), b"KNA6")):
            with self.subTest(version=version), patch.object(transport, "tenant_channel"):
                with transport.start_game_process([sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
                                                  b"KNA1fixture", {}, route=(bytes(4), b"root"),
                                                  bcat=b"bcat", friends=friends) as (process, data):
                    self.assertEqual(data[:4], version)
                    self.assertTrue(data.endswith(b"bcat" + (friends or b"")))
                    process.communicate(data, timeout=5)
                    self.assertEqual(process.returncode, 0)

    def test_readiness_failure_and_retry(self):
        ready = MagicMock()
        ready.result.side_effect = [transport.grpc.FutureTimeoutError(), None]
        replies = io.BytesIO()
        with patch.object(transport.grpc, "channel_ready_future", return_value=ready):
            transport.serve(io.BytesIO(b"NN"), replies, object())
        self.assertEqual(replies.getvalue(), b"NY")
        self.assertEqual(ready.cancel.call_count, 2)

    def test_unknown_request_does_not_connect(self):
        replies = io.BytesIO()
        with patch.object(transport.grpc, "channel_ready_future") as connect:
            transport.serve(io.BytesIO(b"?N"), replies, object())
        connect.assert_not_called()
        self.assertEqual(replies.getvalue(), b"")

    def test_child_receives_working_pipe_handles(self):
        child = """
import msvcrt, os, struct, sys
frame = sys.stdin.buffer.read()
assert frame[:-16] == b'KNA2fixture'
tx, rx = struct.unpack('<QQ', frame[-16:])
os.write(msvcrt.open_osfhandle(tx, os.O_WRONLY | os.O_BINARY), b'N')
assert os.read(msvcrt.open_osfhandle(rx, os.O_RDONLY | os.O_BINARY), 1) == b'Y'
"""
        with patch.object(transport, "tenant_channel"), patch.object(transport.grpc, "channel_ready_future"):
            with transport.start_game_process([sys.executable, "-c", child], b"KNA1fixture", {},
                                              stderr=subprocess.PIPE) as (process, data):
                _, errors = process.communicate(data, timeout=15)
            self.assertEqual(process.returncode, 0, errors)
