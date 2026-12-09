"""Private Windows pipes connecting guest network requests to the pinned Nextendo tenant."""
from contextlib import ExitStack, contextmanager
import msvcrt
import ipaddress
import os
import socket
import select
import struct
import subprocess
import threading
import time

from login import LoginError, SPLATOON3_NPLN_HOST
from npln_session import grpc, tenant_channel, tenant_endpoint


# Nextendo's NNCS responder also listens on the two PIA reachability ports.
NAT_PORTS = (10025, 10125, 33334, 33335, 3478)


def stun_message_type(packet):
    """Return the STUN message type only for a complete RFC 8489 datagram."""
    if len(packet) < 20:
        return None
    kind, size, cookie = struct.unpack_from("!HHI", packet)
    if size != len(packet) - 20 or size % 4 or cookie != 0x2112A442:
        return None
    return kind


def lobby_route(config):
    host, trust = tenant_endpoint(config)
    roots = trust.get_ca_certs(binary_form=True)
    if len(roots) != 1 or not 0 < len(roots[0]) <= 16384:
        raise LoginError("O motor experimental precisa de uma autoridade certificadora do lobby em ca_pem.")
    for *_, sockaddr in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP):
        address = ipaddress.IPv4Address(sockaddr[0])
        if address.is_global and not address.is_multicast:
            return address.packed, roots[0]
    raise LoginError("A configuração do lobby não levou a um endereço IPv4 público.")


def read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        part = stream.read(size - len(data))
        if not part:
            raise EOFError
        data.extend(part)
    return bytes(data)


def socket_error(code):
    return {10013: 13, 10014: 14, 10022: 22, 10024: 24, 10035: 11, 10036: 115,
            10037: 114, 10040: 90, 10042: 92, 10045: 95, 10047: 97, 10048: 98,
            10049: 99, 10050: 100, 10051: 101, 10053: 104, 10054: 104, 10055: 105,
            10056: 106, 10057: 107, 10058: 108, 10060: 110, 10061: 111, 10065: 113}.get(code, 5)


class LobbyStreams:
    def __init__(self, address, diagnostic=None, *, online_play=False):
        self.destination = (socket.inet_ntoa(address), 443)
        self.diagnostic = diagnostic
        self.sockets = {}
        self.gamesync = set()
        self.online_play = online_play
        self.active_gamesync = set()
        self.peer_routes = {}
        self.gamesync_hosts = {}
        self.local_stream_hosts = {}
        self.gamesync_io = set()
        self.udp = set()
        self.nat_primary = None
        self.nat_secondary = None
        self.nat_lookups = {}
        self.nat_retry_after = {}
        self.stun_host = None
        self.stun_hosts = {}
        self.stun_requests = {}
        self.datagram_events = set()
        self.udp_denials = {}
        self.lobby_replied = False
        self.next_fd = 1 << 28
        self.sent = self.received = 0

    def close(self):
        for stream in self.sockets.values():
            stream.close()
        if self.sent or self.received:
            print(f"Conexão do jogo com o lobby: {self.sent} bytes enviados e {self.received} recebidos.")

    def record_udp_denial(self, fd, direction, host, port):
        address = ipaddress.IPv4Address(host)
        if host == self.nat_primary:
            role = "NAT primário"
        elif host == self.nat_secondary:
            role = "NAT secundário"
        elif host == self.destination[0]:
            role = "servidor do lobby"
        elif host in self.gamesync_hosts.values():
            role = "endereço usado para Gamesync"
        elif host in self.stun_hosts:
            role = "endereço registrado para STUN"
        elif address.is_unspecified:
            role = "sem IPv4 de destino"
        elif host == "255.255.255.255":
            role = "broadcast limitado"
        elif address.is_multicast:
            role = "multicast"
        elif address.is_loopback:
            role = "loopback"
        elif host in self.local_stream_hosts.values():
            role = "interface usada pelo próprio jogo"
        elif address.is_link_local:
            role = "link local"
        elif address.is_private and not address.is_reserved:
            role = "IPv4 não global em interface não confirmada"
        elif address.is_global and not address.is_multicast and not address.is_reserved:
            role = "IPv4 público diferente dos serviços conhecidos"
        else:
            role = "IPv4 local ou especial"
        denied = self.udp_denials.setdefault(fd, set())
        key = direction, role, port
        if key in denied or len(denied) >= 16:
            return
        denied.add(key)
        line = f"{time.strftime('%H:%M:%S')} UDP {fd}: {direction} bloqueado ({role}), porta {port}."
        self.log_datagram(line)

    def log_datagram(self, line):
        print(line, flush=True)
        if self.diagnostic is not None:
            try:
                print(line, file=self.diagnostic, flush=True)
            except (OSError, ValueError):
                self.diagnostic = None

    def is_own_udp_endpoint(self, stream, host, port):
        if not self.lobby_replied or not port or host == "0.0.0.0":
            return False
        if host != "127.0.0.1" and host not in self.local_stream_hosts.values():
            return False
        return stream.getsockname()[1] == port

    def room_peers(self, fd):
        if self.lobby_replied and self.active_gamesync:
            return self.peer_routes.get(fd)
        return None

    def end_gamesync(self, fd):
        if fd in self.active_gamesync:
            self.active_gamesync.remove(fd)
            if not self.active_gamesync:
                for routes in self.peer_routes.values():
                    routes.clear()

    def send_room_datagram(self, stream, fd, host, port, payload):
        routes = self.room_peers(fd)
        if (routes is None or port < 1024 or port == 3478 or host in self.local_stream_hosts.values()
                or host in (self.nat_primary, self.nat_secondary) and port in NAT_PORTS):
            return None
        address = ipaddress.IPv4Address(host)
        if not address.is_global or address.is_multicast or address.is_reserved:
            return None
        endpoint = (host, port)
        now = time.monotonic()
        # Keep several candidates per station, including replacement NAT mappings.
        if endpoint not in routes and len(routes) >= 64:
            for remote, last_used in list(routes.items()):
                if now - last_used >= 120:
                    del routes[remote]
            if len(routes) >= 64:
                return None
        sent = stream.sendto(payload, endpoint)
        if endpoint not in routes:
            self.log_datagram(f"{time.strftime('%H:%M:%S')} UDP {fd}: envio ao destino público escolhido pelo jogo, porta {port}.")
        routes[endpoint] = now
        return sent

    def trace_self_datagram(self, fd, op, port):
        if (op, "self") not in self.datagram_events:
            self.datagram_events.add((op, "self"))
            direction = "enviado" if op == b"U" else "recebido"
            self.log_datagram(f"{time.strftime('%H:%M:%S')} UDP {fd}: pacote local {direction} pelo próprio socket, porta {port}.")

    def nat_host(self, primary, *, wait=0):
        cached = self.nat_primary if primary else self.nat_secondary
        if cached is not None:
            return cached
        # Only the pipe worker schedules lookups. Windows DNS can outlast
        # the game's pipe deadline, so give pipe commands a bounded wait.
        lookup = self.nat_lookups.get(primary)
        if lookup is None or (not lookup.is_alive() and time.monotonic() >= self.nat_retry_after[primary]):
            lookup = threading.Thread(target=self.resolve_nat_host, args=(primary,), daemon=True)
            self.nat_lookups[primary] = lookup
            lookup.start()
        if wait:
            lookup.join(wait)
        return self.nat_primary if primary else self.nat_secondary

    def resolve_nat_host(self, primary):
        name = "nex.nextendo.network" if primary else "nat.nextendo.network"
        try:
            for *_, sa in socket.getaddrinfo(name, None, socket.AF_INET, socket.SOCK_DGRAM):
                ip = ipaddress.IPv4Address(sa[0])
                if ip.is_global and not ip.is_reserved and not ip.is_multicast:
                    if primary:
                        self.nat_primary = str(ip)
                    else:
                        self.nat_secondary = str(ip)
                    return
        except socket.gaierror:
            pass
        finally:
            self.nat_retry_after[primary] = time.monotonic() + 5

    def command(self, op, fd, arg, data):
        if op == b"A":
            ip = ipaddress.IPv4Address(struct.pack("<I", arg))
            if not self.lobby_replied or not ip.is_global or ip.is_reserved or ip.is_multicast:
                self.stun_host = None
                return -13, b""
            self.stun_host = str(ip)
            self.stun_hosts.pop(self.stun_host, None)
            if len(self.stun_hosts) >= 8:
                del self.stun_hosts[next(iter(self.stun_hosts))]
            self.stun_hosts[self.stun_host] = True
            return 0, b""
        if op == b"D":
            if fd not in (0, 1) or arg != 4:
                return -22, b""
            host = self.nat_host(primary=fd == 1, wait=0.25)
            return (4, socket.inet_aton(host)) if host else (-11, b"")
        if op == b"O":
            if arg not in (0, 2):
                return -22, b""
            if len(self.sockets) >= 16 or self.next_fd >= 1 << 30:
                return -24, b""
            fd = self.next_fd
            self.next_fd += 1
            stream = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if arg == 2 else socket.SOCK_STREAM)
            if arg == 2:
                self.udp.add(fd)
            self.sockets[fd] = stream
            stream.setblocking(False)
            return fd, b""
        stream = self.sockets.get(fd)
        if stream is None:
            return -9, b""
        if op in (b"B", b"U", b"V", b"L"):
            if fd not in self.udp:
                return -91, b""
            if op == b"B":
                if arg > 65535:
                    return -22, b""
                try:
                    stream.bind(("0.0.0.0", arg))
                except OSError as exc:
                    code = getattr(exc, "winerror", None) or exc.errno
                    print(f"UDP {fd}: porta local solicitada {arg}, erro Windows {code}.", flush=True)
                    return -socket_error(code), b""
                print(f"UDP {fd}: porta local solicitada {arg}, atribuída {stream.getsockname()[1]}.", flush=True)
                if self.online_play:
                    self.peer_routes[fd] = {}
                return 0, b""
            if op == b"L":
                host, port = stream.getsockname()
                return 6, struct.pack("!H", port) + socket.inet_aton(host)
            hosts = (self.nat_primary, self.nat_secondary)
            if op == b"U":
                if len(data) < 6:
                    return -22, b""
                port = struct.unpack_from("!H", data)[0]
                host = socket.inet_ntoa(data[2:6])
                if port == 3478 and host == "0.0.0.0" and self.stun_host:
                    host = self.stun_host
                if port == 3478 and host in self.stun_hosts and stun_message_type(data[6:]) == 0x0001:
                    sent = stream.sendto(data[6:], (host, port))
                    now = time.monotonic()
                    pending = self.stun_requests.setdefault(fd, {})
                    for key, deadline in list(pending.items()):
                        if deadline <= now:
                            del pending[key]
                    key = (host, data[14:26])
                    if key not in pending and len(pending) >= 32:
                        del pending[next(iter(pending))]
                    pending[key] = now + 40
                    if (op, "stun") not in self.datagram_events:
                        self.datagram_events.add((op, "stun"))
                        print(f"O jogo enviou STUN Binding ao endereço resolvido para 3478 ({sent} bytes).", flush=True)
                    return sent, b""
                # The title can ask for STUN before it looks up the secondary NNCS name.
                if port == 3478 and host != self.nat_primary and self.nat_secondary is None:
                    hosts = (self.nat_primary, self.nat_host(primary=False))
                # Ryujinx sends the PIA monitoring report to the primary provider only.
                pia_report = self.lobby_replied and host == self.nat_primary and port == 34343
                if not pia_report and (host not in hosts or port not in NAT_PORTS):
                    if self.is_own_udp_endpoint(stream, host, port):
                        sent = stream.sendto(data[6:], (host, port))
                        self.trace_self_datagram(fd, op, port)
                        return sent, b""
                    sent = self.send_room_datagram(stream, fd, host, port, data[6:])
                    if sent is not None:
                        return sent, b""
                    self.record_udp_denial(fd, "envio", host, port)
                    return -13, b""
                sent = stream.sendto(data[6:], (host, port))
                if (op, port) not in self.datagram_events:
                    self.datagram_events.add((op, port))
                    print(f"O jogo enviou um datagrama UDP na porta {port}.", flush=True)
                return sent, b""
            if arg < 6:
                return -22, b""
            routes = self.room_peers(fd)
            try:
                data, (host, port) = stream.recvfrom(65535)
            except OSError as exc:
                # Winsock may surface a previous UDP send's ICMP on an unrelated read.
                if routes is not None and getattr(exc, "winerror", None) in (10052, 10054):
                    return -11, b""
                raise
            pending = self.stun_requests.get(fd, {})
            key = (host, data[8:20])
            kind = stun_message_type(data) if port == 3478 else None
            peer_reply = routes is not None and (host, port) in routes and time.monotonic() - routes[host, port] < 120
            if kind in (0x0101, 0x0111) and pending.pop(key, 0) > time.monotonic():
                if (op, kind) not in self.datagram_events:
                    self.datagram_events.add((op, kind))
                    status = "sucesso" if kind == 0x0101 else "erro"
                    print(f"O jogo recebeu a resposta STUN de {status} ({len(data)} bytes).", flush=True)
            elif peer_reply:
                routes[host, port] = time.monotonic()
                if (fd, "peer-reply") not in self.datagram_events:
                    self.datagram_events.add((fd, "peer-reply"))
                    self.log_datagram(f"{time.strftime('%H:%M:%S')} UDP {fd}: resposta do destino do jogo, porta {port}.")
            elif host not in hosts or port not in NAT_PORTS:
                if not self.is_own_udp_endpoint(stream, host, port):
                    self.record_udp_denial(fd, "recebimento", host, port)
                    return -11, b""
                self.trace_self_datagram(fd, op, port)
            if not peer_reply and (op, port) not in self.datagram_events:
                self.datagram_events.add((op, port))
                print(f"O jogo recebeu um datagrama UDP da porta {port}.", flush=True)
            reply = struct.pack("!H", port) + socket.inet_aton(host) + data[:arg-6]
            return len(reply), reply
        if fd in self.udp and op in (b"C", b"S", b"R", b"W"):
            if (op, "udp") not in self.datagram_events:
                self.datagram_events.add((op, "udp"))
                print(f"UDP {fd}: operação de socket sem suporte ({op.decode('ascii')}).", flush=True)
            return -95, b""
        if op in (b"C", b"S"):
            destination = self.destination
            gamesync = op == b"S" or arg == 7575
            if op == b"S":
                address = ipaddress.IPv4Address(struct.pack("<I", arg))
                if not self.lobby_replied or not address.is_global or address.is_multicast or address.is_reserved:
                    if not self.lobby_replied:
                        reason = "o lobby ainda não respondeu"
                    elif address.is_unspecified:
                        reason = "a sessão informou 0.0.0.0"
                    elif address.is_loopback:
                        reason = "a sessão informou loopback"
                    else:
                        reason = "a sessão informou um endereço não público"
                    print(f"Gamesync indisponível: {reason}.", flush=True)
                    return -13, b""
                destination = (str(address), 7575)
            # Older clients send zero for 443 and use C for the pinned IP.
            elif arg not in (0, 443, 7575):
                return -13, b""
            elif arg:
                destination = (self.destination[0], arg)
            code = stream.connect_ex(destination)
            if gamesync and code in (0, 10035, 10036, 10037, 10056):
                self.gamesync.add(fd)
                self.gamesync_hosts[fd] = destination[0]
            return (0 if code == 0 else -115 if code == 10035 else -socket_error(code)), b""
        if op == b"X":
            self.end_gamesync(fd)
            self.peer_routes.pop(fd, None)
            self.datagram_events.discard((fd, "peer-reply"))
            self.stun_requests.pop(fd, None)
            self.udp.discard(fd)
            self.udp_denials.pop(fd, None)
            self.gamesync.discard(fd)
            self.gamesync_hosts.pop(fd, None)
            self.local_stream_hosts.pop(fd, None)
            self.sockets.pop(fd).close()
        elif op == b"P":
            rd, wr, err = select.select([stream] if arg & 0x41 else [], [stream] if arg & 4 else [], [stream], 0)
            return ((arg & 0x41 if rd else 0) | (4 if wr else 0) | (8 if err else 0)), b""
        elif op == b"E":
            code = stream.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            return socket_error(code) if code else 0, b""
        elif op == b"I":
            if not 1 <= arg <= 255:
                return -22, b""
            stream.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, arg)
        elif op == b"G" and arg == 8:
            return stream.getsockopt(socket.IPPROTO_IP, socket.IP_TTL), b""
        elif op in (b"T", b"G"):
            options = [(socket.IPPROTO_TCP, socket.TCP_NODELAY), (socket.SOL_SOCKET, socket.SO_REUSEADDR),
                       (socket.SOL_SOCKET, socket.SO_KEEPALIVE), (socket.SOL_SOCKET, socket.SO_BROADCAST)]
            index = arg >> 1
            if index >= len(options):
                return -92, b""
            if op == b"G":
                return int(bool(stream.getsockopt(*options[index]))), b""
            stream.setsockopt(*options[index], arg & 1)
        elif op == b"W":
            count = stream.send(data)
            self.sent += count
            if fd in self.gamesync and count and op not in self.gamesync_io:
                self.gamesync_io.add(op)
                print("O jogo enviou os primeiros dados pela conexão Gamesync.", flush=True)
            return count, b""
        elif op == b"R":
            body = stream.recv(arg)
            self.received += len(body)
            if body and fd not in self.local_stream_hosts:
                self.local_stream_hosts[fd] = stream.getsockname()[0]
            if fd in self.gamesync and arg and not body and b"EOF" not in self.gamesync_io:
                self.gamesync_io.add(b"EOF")
                print("O servidor Gamesync encerrou o envio de dados nesta conexão.", flush=True)
            if fd not in self.gamesync and body:
                self.lobby_replied = True
            if fd in self.gamesync and arg:
                if body:
                    self.active_gamesync.add(fd)
                else:
                    self.end_gamesync(fd)
            if fd in self.gamesync and body and op not in self.gamesync_io:
                self.gamesync_io.add(op)
                print("O jogo recebeu dados da conexão Gamesync.", flush=True)
            return len(body), body
        elif op == b"H":
            stream.shutdown(arg)
            if arg == socket.SHUT_RDWR:
                self.end_gamesync(fd)
        else:
            return -22, b""
        return 0, b""


def serve(requests, replies, channel, address=None, diagnostic=None, online_play=False):
    streams = LobbyStreams(address, diagnostic, online_play=online_play) if address is not None else None
    try:
        if streams is not None and online_play:
            streams.nat_host(primary=True)
            streams.nat_host(primary=False)
        serve_commands(requests, replies, channel, streams)
    except (EOFError, BrokenPipeError, ConnectionResetError):
        pass
    finally:
        if streams is not None:
            streams.close()


def serve_commands(requests, replies, channel, streams):
    while command := requests.read(1):
        if command != b"N":
            if streams is None or command not in (b"O", b"C", b"S", b"X", b"P", b"E", b"T", b"G", b"W", b"R", b"H",
                                                   b"D", b"A", b"B", b"U", b"V", b"L", b"I"):
                return
            fd, arg = struct.unpack("<II", read_exact(requests, 8))
            if command in (b"R", b"W", b"U", b"V") and arg > 16384:
                return
            body = read_exact(requests, arg) if command in (b"W", b"U") else b""
            try:
                result, body = streams.command(command, fd, arg, body)
            except OSError as exc:
                result, body = -socket_error(getattr(exc, "winerror", None) or exc.errno), b""
            replies.write(struct.pack("<i", result) + body)
            continue
        # A fresh readiness subscription checks the state of the live HTTP/2 channel.
        ready = grpc.channel_ready_future(channel)
        try:
            ready.result(timeout=8)
            answer = b"Y"
        except (grpc.FutureTimeoutError, grpc.FutureCancelledError):
            answer = b"N"
        finally:
            ready.cancel()
        try:
            replies.write(answer)
        except BrokenPipeError:
            return


@contextmanager
def start_game_process(command, frame, config, *, clock_sample=None, route=None, bcat=None, friends=None, diagnostic=None, online_play=False, **options):
    with ExitStack() as stack, ExitStack() as child_ends:
        def pipe_end(owner, fd, mode):
            return owner.enter_context(os.fdopen(fd, mode, buffering=0))
        req_r, req_w = os.pipe()
        requests = pipe_end(stack, req_r, "rb")
        send = pipe_end(child_ends, req_w, "wb")
        resp_r, resp_w = os.pipe()
        receive = pipe_end(child_ends, resp_r, "rb")
        replies = pipe_end(stack, resp_w, "wb")
        handles = [msvcrt.get_osfhandle(f.fileno()) for f in (send, receive)]
        info = subprocess.STARTUPINFO(lpAttributeList={"handle_list": handles})
        channel = stack.enter_context(tenant_channel(config))
        for h in handles:
            os.set_handle_inheritable(h, True)
        process = subprocess.Popen(command, stdin=subprocess.PIPE, startupinfo=info, close_fds=True, **options)
        child_ends.close()
        thread = threading.Thread(target=serve, args=(requests, replies, channel, route[0] if route else None, diagnostic, online_play), daemon=True)
        try:
            thread.start()
            version = b"KNA2"
            payload = frame[4:] + struct.pack("<QQ", *handles)
            utc = 0
            if clock_sample is not None:
                seconds, sampled_at = clock_sample
                age = time.monotonic() - sampled_at
                if 0 <= age <= 60:
                    version = b"KNA3"
                    utc = seconds + int(age)
            if route is not None:
                version = b"KNA4"
            if version != b"KNA2":
                payload += struct.pack("<Q", utc)
            if route is not None:
                name = SPLATOON3_NPLN_HOST.encode("ascii")
                ip, root = route
                payload += struct.pack("B", len(name)) + name + ip + struct.pack("<H", len(root)) + root
                if bcat is not None:
                    version = b"KNA5"
                    payload += bcat
                    if friends is not None:
                        version = b"KNA6"
                        payload += friends
            yield process, version + payload
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            if process.stdin:
                process.stdin.close()
            if thread.is_alive():
                thread.join(10)
