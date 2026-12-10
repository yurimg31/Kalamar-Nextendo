// The console offline: the network APIs a game imports answer as a Switch with no network connection, local wireless
// off and no linked Nintendo Account would, so the game takes its offline paths. Splatoon 3 11.2.0's main imports
// every name here (nn::nifm, nn::socket and its C shims, nn::ssl and nnssl*, nn::ldn, nn::friends, nn::bcat, nn::nsd,
// nn::ngc, nn::ec, nn::pctl, nn::account's network service account, nn::web, nn::album, nn::crypto's random source);
// The publisher's online libraries, gRPC, libcurl and the session library are linked into main and reach the network only through these.
//
// The explicit Nextendo development launch supplies a player's account and a broker for a tenant connectivity check.
// The guest's normal offline defaults follow. Local/relay overrides live in ov_lan.c.
//   nifm      no network: IsNetworkAvailable false, requests end unavailable, no IP configuration
//   socket    Initialize and Finalize succeed (they do offline too); creating a socket or an eventfd fails with
//             ENETDOWN, every call on a descriptor with EBADF, every name lookup with EAI_AGAIN; byte-order and
//             address-text helpers compute their result
//   ssl       initialisation and contexts succeed with local ids; built-in certificates and every connection fail
//   ldn       local wireless unavailable (Initialize fails, state None)
//   friends, bcat, ec, web, album, account's network service account, time's network clock: unavailable
//   nsd       the production environment ("lp1"); ResolveEx copies the name (no lookup happens)
//   ngc       the profanity filter masks nothing (its word list is system data this host does not have)
//   pctl      no parental controls: free communication available
// Play reports (nn::prepo) are dropped in ov_system.c. Each kind of call logs its first use ("net: ...").
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#include <windows.h>
#else
#include <sys/stat.h>
#include <unistd.h>
#endif

#include "host.h"
#include "cfg.h"
#include "nextendo_account.h"
#include "nextendo_resolver.h"
#include "lan.h"
#include "platform/platform.h"

// Failure results in the module concerned (module | description << 9). The descriptions are this port's choice, not
// read from the SDK: what matters is that the game sees a failure of that module.
#define R_NIFM_UNAVAILABLE RT_RESULT(110, 300)      // nifm: the request found no network
#define R_SSL_UNAVAILABLE RT_RESULT(123, 300)       // ssl: no connection can be made
#define R_LDN_UNAVAILABLE RT_RESULT(203, 32)        // ldn: local wireless is off
#define R_FRIENDS_UNAVAILABLE RT_RESULT(121, 300)   // friends: no network service account
#define R_BCAT_UNAVAILABLE RT_RESULT(122, 1)        // bcat: no delivery cache
#define R_ACCOUNT_NSA_UNAVAILABLE RT_RESULT(124, 300)   // account: no network service account
#define R_WEB_UNAVAILABLE RT_RESULT(166, 1)         // web applet: unavailable
#define R_ALBUM_UNAVAILABLE RT_RESULT(206, 1)       // capsrv: no album on this host

// nn::socket's errno numbers, Linux's (runtime/lan.h, the LE_* values)
enum { E_BADF = 9, E_INVAL = 22, E_AFNOSUPPORT = 97, E_NETDOWN = 100 };
enum { EAI_AGAIN_ = 2 };
enum { AF_INET_ = 2 };

static void note(volatile int32_t *seen, const char *what, Cpu *c) {
    if (plat_xchg32(seen, 1)) return;
    char lr[96];
    rt_log("net: %s (offline) from %s", what, ldr_describe(c->x[30] - 4, lr, sizeof lr));
}
#define NOTE(c, what) do { static volatile int32_t seen_; note(&seen_, what, c); } while (0)

// ==== nn::nifm
static uint64_t nx_expiry;
static char nx_lobby_name[256];
static uint8_t nx_lobby_ip[4];
static uint8_t nx_root[16384];
static uint16_t nx_root_size;
// KNA3 supplies the UTC Date of a recent HTTPS response. Advance it independently
// of Windows wall-clock adjustments and discard it when the launch grant expires.
static uint64_t nx_clock_utc, nx_clock_tick, nx_clock_lifetime;
static volatile int32_t nx_clock_synced;
#ifdef _WIN32
static HANDLE nx_request, nx_reply;
static PlatMutex nx_network_lock = PLAT_MUTEX_INIT;
static int nx_network_ready, nx_local_mode;

// One outstanding request at a time. A lost reply closes the pair so a late byte cannot
// be consumed by a later request. The parent owns TLS and confines the channel to the tenant.
static int nx_query_transport(void) {
    char op = 'N', reply = 0;
    DWORD count = 0, available = 0;
    if (!nx_request || !WriteFile(nx_request, &op, 1, &count, NULL) || count != 1) goto lost;
    ULONGLONG deadline = GetTickCount64() + 10000;
    while (GetTickCount64() < deadline) {
        if (!PeekNamedPipe(nx_reply, NULL, 0, NULL, &available, NULL)) break;
        if (available) {
            if (ReadFile(nx_reply, &reply, 1, &count, NULL) && count == 1 && (reply == 'Y' || reply == 'N'))
                return reply == 'Y';
            break;
        }
        Sleep(5);
    }
lost:
    if (nx_request) CloseHandle(nx_request);
    if (nx_reply) CloseHandle(nx_reply);
    nx_request = nx_reply = NULL;
    return 0;
}
#endif
static int nx_ready(void) {
#ifdef _WIN32
    plat_mutex_lock(&nx_network_lock);
    int ready = nx_network_ready && (uint64_t)time(NULL) < nx_expiry;
    plat_mutex_unlock(&nx_network_lock);
    return ready;
#else
    return 0;
#endif
}
static void ov_nifm_initialize(Cpu *c) { NOTE(c, "nifm::Initialize"); ret_x(c, 0); }
static void ov_nifm_available(Cpu *c) {
    int ready = nx_ready();
    if (!ready) { NOTE(c, "nifm::IsNetworkAvailable -> false"); }
    ret_x(c, ready);
}
static void ov_nifm_on_hold(Cpu *c) { ret_x(c, 0); }
static void ov_nifm_void(Cpu *c) { NOTE(c, "nifm request (submit, cancel or local mode): no network"); }
static void ov_nifm_submit(Cpu *c) {
#ifdef _WIN32
    int away = kern_core_away();
    plat_mutex_lock(&nx_network_lock);
    int configured = nx_request != NULL;
    nx_network_ready = configured && !nx_local_mode && (uint64_t)time(NULL) < nx_expiry && nx_query_transport();
    if (configured) rt_log(nx_network_ready ? "nextendo: guest network request reached the tenant" :
                                             "nextendo: guest network request unavailable");
    plat_mutex_unlock(&nx_network_lock);
    kern_core_back(&away);
    if (configured) return;
#endif
    ov_nifm_void(c);
}
static void ov_nifm_cancel(Cpu *c) {
#ifdef _WIN32
    plat_mutex_lock(&nx_network_lock);
    nx_network_ready = 0;
    plat_mutex_unlock(&nx_network_lock);
#endif
    (void)c;
}
static void ov_nifm_local(Cpu *c) {
#ifdef _WIN32
    plat_mutex_lock(&nx_network_lock);
    nx_local_mode = arg_x(c, 0) != 0;
    if (nx_local_mode) nx_network_ready = 0;
    plat_mutex_unlock(&nx_network_lock);
#else
    (void)c;
#endif
}
// Result GetCurrentIpConfigInfo(in_addr *ip, *mask, *gateway, *dns1, *dns2), GetCurrentProxySetting(ProxySetting *)
static void ov_nifm_unavailable(Cpu *c) { NOTE(c, "nifm configuration query -> unavailable"); ret_x(c, R_NIFM_UNAVAILABLE); }
static void ov_nifm_route_config(Cpu *c) {
#ifdef _WIN32
    if (nx_lobby_name[0] && nx_ready()) {
        uint32_t values[5];
        plat_mutex_lock(&nx_network_lock);
        int ok = lan_host_route_config(nx_lobby_ip, values);
        plat_mutex_unlock(&nx_network_lock);
        if (ok) {
            for (int i = 0; i < 5; i++) {
                uint32_t *out = arg_p(c, i);
                if (out) *out = values[i];
            }
            rt_log("nextendo: GetCurrentIpConfigInfo returned local interface");
            return ret_x(c, 0);
        }
        rt_log("nextendo: GetCurrentIpConfigInfo could not find the lobby interface");
    }
#endif
    ov_nifm_unavailable(c);
}
// Result HandleNetworkRequestErrorResult(): the system's error dialog for the failed request; it stays failed
static void ov_nifm_handle_error(Cpu *c) {
    NOTE(c, "nifm::HandleNetworkRequestErrorResult -> unavailable");
    ret_x(c, R_NIFM_UNAVAILABLE);
}

// ==== nn::socket
static _Thread_local int32_t sock_errno;
static void sock_fail(Cpu *c, int32_t e) {
    sock_errno = e;
    // The linked gRPC library reads libc errno immediately after socket calls.
    if (nx_lobby_name[0]) {
        uint64_t fn = ldr_symbol("__errno_location");
        if (fn) {
            int32_t *guest_errno = (int32_t *)(uintptr_t)rt_call(c, fn, 0);
            if (guest_errno) *guest_errno = e;
        }
    }
    ret_x(c, (uint64_t)(int64_t)-1);
}
static void ov_sock_initialize(Cpu *c) { NOTE(c, "socket::Initialize"); ret_x(c, 0); }
static void ov_sock_finalize(Cpu *c) { ret_x(c, 0); }
static void ov_sock_create(Cpu *c) { NOTE(c, "socket creation -> ENETDOWN"); sock_fail(c, E_NETDOWN); }
static void ov_sock_bad_fd(Cpu *c) { NOTE(c, "socket call on a descriptor -> EBADF"); sock_fail(c, E_BADF); }

enum { STREAM_BASE = 1 << 28, STREAM_CHUNK = 16384 };
static int lobby_fd(int fd) { return fd >= STREAM_BASE && fd < (1 << 30); }
#ifdef _WIN32
static int pipe_read_bytes(void *buf, DWORD n, ULONGLONG deadline) {
    while (n && GetTickCount64() < deadline) {
        DWORD avail, got;
        if (!PeekNamedPipe(nx_reply, NULL, 0, NULL, &avail, NULL)) return 0;
        if (!avail) { Sleep(1); continue; }
        if (!ReadFile(nx_reply, buf, avail < n ? avail : n, &got, NULL) || !got) return 0;
        buf = (char *)buf + got;
        n -= got;
    }
    return n == 0;
}
#endif
static int stream_command(char op, int fd, uint32_t arg, void *data) {
#ifdef _WIN32
    if (!nx_lobby_name[0] || (op != 'O' && op != 'D' && op != 'A' && !lobby_fd(fd))) return -LE_BADF;
    int away = kern_core_away();
    plat_mutex_lock(&nx_network_lock);
    int32_t result = -LE_NETDOWN;
    if (nx_request && (op == 'X' || (nx_network_ready && (uint64_t)time(NULL) < nx_expiry))) {
        uint8_t header[9] = {(uint8_t)op};
        memcpy(header + 1, &fd, 4);
        memcpy(header + 5, &arg, 4);
        DWORD wrote;
        ULONGLONG start = GetTickCount64(), until = start + 10000;
        if (!WriteFile(nx_request, header, sizeof header, &wrote, NULL) || wrote != sizeof header ||
            ((op == 'W' || op == 'U') && arg && (!WriteFile(nx_request, data, arg, &wrote, NULL) || wrote != arg)) ||
            !pipe_read_bytes(&result, sizeof result, until) ||
            ((op == 'R' || op == 'V' || op == 'D' || op == 'L') && result > 0 &&
             ((uint32_t)result > arg || !pipe_read_bytes(data, result, until)))) {
            rt_log("nextendo: transport lost during %c after %llu ms", op,
                   (unsigned long long)(GetTickCount64() - start));
            CloseHandle(nx_request);
            CloseHandle(nx_reply);
            nx_request = nx_reply = NULL;
            nx_network_ready = 0;
            result = -LE_NETDOWN;
        }
    }
    plat_mutex_unlock(&nx_network_lock);
    kern_core_back(&away);
    if (result > 0 && (op == 'W' || op == 'R')) {
        static volatile int32_t sent, received;
        if (!plat_xchg32(op == 'W' ? &sent : &received, 1))
            rt_log(op == 'W' ? "nextendo: first guest TCP write" : "nextendo: first guest TCP read");
    }
    return result;
#else
    (void)op; (void)fd; (void)arg; (void)data;
    return -LE_NETDOWN;
#endif
}
static void stream_result(Cpu *c, int r) {
    if (r < 0) sock_fail(c, -r);
    else ret_x(c, r);
}
static void ov_stream_open(Cpu *c) {
    if (!nx_lobby_name[0] || !nx_ready()) return ov_sock_create(c);
    if (arg_x(c, 0) != AF_INET_) return sock_fail(c, LE_AFNOSUPPORT);
    if (arg_x(c, 1) == 2 && (!arg_x(c, 2) || arg_x(c, 2) == 17)) {
        stream_result(c, stream_command('O', 0, 2, NULL));
        return;
    }
    if (arg_x(c, 1) != 1 || (arg_x(c, 2) && arg_x(c, 2) != 6)) return sock_fail(c, LE_OPNOTSUPP);
    stream_result(c, stream_command('O', 0, 0, NULL));
}
static void ov_stream_connect(Cpu *c) {
    const uint8_t *sa = arg_p(c, 1);
    if (!lobby_fd((int)arg_x(c, 0))) return ov_sock_bad_fd(c);
    if (!sa || arg_x(c, 2) < 8 || arg_x(c, 2) > 128 || sa[1] != AF_INET_) return sock_fail(c, LE_ACCES);
    unsigned port = ((unsigned)sa[2] << 8) | sa[3];
    int result;
    if (port == 7575) {
        uint32_t address;
        memcpy(&address, sa + 4, sizeof address);
        result = stream_command('S', (int)arg_x(c, 0), address, NULL);
        if (result < 0 && result != -115) rt_log("nextendo: Gamesync connect errno %d", -result);
    } else if (port == 443 && !memcmp(sa + 4, nx_lobby_ip, 4)) {
        result = stream_command('C', (int)arg_x(c, 0), port, NULL);
    } else {
        rt_log("nextendo: connection outside configured routes, port=%u provider=%d",
               port, !memcmp(sa + 4, nx_lobby_ip, 4));
        return sock_fail(c, LE_ACCES);
    }
    if (result == 0 || result == -115)
        rt_log(port == 443 ? "nextendo: game requested lobby TCP connection" : "nextendo: game requested Gamesync TCP connection");
    stream_result(c, result);
}
static void ov_stream_fcntl(Cpu *c) {
    if (!lobby_fd((int)arg_x(c, 0))) return ov_sock_bad_fd(c);
    switch ((int)arg_x(c, 1)) {
    case 1: case 2: ret_x(c, 0); return;
    case 3: ret_x(c, 2 | 4); return;  // O_RDWR | O_NONBLOCK
    case 4: if (arg_x(c, 2) & 4) { ret_x(c, 0); return; }
    }
    sock_fail(c, LE_OPNOTSUPP);
}
static int stream_option(uint32_t level, uint32_t option) {
    if (level == 0 && option == 4) return 8;  // IP_TTL
    if (level == 6 && option == 1) return 0;
    if (level == 0xffff && option == 4) return 2;
    if (level == 0xffff && option == 8) return 4;
    if (level == 0xffff && option == 0x20) return 6;  // SO_BROADCAST
    return -1;
}
static void ov_stream_setopt(Cpu *c) {
    if (!lobby_fd((int)arg_x(c, 0))) return ov_sock_bad_fd(c);
    const int *value = arg_p(c, 3);
    int option = stream_option(arg_x(c, 1), arg_x(c, 2));
    if (option >= 0 && value && arg_x(c, 4) == 4) {
        if (option == 8) {
            int result = stream_command('I', (int)arg_x(c, 0), (uint32_t)*value, NULL);
            static volatile int32_t seen;
            if (!result && !plat_xchg32(&seen, 1)) rt_log("nextendo: game set IPv4 TTL");
            stream_result(c, result);
        } else {
            stream_result(c, stream_command('T', (int)arg_x(c, 0), option | !!*value, NULL));
        }
        return;
    }
    if (nx_lobby_name[0]) rt_log("nextendo: unsupported socket option level=%u option=%u size=%u",
                                   (unsigned)arg_x(c, 1), (unsigned)arg_x(c, 2), (unsigned)arg_x(c, 4));
    sock_fail(c, LE_NOPROTOOPT);
}
static void ov_stream_getopt(Cpu *c) {
    if (!lobby_fd((int)arg_x(c, 0))) return ov_sock_bad_fd(c);
    uint32_t *size = arg_p(c, 4);
    int *out = arg_p(c, 3);
    int option = stream_option(arg_x(c, 1), arg_x(c, 2));
    int get_error = arg_x(c, 1) == 0xffff && arg_x(c, 2) == 0x1007;
    if ((!get_error && option < 0) || !out || !size || *size < 4)
        return sock_fail(c, LE_NOPROTOOPT);
    int err = stream_command(get_error ? 'E' : 'G', (int)arg_x(c, 0), get_error ? 0 : option, NULL);
    if (err < 0) return sock_fail(c, -err);
    *out = err;
    *size = 4;
    ret_x(c, 0);
}
static void ov_stream_io(Cpu *c, char op) {
    int fd = (int)arg_x(c, 0);
    uint64_t len = arg_x(c, 2);
    if (!lobby_fd(fd)) return ov_sock_bad_fd(c);
    if (!arg_p(c, 1) && len) return sock_fail(c, LE_FAULT);
    stream_result(c, stream_command(op, fd, len < STREAM_CHUNK ? (uint32_t)len : STREAM_CHUNK, arg_p(c, 1)));
}
static void ov_stream_send(Cpu *c) { ov_stream_io(c, 'W'); }
static void ov_stream_msg(Cpu *c, char op) {
    GuestMsg *msg = arg_p(c, 1);
    int fd = (int)arg_x(c, 0);
    if (!lobby_fd(fd)) return ov_sock_bad_fd(c);
    if (!msg || msg->iovlen < 0 || msg->iovlen > 64 || (!msg->iov && msg->iovlen)) return sock_fail(c, LE_INVAL);
    if (op == 'W' && (msg->name || msg->controllen)) {
        NOTE(c, "sendmsg with destination or control data unsupported");
        return sock_fail(c, LE_OPNOTSUPP);
    }
    const GuestIov *iov = (const GuestIov *)(uintptr_t)msg->iov;
    int result = 0;
    for (int i = 0; i < msg->iovlen; i++) {
        if (!iov[i].len) continue;
        if (!iov[i].base) return sock_fail(c, LE_FAULT);
        uint32_t n = iov[i].len < STREAM_CHUNK ? (uint32_t)iov[i].len : STREAM_CHUNK;
        result = stream_command(op, fd, n, (void *)(uintptr_t)iov[i].base);
        break;  // a TCP stream permits a short read or write
    }
    if (result >= 0 && op == 'R') { msg->controllen = msg->namelen = 0; msg->flags = 0; }
    stream_result(c, result);
}
static void ov_stream_sendmsg(Cpu *c) { ov_stream_msg(c, 'W'); }
static void ov_stream_recvmsg(Cpu *c) { ov_stream_msg(c, 'R'); }
static void ov_stream_recv(Cpu *c) { ov_stream_io(c, 'R'); }
static void ov_nat_bind(Cpu *c) {
    if (!lobby_fd((int)arg_x(c, 0))) return ov_sock_bad_fd(c);
    const uint8_t *sa = arg_p(c, 1);
    if (!sa || arg_x(c, 2) < 8 || sa[1] != AF_INET_ || memcmp(sa+4, "\0\0\0\0", 4))
        return sock_fail(c, LE_INVAL);
    unsigned port = ((unsigned)sa[2] << 8) | sa[3];
    int fd = (int)arg_x(c, 0);
    int r = stream_command('B', fd, port, NULL);
    if (nx_lobby_name[0]) rt_log("nextendo: datagram bind fd=%d port=%u result=%d", fd, port, r);
    stream_result(c, r);
}
static void nat_sockaddr(void *out, uint32_t *len, const uint8_t endpoint[6]) {
    uint8_t sa[16] = {16, AF_INET_};
    memcpy(sa+2, endpoint, 6);
    memcpy(out, sa, *len < 16 ? *len : 16);
    *len = 16;
}
static void ov_nat_sockname(Cpu *c) {
    if (!lobby_fd((int)arg_x(c, 0))) return ov_sock_bad_fd(c);
    uint8_t endpoint[6];
    if (!arg_p(c, 1) || !arg_p(c, 2)) return sock_fail(c, LE_FAULT);
    int r = stream_command('L', (int)arg_x(c, 0), sizeof endpoint, endpoint);
    if (r == 6) nat_sockaddr(arg_p(c, 1), arg_p(c, 2), endpoint);
    stream_result(c, r == 6 ? 0 : r < 0 ? r : -LE_INVAL);
}
static void ov_nat_sendto(Cpu *c) {
    if (!lobby_fd((int)arg_x(c, 0))) return ov_sock_bad_fd(c);
    const uint8_t *sa = arg_p(c, 4);
    uint64_t n = arg_x(c, 2);
    uint8_t packet[STREAM_CHUNK];
    if (!sa || arg_x(c, 5) < 8 || sa[1] != AF_INET_) return sock_fail(c, LE_INVAL);
    if (n > sizeof packet-6) return sock_fail(c, LE_MSGSIZE);
    if (n && !arg_p(c, 1)) return sock_fail(c, LE_FAULT);
    memcpy(packet, sa+2, 6);
    if (n) memcpy(packet+6, arg_p(c, 1), (size_t)n);
    int r = stream_command('U', (int)arg_x(c, 0), (uint32_t)n+6, packet);
    if (r >= 0) {
        static volatile int32_t seen;
        if (!plat_xchg32(&seen, 1)) rt_log("nextendo: first NAT check datagram sent");
    } else if (r == -LE_ACCES) {
        static volatile int32_t seen;
        if (!plat_xchg32(&seen, 1)) rt_log("nextendo: UDP destination outside NAT check routes, port %u", sa[2]*256u+sa[3]);
    }
    stream_result(c, r);
}
static void ov_nat_recvfrom(Cpu *c) {
    if (!lobby_fd((int)arg_x(c, 0))) return ov_sock_bad_fd(c);
    uint64_t n = arg_x(c, 2);
    uint8_t packet[STREAM_CHUNK];
    if ((n && !arg_p(c, 1)) || (arg_p(c, 4) && !arg_p(c, 5))) return sock_fail(c, LE_FAULT);
    if (n > sizeof packet-6) n = sizeof packet-6;
    int r = stream_command('V', (int)arg_x(c, 0), (uint32_t)n+6, packet);
    if (r < 6) return stream_result(c, r < 0 ? r : -LE_INVAL);
    if (arg_p(c, 4)) nat_sockaddr(arg_p(c, 4), arg_p(c, 5), packet);
    if (r > 6) memcpy(arg_p(c, 1), packet+6, (size_t)r-6);
    static volatile int32_t seen;
    if (!plat_xchg32(&seen, 1)) rt_log("nextendo: first NAT check reply delivered");
    ret_x(c, r-6);
}
static void ov_stream_shutdown(Cpu *c) {
    if (arg_x(c, 1) > 2) return sock_fail(c, LE_INVAL);
    stream_result(c, stream_command('H', (int)arg_x(c, 0), (uint32_t)arg_x(c, 1), NULL));
}

// The guest gRPC worker uses EventFd as its wakeup counter. These are
// process-local descriptors. No host socket or network destination is exposed.
enum { EVENT_SLOTS = 32, WAKE_SEMAPHORE = 1, WAKE_CLOEXEC = 2, WAKE_NONBLOCK = 4 };
typedef struct { int fd, flags; uint64_t count; } WakeCounter;
static WakeCounter counters[EVENT_SLOTS];
static int next_event_fd = 64;
static PlatMutex event_lock = PLAT_MUTEX_INIT;
static PlatCond event_changed = PLAT_COND_INIT;

static WakeCounter *event_lookup(int fd) {
    if (fd < 64) return NULL;
    WakeCounter *e = &counters[fd % EVENT_SLOTS];
    return e->fd == fd ? e : NULL;
}
static void ov_event_create(Cpu *c) {
    if (!nx_ready()) return ov_sock_create(c);
    uint64_t flags = arg_x(c, 1);
    if ((flags & ~(uint64_t)(WAKE_SEMAPHORE | WAKE_CLOEXEC | WAKE_NONBLOCK)) ||
        arg_x(c, 0) == UINT64_MAX) return sock_fail(c, LE_INVAL);
    plat_mutex_lock(&event_lock);
    int fd = -1;
    for (int i = 0; i < EVENT_SLOTS && next_event_fd < INT32_MAX; i++) {
        int candidate = next_event_fd++;
        WakeCounter *e = &counters[candidate % EVENT_SLOTS];
        if (!e->fd) {
            e->fd = fd = candidate;
            e->flags = (int)flags;
            e->count = arg_x(c, 0);
            break;
        }
    }
    plat_mutex_unlock(&event_lock);
    if (fd < 0) return sock_fail(c, LE_MFILE);
    ret_x(c, fd);
}
static void ov_event_transfer(Cpu *c, int writing) {
    int fd = (int)arg_x(c, 0);
    uint64_t value = writing ? arg_x(c, 1) : 0;
    uint64_t *out = writing ? NULL : arg_p(c, 1);
    if (writing && value == UINT64_MAX) return sock_fail(c, LE_INVAL);
    if (!writing && !out) return sock_fail(c, LE_FAULT);
    int away = kern_core_away();
    plat_mutex_lock(&event_lock);
    WakeCounter *e;
    int error = 0;
    while ((e = event_lookup(fd))) {
        if (writing && value <= UINT64_MAX - 1 - e->count) {
            e->count += value;
            break;
        }
        if (!writing && e->count) {
            *out = (e->flags & WAKE_SEMAPHORE) ? 1 : e->count;
            e->count -= *out;
            break;
        }
        if (e->flags & WAKE_NONBLOCK) { error = LE_AGAIN; break; }
        plat_cond_wait(&event_changed, &event_lock);
    }
    plat_cond_broadcast(&event_changed);
    plat_mutex_unlock(&event_lock);
    kern_core_back(&away);
    if (!e) return sock_fail(c, LE_BADF);
    if (error) return sock_fail(c, error);
    ret_x(c, 0);
}
static void ov_event_read(Cpu *c) { ov_event_transfer(c, 0); }
static void ov_event_write(Cpu *c) { ov_event_transfer(c, 1); }
static void ov_event_close(Cpu *c) {
    int fd = (int)arg_x(c, 0);
    if (lobby_fd(fd)) { stream_result(c, stream_command('X', fd, 0, NULL)); return; }
    plat_mutex_lock(&event_lock);
    WakeCounter *e = event_lookup((int)arg_x(c, 0));
    if (e) {
        e->fd = 0;
        plat_cond_broadcast(&event_changed);
    }
    plat_mutex_unlock(&event_lock);
    if (!e) return sock_fail(c, LE_BADF);
    ret_x(c, 0);
}
static void ov_event_poll(Cpu *c) {
    if (!nx_ready()) return ov_sock_bad_fd(c);
    LanPollFd *fds = arg_p(c, 0);
    uint64_t n = arg_x(c, 1);
    int timeout = (int)arg_x(c, 2);
    if (n > 64 || (n && !fds)) return sock_fail(c, LE_INVAL);
    uint64_t deadline = plat_now_ns() + (uint64_t)(timeout > 0 ? timeout : 0) * 1000000;
    int away = kern_core_away();
    plat_mutex_lock(&event_lock);
    int count;
    for (;;) {
        count = 0;
        int streams = 0;
        for (uint64_t i = 0; i < n; i++) {
            LanPollFd *f = &fds[i];
            WakeCounter *e = event_lookup(f->fd);
            f->revents = 0;
            if (f->fd < 0) continue;
            if (lobby_fd(f->fd)) {
                streams++;
                plat_mutex_unlock(&event_lock);
                int revents = stream_command('P', f->fd, (uint16_t)f->events, NULL);
                plat_mutex_lock(&event_lock);
                f->revents = revents < 0 ? LAN_POLLERR : revents;
            } else if (!e) f->revents = LAN_POLLNVAL;
            else {
                if (e->count) f->revents |= f->events & (LAN_POLLIN | LAN_POLLRDNORM);
                if (e->count < UINT64_MAX - 1) f->revents |= f->events & LAN_POLLOUT;
            }
            if (f->revents) count++;
        }
        uint64_t now = plat_now_ns();
        if (count || (timeout >= 0 && now >= deadline)) break;
        if (timeout < 0 && !streams) plat_cond_wait(&event_changed, &event_lock);
        else {
            uint64_t wait = timeout < 0 ? UINT64_MAX : deadline - now;
            plat_cond_wait_ns(&event_changed, &event_lock, streams && wait > 5000000 ? 5000000 : wait);
        }
    }
    plat_mutex_unlock(&event_lock);
    kern_core_back(&away);
    ret_x(c, count);
}
static void ov_sock_errno(Cpu *c) { ret_x(c, (uint64_t)(int64_t)sock_errno); }
static void ov_sock_set_errno(Cpu *c) { sock_errno = (int32_t)arg_x(c, 0); }
typedef struct {
    int32_t flags, family, type, protocol;
    uint32_t addrlen;
    uint64_t pointer24, pointer32, next;
} GuestAddrInfo;
typedef struct { GuestAddrInfo ai; uint8_t address[16]; char name[256]; } LobbyAddress;
_Static_assert(sizeof(GuestAddrInfo) == 48, "guest addrinfo layout");
_Static_assert(offsetof(GuestAddrInfo, pointer24) == 24 && offsetof(GuestAddrInfo, pointer32) == 32,
               "C and SDK resolver pointer positions");
static PlatMutex addr_lock = PLAT_MUTEX_INIT;
static LobbyAddress *addresses[32];

// The launcher resolves the provider's route. Only the configured tenant and
// the game service port can use it. Other names retain the offline behavior.
static void socket_getaddrinfo(Cpu *c, int sdk_layout) {
    uint64_t *out = arg_p(c, 3);
    if (out) *out = 0;
    const char *name = arg_p(c, 0), *service = arg_p(c, 1);
    const GuestAddrInfo *h = arg_p(c, 2);
    uint8_t address[4];
    char expanded[256];
    int port = nx_lobby_name[0] && nx_expand_fqdn(name, expanded)
                   ? nx_resolve_endpoint(expanded, service, nx_lobby_name, nx_lobby_ip, address) : -1;
    int nat_role = 0;
    if (nx_lobby_name[0] && name && (!service || !service[0]) && nx_expand_fqdn(name, expanded)) {
        if (!strcmp(expanded, "nncs1-lp1.n.n.srv.nintendo.net")) nat_role = 1;
        else if (!strcmp(expanded, "nncs2-lp1.n.n.srv.nintendo.net")) nat_role = 2;
        if (nat_role || nx_pia_name(expanded)) {
            // The primary NNCS and PIA hosts use nex.nextendo.network independently of the lobby.
            port = stream_command('D', nat_role != 2, 4, address) == 4 ? 0 : -1;
        }
    }
    int datagram = port == 3478 || (port == 0 && h && (h->type == 2 || h->protocol == 17));
    int type = datagram ? 2 : 1, protocol = datagram ? 17 : 6;
    if (out && port >= 0 && nx_ready() &&
        (!h || ((!h->family || h->family == AF_INET_) && (!h->type || h->type == type) &&
                (!h->protocol || h->protocol == protocol)))) {
        plat_mutex_lock(&addr_lock);
        for (unsigned i = 0; i < sizeof addresses / sizeof *addresses; i++) {
            if (addresses[i]) continue;
            LobbyAddress *p = mem_kernel_alloc(sizeof *p, 16);
            memset(p, 0, sizeof *p);
            p->ai.family = AF_INET_;
            p->ai.type = type;
            p->ai.protocol = protocol;
            p->ai.addrlen = sizeof p->address;
            uintptr_t canonname = 0;
            if (h && (h->flags & 2)) {
                snprintf(p->name, sizeof p->name, "%s", expanded);
                canonname = (uintptr_t)p->name;
            }
            nx_addrinfo_pointers(&p->ai.pointer24, &p->ai.pointer32, sdk_layout,
                                 (uintptr_t)p->address, canonname);
            p->address[0] = sizeof p->address;
            p->address[1] = AF_INET_;
            p->address[2] = (uint8_t)(port >> 8);
            p->address[3] = (uint8_t)port;
            memcpy(p->address + 4, address, 4);
            addresses[i] = p;
            *out = (uintptr_t)p;
            break;
        }
        plat_mutex_unlock(&addr_lock);
        if (*out) {
            if (nat_role) rt_log("nextendo: game resolved NAT check server %d", nat_role);
            else if (port == 3478) {
                uint32_t ip;
                memcpy(&ip, address, sizeof ip);
                int registered = stream_command('A', 0, ip, NULL);
                static volatile int32_t seen;
                if (!plat_xchg32(&seen, 1)) rt_log("nextendo: numeric STUN endpoint registered=%d", registered == 0);
            }
            else if (!port && nx_pia_name(expanded)) rt_log("nextendo: game resolved PIA service %s", expanded);
            else if (!port) rt_log("nextendo: game resolved a name-only IPv4 query (%s)",
                                   !strcmp(expanded, nx_lobby_name) ? "tenant" : "numeric IPv4");
            else rt_log(port == 443 ? "nextendo: game resolved the configured lobby" :
                                      "nextendo: game resolved the session Gamesync address");
            ret_x(c, 0);
            return;
        }
    }
    if (nx_lobby_name[0] && name) {
        // Keep URLs, query strings and opaque player data out of diagnostics.
        if (nx_expand_fqdn(name, expanded)) name = expanded;
        size_t n = strnlen(name, 254);
        static const char *const domains[] = {".nintendo.net", ".nintendo.com", ".nextendo.network"};
        int known_domain = 0;
        if (n && n <= 253 && strspn(name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-") == n)
            for (size_t i = 0; i < sizeof domains / sizeof *domains; ++i) {
                size_t len = strlen(domains[i]);
                if (n > len && !strcmp(name + n - len, domains[i])) known_domain = 1;
            }
        int port = service && *service && strnlen(service, 6) <= 5 &&
                   strspn(service, "0123456789") == strlen(service) ? atoi(service) : -1;
        const char *display = "(unrecognized address format)";
        if (!n) display = "(empty name)";
        else if (known_domain || !strcmp(name, "localhost")) display = name;
        else if (n <= 15 && strspn(name, "0123456789.") == n) display = "(different IPv4)";
        else if (n <= 253 && strspn(name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-") == n) {
            // Report only the final two DNS labels for external services.
            // Session-specific prefixes stay private and nothing is resolved here.
            const char *last = strrchr(name, '.');
            if (last && last != name && last[1]) {
                const char *label = last;
                while (label > name && label[-1] != '.') --label;
                if (strlen(label) <= 64) display = label;
            } else display = "(single-label name)";
        }
        if (!strcmp(display, "(unrecognized address format)")) {
            // Describe syntax without writing the guest input, URLs or session material to disk.
            char separators[20] = {0};
            const char *allowed = "%:/[]@?#_+ ,;=";
            size_t used = 0;
            int non_ascii = 0, control = 0;
            for (size_t i = 0; i < n; ++i) {
                unsigned char ch = (unsigned char)name[i];
                non_ascii |= ch >= 128;
                control |= ch < 32 || ch == 127;
                if (strchr(allowed, ch) && !strchr(separators, ch))
                    separators[used++] = (char)ch;
            }
            rt_log("nextendo: lookup syntax bytes=%zu%s separators=[%s] non_ascii=%d control=%d",
                   n, n == 254 ? "+" : "", separators, non_ascii, control);
        }
        rt_log("nextendo: unresolved game destination %s port=%d family=%d type=%d protocol=%d",
               display, port,
               h ? h->family : 0, h ? h->type : 0, h ? h->protocol : 0);
    }
    NOTE(c, "socket name lookup -> EAI_AGAIN");
    ret_x(c, EAI_AGAIN_);
}
static void ov_sock_getaddrinfo(Cpu *c) { socket_getaddrinfo(c, 0); }
static void ov_sdk_getaddrinfo(Cpu *c) { socket_getaddrinfo(c, 1); }
// hostent *GetHostByNameWithOptions(const char *name, ...)
static void ov_sock_gethostbyname(Cpu *c) { NOTE(c, "socket name lookup -> none"); ret_x(c, 0); }
static void ov_sock_freeaddrinfo(Cpu *c) {
    void *p = arg_p(c, 0);
    if (!p) return;
    plat_mutex_lock(&addr_lock);
    for (unsigned i = 0; i < sizeof addresses / sizeof *addresses; i++) {
        if (addresses[i] != p) continue;
        addresses[i] = NULL;
        mem_kernel_free(p, sizeof(LobbyAddress));
        break;
    }
    plat_mutex_unlock(&addr_lock);
}
// const char *GAIStrError(AiErrno): one text, in guest-visible memory
static void ov_sock_gai_strerror(Cpu *c) {
    static char *text;
    if (!text) {
        static const char msg[] = "Temporary failure in name resolution (no network)";
        char *p = mem_kernel_alloc(sizeof msg, 16);
        memcpy(p, msg, sizeof msg);
        text = p;
    }
    ret_x(c, (uint64_t)(uintptr_t)text);
}
// int ResolverSetOption(...), ResolverGetOption(...): the resolver never runs
static void ov_sock_resolver_set(Cpu *c) { ret_x(c, 0); }
static void ov_sock_resolver_get(Cpu *c) { sock_fail(c, E_INVAL); }
static void ov_htonl(Cpu *c) { ret_x(c, __builtin_bswap32((uint32_t)arg_x(c, 0))); }
static void ov_htons(Cpu *c) { ret_x(c, __builtin_bswap16((uint16_t)arg_x(c, 0))); }
// int InetPton(int af, const char *text, void *out): IPv4 dotted quads
static void ov_inet_pton(Cpu *c) {
    int af = (int)arg_x(c, 0);
    const char *s = arg_p(c, 1);
    uint8_t *out = arg_p(c, 2);
    if (af != AF_INET_) { sock_fail(c, E_AFNOSUPPORT); return; }
    unsigned v[4];
    char tail;
    if (!s || !out || sscanf(s, "%u.%u.%u.%u%c", &v[0], &v[1], &v[2], &v[3], &tail) != 4 || v[0] > 255 || v[1] > 255 ||
        v[2] > 255 || v[3] > 255) {
        ret_x(c, 0);
        return;
    }
    for (int i = 0; i < 4; i++) out[i] = (uint8_t)v[i];
    ret_x(c, 1);
}
// const char *InetNtop(int af, const void *addr, char *out, socklen_t size): IPv4
static void ov_inet_ntop(Cpu *c) {
    int af = (int)arg_x(c, 0);
    const uint8_t *a = arg_p(c, 1);
    char *out = arg_p(c, 2);
    uint32_t n = (uint32_t)arg_x(c, 3);
    char buf[16];
    if (af != AF_INET_ || !a || !out) { sock_fail(c, af != AF_INET_ ? E_AFNOSUPPORT : E_INVAL); ret_x(c, 0); return; }
    int k = snprintf(buf, sizeof buf, "%u.%u.%u.%u", a[0], a[1], a[2], a[3]);
    if ((uint32_t)k + 1 > n) { sock_fail(c, E_INVAL); ret_x(c, 0); return; }
    memcpy(out, buf, (size_t)k + 1);
    ret_x(c, (uint64_t)(uintptr_t)out);
}

// ==== nn::ssl and the nnssl* C functions
static volatile int64_t ssl_ids;
static void ov_ssl_ok(Cpu *c) { NOTE(c, "ssl initialisation"); ret_x(c, 0); }
// Result Context::Create(SslVersion), ImportServerPki(uint64_t *id, ...), ImportClientPki(uint64_t *id, ...),
// ImportCrl(uint64_t *id, ...): local objects, given ids
static void ov_ssl_context_create(Cpu *c) {
    uint64_t *self = arg_p(c, 0);
    if (self) *self = (uint64_t)plat_inc64(&ssl_ids);
    NOTE(c, "ssl::Context::Create");
    ret_x(c, 0);
}
static void ov_ssl_import(Cpu *c) {
    uint64_t *id = arg_p(c, 1);
    if (id) *id = (uint64_t)plat_inc64(&ssl_ids);
    ret_x(c, 0);
}
static void ov_ssl_unavailable(Cpu *c) { NOTE(c, "ssl connection or certificate store -> unavailable"); ret_x(c, R_SSL_UNAVAILABLE); }
// Inside the isolated lobby route the built-in trust store contains the CA
// delivered by the selected provider. The guest TLS library validates the peer.
typedef struct { uint32_t id, status; uint64_t size, data; } GuestCertificate;
static void ov_ssl_root_size(Cpu *c) {
    uint32_t *size = arg_p(c, 0);
    if (!size || !arg_p(c, 1) || arg_x(c, 2) != 1 || !nx_ready() || !nx_root_size)
        return ov_ssl_unavailable(c);
    *size = sizeof(GuestCertificate) + nx_root_size;
    ret_x(c, 0);
}
static void ov_ssl_root(Cpu *c) {
    uint64_t *out = arg_p(c, 0);
    uint8_t *buf = arg_p(c, 1);
    if (!out || !buf || !arg_p(c, 3) || arg_x(c, 4) != 1 || !nx_ready() || !nx_root_size ||
        arg_x(c, 2) < sizeof(GuestCertificate) + nx_root_size) return ov_ssl_unavailable(c);
    uint8_t *der = buf + sizeof(GuestCertificate);
    GuestCertificate record = {0, 1, nx_root_size, (uintptr_t)der};
    memcpy(buf, &record, sizeof record);
    memcpy(der, nx_root, nx_root_size);
    *out = (uintptr_t)buf;
    ret_x(c, 0);
    static volatile int32_t seen;
    if (!plat_xchg32(&seen, 1)) rt_log("nextendo: game received the provider trust anchor");
}
// nnResult nnsslContextGetContextId(const nnsslContext *, uint64_t *id)
static void ov_ssl_context_id(Cpu *c) {
    const uint64_t *ctx = arg_p(c, 0);
    uint64_t *id = arg_p(c, 1);
    if (id) *id = ctx ? *ctx : 0;
    ret_x(c, 0);
}

// ==== nn::ldn: local wireless off
static void ov_ldn_unavailable(Cpu *c) { NOTE(c, "ldn (local wireless) -> unavailable"); ret_x(c, R_LDN_UNAVAILABLE); }
static void ov_ldn_state(Cpu *c) { ret_x(c, 0); }          // State GetState(): None
static void ov_ldn_void(Cpu *c) { (void)c; }               // Finalize, CloseStation, ... after a failed Initialize
static void ov_ldn_reason(Cpu *c) { ret_x(c, 0); }         // DisconnectReason GetDisconnectReason(): None
// Ipv4Address MakeBroadcastAddress(Ipv4Address, SubnetMask)
static void ov_ldn_broadcast(Cpu *c) { ret_x(c, (uint32_t)arg_x(c, 0) | ~(uint32_t)arg_x(c, 1)); }
// void AttachStateChangeEvent(os::SystemEventType *): bound, never signalled
static void ov_ldn_state_event(Cpu *c) {
    uint64_t ev = arg_x(c, 0);
    if (ev) kern_bind_system_event(c, ev, 0);
}

// ==== nn::friends
static void ov_friends_unavailable(Cpu *c) { NOTE(c, "friends -> unavailable"); ret_x(c, R_FRIENDS_UNAVAILABLE); }
typedef struct {
    uint64_t id;
    char nickname[33];
    uint8_t status, same_game, favorite;
} NxFriend;
static NxFriend nx_friends[512];
static int nx_friend_count = -1;

static int nx_read_friends(void) {
    uint16_t count;
    if (fread(&count, sizeof count, 1, stdin) != 1 || count > 512) return 0;
    for (unsigned i = 0; i < count; ++i) {
        NxFriend *f = &nx_friends[i];
        if (fread(&f->id, 8, 1, stdin) != 1 || !f->id ||
            fread(f->nickname, 1, 33, stdin) != 33 || f->nickname[32] ||
            fread(&f->status, 1, 1, stdin) != 1 || f->status > 2 ||
            fread(&f->same_game, 1, 1, stdin) != 1 || f->same_game > 1 ||
            fread(&f->favorite, 1, 1, stdin) != 1 || f->favorite > 1) return 0;
    }
    nx_friend_count = count;
    return 1;
}
static int nx_has_friends(void) { return nx_friend_count >= 0 && (uint64_t)time(NULL) < nx_expiry; }

static void ov_friends_list(Cpu *c) {
    int32_t *count = arg_p(c, 0);
    if (count) *count = 0;
    if (nx_has_friends()) {
        uint64_t *ids = arg_p(c, 1);
        int offset = (int32_t)arg_x(c, 2), max = (int32_t)arg_x(c, 3);
        const uint8_t *filter = arg_p(c, 4);
        if (!count || offset < 0 || max < 0 || (max && !ids)) return ov_friends_unavailable(c);
        uint32_t status = 0;
        if (filter) memcpy(&status, filter, 4);
        for (int i = 0; i < nx_friend_count && *count < max; ++i) {
            const NxFriend *f = &nx_friends[i];
            if ((status && !f->status) || (filter && ((filter[4] && !f->favorite) ||
                                                       (filter[5] && !f->same_game)))) continue;
            if (offset) { --offset; continue; }
            ids[(*count)++] = f->id;
        }
        rt_log("nextendo: GetFriendList returned %d of %d", *count, nx_friend_count);
    } else { NOTE(c, "friends::GetFriendList -> empty"); }
    ret_x(c, 0);
}
// Splatoon 3's SDK Friend and Profile are 0x200 and 0x100 bytes respectively.
// Keep the slot for each requested NSA ID, including an invalid record for unknown IDs.
static void nx_friend_details(Cpu *c, int profile) {
    if (!nx_has_friends()) return ov_friends_unavailable(c);
    uint8_t *out = arg_p(c, profile ? 1 : 0);
    const uint64_t *ids = arg_p(c, profile ? 2 : 1);
    int count = (int32_t)arg_x(c, profile ? 3 : 2);
    unsigned stride = profile ? 0x100 : 0x200;
    if (count < 0 || count > 512 || (count && (!out || !ids))) return ov_friends_unavailable(c);
    int matched = 0;
    for (int i = 0; i < count; ++i, out += stride) {
        const uint64_t id = ids[i];
        memset(out, 0, stride);
        for (int j = 0; j < nx_friend_count; ++j) {
            const NxFriend *f = &nx_friends[j];
            if (f->id != id) continue;
            if (profile) {
                memcpy(out, &id, 8);
                memcpy(out + 8, f->nickname, 33);
                out[0xd0] = 1;
            } else {
                uint64_t uid[2];
                account_uid(uid);
                memcpy(out, uid, 16);
                memcpy(out + 0x10, &id, 8);
                memcpy(out + 0x18, f->nickname, 33);
                out[0x58] = f->status;
                out[0x5c] = f->same_game;
                out[0x120] = f->favorite;
                out[0x128] = 1;
            }
            ++matched;
            break;
        }
    }
    static volatile int32_t seen_friend, seen_profile;
    if (!plat_xchg32(profile ? &seen_profile : &seen_friend, 1))
        rt_log("nextendo: %s matched %d of %d", profile ? "GetProfileList" : "UpdateFriendInfo", matched, count);
    ret_x(c, 0);
}
static void ov_friends_update(Cpu *c) { nx_friend_details(c, 0); }
static void ov_friends_profiles(Cpu *c) { nx_friend_details(c, 1); }
static void ov_friend_image(Cpu *c) {
    // Friend::GetProfileImage(size_t *out_size, void *buffer, size_t capacity) const.
    // The friend snapshot contains no image. A successful empty read selects the game's placeholder.
    uint64_t *size = arg_p(c, 1);
    if (!size) return ov_friends_unavailable(c);
    *size = 0;
    static volatile int32_t seen;
    if (nx_has_friends() && !plat_xchg32(&seen, 1)) rt_log("nextendo: friend profile image returned empty");
    ret_x(c, 0);
}
// Result AsyncContext::HasDone(bool *): the friends calls above never start one
static void ov_friends_done(Cpu *c) {
    uint8_t *out = arg_p(c, 1);
    if (out) *out = 1;
    ret_x(c, 0);
}
static void ov_friends_result(Cpu *c) { ret_x(c, nx_has_friends() ? 0 : R_FRIENDS_UNAVAILABLE); }
static void ov_friends_ok(Cpu *c) { ret_x(c, 0); }   // AddPlayHistory: kept nowhere

// ==== nn::bcat: offline or the explicitly supplied delivery snapshot
#include "nextendo_bcat.inc"
static void ov_bcat_initialize(Cpu *c) { NOTE(c, "bcat::Initialize"); ret_x(c, 0); }
static void ov_bcat_void(Cpu *c) { (void)c; }
static void ov_bcat_status(Cpu *c) { ret_x(c, 9); }   // DeliveryCacheProgress::GetStatus(): Done

// ==== nn::nsd
// Result GetEnvironmentIdentifier(EnvironmentIdentifier *): char[8]
static void ov_nsd_environment(Cpu *c) {
    char *out = arg_p(c, 0);
    if (out) {
        memset(out, 0, 8);
        memcpy(out, "lp1", 3);
    }
    ret_x(c, 0);
}
// Result ResolveEx(Fqdn *out, const Fqdn &in): char[256]
static void ov_nsd_resolve(Cpu *c) {
    char *out = arg_p(c, 0);
    const char *in = arg_p(c, 1);
    if (nx_lobby_name[0] && out && in) {
        char expanded[256] = {0};
        if (!nx_expand_fqdn(in, expanded)) {
            ret_x(c, RT_RESULT(141, 1));
            return;
        }
        memcpy(out, expanded, sizeof expanded);
        ret_x(c, 0);
        return;
    }
    if (out && in) memmove(out, in, 256), out[255] = 0;
    NOTE(c, "nsd::ResolveEx (name kept, nothing is looked up)");
    ret_x(c, 0);
}

// ==== nn::ngc::ProfanityFilter
static void ov_ngc_ok(Cpu *c) { NOTE(c, "ngc::ProfanityFilter (masks nothing)"); ret_x(c, 0); }
static void ov_ngc_void(Cpu *c) { (void)c; }
// Result MaskProfanityWordsInText(int *count, char *text, uint32_t languages)
static void ov_ngc_mask(Cpu *c) {
    int32_t *count = arg_p(c, 0);
    if (count) *count = 0;
    ret_x(c, 0);
}

// ==== nn::ec, nn::web, nn::album
static void ov_ec_shop(Cpu *c) { NOTE(c, "ec::ShowShopAddOnContentList: no shop"); }
static void ov_web_unavailable(Cpu *c) { NOTE(c, "web::ShowLobbyPage -> unavailable"); ret_x(c, R_WEB_UNAVAILABLE); }
static void ov_album_initialize(Cpu *c) { ret_x(c, 0); }
static void ov_album_unavailable(Cpu *c) { NOTE(c, "album -> unavailable"); ret_x(c, R_ALBUM_UNAVAILABLE); }
static void ov_album_void(Cpu *c) { (void)c; }

// ==== nn::pctl: no restrictions
static void ov_pctl_true(Cpu *c) { ret_x(c, 1); }   // IsFreeCommunicationAvailable, TryBeginFreeCommunication
static void ov_pctl_void(Cpu *c) { (void)c; }

// ==== nn::account. Offline unless the explicit 12.0.1 launch supplies a session over a pipe.
static uint64_t nx_pid;
static uint32_t nx_size;
static char nx_token[8193];

int nextendo_read_account(void) {
    const char *lan = cfg_get("SPLAT3_LAN");
    if (strcmp(rt_target.name, "splatoon3-v1201") || (lan && *lan && strcmp(lan, "off") && strcmp(lan, "0"))) return 0;
#ifdef _WIN32
    if (GetFileType(GetStdHandle(STD_INPUT_HANDLE)) != FILE_TYPE_PIPE || _setmode(_fileno(stdin), _O_BINARY) < 0) return 0;
#else
    struct stat st;
    if (fstat(fileno(stdin), &st) || !S_ISFIFO(st.st_mode)) return 0;
#endif
    // Little-endian KNA1, player ID, Unix expiration, byte count and compact BAAS JWT.
    char magic[4];
    uint64_t pid, expiry, sample = 0, now = (uint64_t)time(NULL);
    uint32_t len;
    if (fread(magic, 1, 4, stdin) != 4 || memcmp(magic, "KNA", 3) || magic[3] < '1' || magic[3] > '6' ||
        fread(&pid, 8, 1, stdin) != 1 || !pid || fread(&expiry, 8, 1, stdin) != 1 ||
        expiry <= now || expiry > now + 10800 || fread(&len, 4, 1, stdin) != 1 ||
        len < 5 || len >= sizeof nx_token || fread(nx_token, 1, len, stdin) != len) return 0;
    if (magic[3] != '1') {
#ifdef _WIN32
        uint64_t ends[2];
        if (fread(ends, sizeof ends, 1, stdin) != 1 || ends[0] == ends[1]) return 0;
        HANDLE tx = (HANDLE)(uintptr_t)ends[0], rx = (HANDLE)(uintptr_t)ends[1];
        if (GetFileType(tx) != FILE_TYPE_PIPE || GetFileType(rx) != FILE_TYPE_PIPE) return 0;
        if (magic[3] >= '3' && (fread(&sample, sizeof sample, 1, stdin) != 1 ||
                                (sample && (sample < 946684800 || sample >= 4102444800ULL)))) return 0;
        if (magic[3] >= '4') {
            int n = fgetc(stdin);
            if (n <= 0 || n > 253 || fread(nx_lobby_name, 1, n, stdin) != (size_t)n ||
                memchr(nx_lobby_name, 0, n) || fread(nx_lobby_ip, 1, 4, stdin) != 4 ||
                fread(&nx_root_size, sizeof nx_root_size, 1, stdin) != 1 || !nx_root_size ||
                nx_root_size > sizeof nx_root || fread(nx_root, 1, nx_root_size, stdin) != nx_root_size) return 0;
        }
        if (magic[3] >= '5' && !bcat_read_snapshot()) return 0;
        if (magic[3] >= '6' && !nx_read_friends()) return 0;
        nx_request = tx;
        nx_reply = rx;
#else
        return 0;
#endif
    }
    if (fgetc(stdin) != EOF || ferror(stdin)) return 0;
    unsigned dots = 0;
    for (uint32_t i = 0; i < len; i++) {
        unsigned char ch = (unsigned char)nx_token[i];
        if (ch == '.' && i && i + 1 < len && nx_token[i-1] != '.') { dots++; continue; }
        if (!(ch >= 'A' && ch <= 'Z') && !(ch >= 'a' && ch <= 'z') && !(ch >= '0' && ch <= '9') && ch != '-' && ch != '_') return 0;
    }
    if (dots != 2) return 0;
    nx_pid = pid;
    nx_expiry = expiry;
    nx_size = len;
    nx_clock_utc = sample;
    nx_clock_lifetime = expiry - now;
    nx_clock_tick = plat_now_ns();
    rt_log("nextendo: launch account loaded");
    return 1;
}

static int nx_active(const void *h) {
    return nx_pid && (uint64_t)time(NULL) < nx_expiry && account_handle_open(h);
}

// Result IsNetworkServiceAccountAvailable(bool *, const UserHandle &)
static void ov_nsa_available(Cpu *c) {
    uint8_t *out = arg_p(c, 0);
    int ok = nx_active(arg_p(c, 1));
    if (out) *out = (uint8_t)ok;
    if (ok) {
        static volatile int32_t seen;
        if (!plat_xchg32(&seen, 1)) rt_log("nextendo: game recognized an available player account");
    } else { NOTE(c, "account::IsNetworkServiceAccountAvailable -> false"); }
    ret_x(c, 0);
}
// A launch already holds the player's unexpired cached credential. Expose its completed
// cache operation to the game, including moves and the waitable event. The guest SDK
// still constructs/destroys its own objects and handles every unrelated operation.
static PlatMutex cache_lock = PLAT_MUTEX_INIT;
static uint64_t cache_ops[32];
static int cache_slot(uint64_t key) {
    for (int i = 0; i < 32; i++) if (cache_ops[i] == key) return i;
    return -1;
}
static int is_cache_op(Cpu *c) {
    uint64_t key = arg_x(c, 0);
    plat_mutex_lock(&cache_lock);
    int found = key && cache_slot(key) >= 0;
    plat_mutex_unlock(&cache_lock);
    return found;
}
static void ov_nsa_cache_async(Cpu *c) {
    uint64_t key = arg_x(c, 0);
    if (key && nx_ready() && nx_active(arg_p(c, 1))) {
        plat_mutex_lock(&cache_lock);
        int slot = cache_slot(key);
        if (slot < 0) slot = cache_slot(0);
        if (slot >= 0) cache_ops[slot] = key;
        plat_mutex_unlock(&cache_lock);
        if (slot >= 0) {
            rt_log("nextendo: game requested its cached ID token asynchronously");
            ret_x(c, 0);
            return;
        }
    }
    NOTE(c, "account::EnsureNetworkServiceAccountIdTokenCacheAsync -> unavailable");
    ret_x(c, R_ACCOUNT_NSA_UNAVAILABLE);
}
static void obs_cache_release(Cpu *c) {
    plat_mutex_lock(&cache_lock);
    int slot = cache_slot(arg_x(c, 0));
    if (slot >= 0) cache_ops[slot] = 0;
    plat_mutex_unlock(&cache_lock);
    rt_original(c);
}
static void obs_cache_move(Cpu *c) {
    uint64_t dst = arg_x(c, 0), src = arg_x(c, 1);
    if (src != dst && src && dst) {
        plat_mutex_lock(&cache_lock);
        int old = cache_slot(dst), moved = cache_slot(src);
        if (old >= 0) cache_ops[old] = 0;
        if (moved >= 0) cache_ops[moved] = dst;
        plat_mutex_unlock(&cache_lock);
    }
    rt_original(c);
}
static void obs_cache_done(Cpu *c) {
    if (!is_cache_op(c)) { rt_original(c); return; }
    uint8_t *done = arg_p(c, 1);
    if (done) *done = 1;
    ret_x(c, done ? 0 : R_ACCOUNT_NSA_UNAVAILABLE);
}
static void obs_cache_result(Cpu *c) {
    if (!is_cache_op(c)) { rt_original(c); return; }
    ret_x(c, (uint64_t)time(NULL) < nx_expiry ? 0 : R_ACCOUNT_NSA_UNAVAILABLE);
}
static void obs_cache_event(Cpu *c) {
    if (!is_cache_op(c)) { rt_original(c); return; }
    uint64_t ev = arg_x(c, 1);
    if (!ev) { ret_x(c, R_ACCOUNT_NSA_UNAVAILABLE); return; }
    kern_bind_system_event(c, ev, 0);
    kern_signal_system_event(ev);
    ret_x(c, 0);
}
static void ov_nsa_cached_info(Cpu *c) {
    NOTE(c, "account::LoadCachedNintendoAccountInfo -> unavailable");
    ret_x(c, R_ACCOUNT_NSA_UNAVAILABLE);
}
static void ov_nsa_ensure(Cpu *c) { ret_x(c, nx_active(arg_p(c, 0)) ? 0 : R_ACCOUNT_NSA_UNAVAILABLE); }
static void ov_nsa_id(Cpu *c) {
    uint64_t *out = arg_p(c, 0);
    if (!out || !nx_active(arg_p(c, 1))) { ret_x(c, R_ACCOUNT_NSA_UNAVAILABLE); return; }
    *out = nx_pid;
    ret_x(c, 0);
}
static void ov_nsa_load(Cpu *c) {
    uint64_t *size = arg_p(c, 0);
    char *buf = arg_p(c, 1);
    if (!size || !buf || !nx_active(arg_p(c, 3)) || arg_x(c, 2) < nx_size) {
        ret_x(c, R_ACCOUNT_NSA_UNAVAILABLE); return;
    }
    memcpy(buf, nx_token, nx_size);
    if (arg_x(c, 2) > nx_size) buf[nx_size] = 0;
    *size = nx_size;
    rt_log("nextendo: game read its cached ID token");
    ret_x(c, 0);
}

// ==== nn::time
static int64_t nx_sample_time(void) {
    if (!nx_clock_utc || (uint64_t)time(NULL) >= nx_expiry) return 0;
    uint64_t age = (plat_now_ns() - nx_clock_tick) / 1000000000;
    return age < nx_clock_lifetime ? (int64_t)(nx_clock_utc + age) : 0;
}
int nextendo_clock_sync(void) {
    if (!nx_sample_time()) return 0;
    plat_xchg32(&nx_clock_synced, 1);
    return 1;
}
int64_t nextendo_network_time(void) {
    return plat_cas32(&nx_clock_synced, 0, 0) ? nx_sample_time() : 0;
}
static void ov_time_accuracy(Cpu *c) { ret_x(c, nextendo_network_time() != 0); }

// ==== nn::crypto: the random source (csrng)
// void GenerateCryptographicallyRandomBytes(void *, size_t)
static void ov_random_bytes(Cpu *c) {
    void *p = arg_p(c, 0);
    uint64_t n = arg_x(c, 1);
    if (n && (!p || !plat_random(p, (size_t)n))) rt_fatal("nn::crypto::GenerateCryptographicallyRandomBytes: %llu bytes",
                                                          (unsigned long long)n);
}

// ==== registration
HOST_OVERRIDE("_ZN2nn4nifm10InitializeEv", ov_nifm_initialize);
HOST_OVERRIDE("_ZN2nn4nifm18IsNetworkAvailableEv", ov_nifm_available);
HOST_OVERRIDE("_ZN2nn4nifm19SetLocalNetworkModeEb", ov_nifm_local);
HOST_OVERRIDE("_ZN2nn4nifm20CancelNetworkRequestEv", ov_nifm_cancel);
HOST_OVERRIDE("_ZN2nn4nifm22GetCurrentIpConfigInfoEP7in_addrS2_S2_S2_S2_", ov_nifm_route_config);
HOST_OVERRIDE("_ZN2nn4nifm22GetCurrentProxySettingEPNS0_12ProxySettingE", ov_nifm_unavailable);
HOST_OVERRIDE("_ZN2nn4nifm22IsNetworkRequestOnHoldEv", ov_nifm_on_hold);
HOST_OVERRIDE("_ZN2nn4nifm27SubmitNetworkRequestAndWaitEv", ov_nifm_submit);
HOST_OVERRIDE("_ZN2nn4nifm31HandleNetworkRequestErrorResultEv", ov_nifm_handle_error);

HOST_OVERRIDE("_ZN2nn6socket10InitializeEPvmmi", ov_sock_initialize);
HOST_OVERRIDE("_ZN2nn6socket8FinalizeEv", ov_sock_finalize);
HOST_OVERRIDE("_ZN2nn6socket6SocketENS0_6FamilyENS0_4TypeENS0_8ProtocolE", ov_stream_open);
HOST_OVERRIDE("_ZN2nn6socket6SocketEiii", ov_stream_open);
HOST_OVERRIDE("_ZN2nn6socket7EventFdEmNS0_12EventFdFlagsE", ov_event_create);
HOST_OVERRIDE("_ZN2nn6socket10SetSockOptEiNS0_5LevelENS0_6OptionEPKvj", ov_stream_setopt);
HOST_OVERRIDE("_ZN2nn6socket11EventFdReadEiPm", ov_event_read);
HOST_OVERRIDE("_ZN2nn6socket12EventFdWriteEim", ov_event_write);
HOST_OVERRIDE("_ZN2nn6socket4BindEiPK8sockaddrj", ov_nat_bind);
HOST_OVERRIDE("_ZN2nn6socket4BindEiPKNS0_8SockAddrEj", ov_nat_bind);
HOST_OVERRIDE("_ZN2nn6socket4PollEP6pollfdmi", ov_event_poll);
HOST_OVERRIDE("_ZN2nn6socket5CloseEi", ov_event_close);
HOST_OVERRIDE("_ZN2nn6socket6SendToEiPKvmNS0_7MsgFlagEPKNS0_8SockAddrEj", ov_nat_sendto);
HOST_OVERRIDE("_ZN2nn6socket6SendToEiPKvmiPK8sockaddrj", ov_nat_sendto);
HOST_OVERRIDE("_ZN2nn6socket8RecvFromEiPvmNS0_7MsgFlagEPNS0_8SockAddrEPj", ov_nat_recvfrom);
HOST_OVERRIDE("_ZN2nn6socket8RecvFromEiPvmiP8sockaddrPj", ov_nat_recvfrom);
HOST_OVERRIDE("_ZN2nn6socket8ShutdownEii", ov_stream_shutdown);
HOST_OVERRIDE("_ZN2nn6socket11GetAddrInfoEPKcS2_PK8addrinfoPPS3_", ov_sock_getaddrinfo);
HOST_OVERRIDE("_ZN2nn6socket11GetAddrInfoEPKcS2_PKNS0_8AddrInfoEPPS3_", ov_sdk_getaddrinfo);
HOST_OVERRIDE("_ZN2nn6socket12FreeAddrInfoEP8addrinfo", ov_sock_freeaddrinfo);
HOST_OVERRIDE("_ZN2nn6socket12FreeAddrInfoEPNS0_8AddrInfoE", ov_sock_freeaddrinfo);
HOST_OVERRIDE("_ZN2nn6socket11GAIStrErrorENS0_7AiErrnoE", ov_sock_gai_strerror);
HOST_OVERRIDE("_ZN2nn6socket12GetLastErrnoEv", ov_sock_errno);
HOST_OVERRIDE("_ZN2nn6socket12GetLastErrorEv", ov_sock_errno);
HOST_OVERRIDE("_ZN2nn6socket8InetNtopEiPKvPcj", ov_inet_ntop);
HOST_OVERRIDE("_ZN2nn6socket8InetPtonEiPKcPv", ov_inet_pton);
HOST_OVERRIDE("_ZN2nn6socket9InetHtonlEj", ov_htonl);
HOST_OVERRIDE("_ZN2nn6socket9InetHtonsEt", ov_htons);
HOST_OVERRIDE("_ZN2nn6socket9InetNtohlEj", ov_htonl);
HOST_OVERRIDE("_ZN2nn6socket9InetNtohsEt", ov_htons);
HOST_OVERRIDE("nnsocketSocket", ov_stream_open);
HOST_OVERRIDE("nnsocketAccept", ov_sock_bad_fd);
HOST_OVERRIDE("nnsocketBind", ov_nat_bind);
HOST_OVERRIDE("nnsocketClose", ov_event_close);
HOST_OVERRIDE("nnsocketConnect", ov_stream_connect);
HOST_OVERRIDE("nnsocketFcntl", ov_stream_fcntl);
HOST_OVERRIDE("nnsocketGetPeerName", ov_sock_bad_fd);
HOST_OVERRIDE("nnsocketGetSockName", ov_nat_sockname);
HOST_OVERRIDE("nnsocketGetSockOpt", ov_stream_getopt);
HOST_OVERRIDE("nnsocketListen", ov_sock_bad_fd);
HOST_OVERRIDE("nnsocketPoll", ov_event_poll);
HOST_OVERRIDE("nnsocketRecv", ov_stream_recv);
HOST_OVERRIDE("nnsocketRecvMsg", ov_stream_recvmsg);
HOST_OVERRIDE("nnsocketSend", ov_stream_send);
HOST_OVERRIDE("nnsocketSendMsg", ov_stream_sendmsg);
HOST_OVERRIDE("nnsocketSetSockOpt", ov_stream_setopt);
HOST_OVERRIDE("nnsocketShutdown", ov_stream_shutdown);
HOST_OVERRIDE("nnsocketGetAddrInfo", ov_sock_getaddrinfo);
HOST_OVERRIDE("nnsocketFreeAddrInfo", ov_sock_freeaddrinfo);
HOST_OVERRIDE("nnsocketGAIStrError", ov_sock_gai_strerror);
HOST_OVERRIDE("nnsocketGetHostByNameWithOptions", ov_sock_gethostbyname);
HOST_OVERRIDE("nnsocketGetLastErrno", ov_sock_errno);
HOST_OVERRIDE("nnsocketSetLastErrno", ov_sock_set_errno);
HOST_OVERRIDE("nnsocketResolverSetOption", ov_sock_resolver_set);
HOST_OVERRIDE("nnsocketResolverGetOption", ov_sock_resolver_get);
HOST_OVERRIDE("nnsocketInetHtonl", ov_htonl);
HOST_OVERRIDE("nnsocketInetHtons", ov_htons);
HOST_OVERRIDE("nnsocketInetNtohl", ov_htonl);
HOST_OVERRIDE("nnsocketInetNtohs", ov_htons);

HOST_OVERRIDE("_ZN2nn3ssl10InitializeEv", ov_ssl_ok);
HOST_OVERRIDE("_ZN2nn3ssl8FinalizeEv", ov_ssl_ok);
HOST_OVERRIDE("_ZN2nn3ssl7Context6CreateENS1_10SslVersionE", ov_ssl_context_create);
HOST_OVERRIDE("_ZN2nn3ssl7Context15ImportServerPkiEPmPKcjNS0_17CertificateFormatE", ov_ssl_import);
HOST_OVERRIDE("_ZN2nn3ssl7Context15ImportClientPkiEPmPKcS4_jj", ov_ssl_import);
HOST_OVERRIDE("_ZN2nn3ssl7Context9ImportCrlEPmPKcj", ov_ssl_import);
HOST_OVERRIDE("_ZN2nn3ssl10Connection19SetSessionCacheModeENS1_16SessionCacheModeE", ov_ssl_unavailable);
HOST_OVERRIDE("_ZN2nn3ssl14BuiltInManager22GetBuiltInCertificatesEPPNS0_26BuiltInCertificateInfoBaseEPhjPNS0_15CaCertificateIdEj",
              ov_ssl_root);
HOST_OVERRIDE("_ZN2nn3ssl14BuiltInManager28GetBuiltInCertificateBufSizeEPjPNS0_15CaCertificateIdEj", ov_ssl_root_size);
HOST_OVERRIDE("nnsslInitialize", ov_ssl_ok);
HOST_OVERRIDE("nnsslFinalize", ov_ssl_ok);
HOST_OVERRIDE("nnsslContextDestroy", ov_ssl_ok);
HOST_OVERRIDE("nnsslContextGetContextId", ov_ssl_context_id);
HOST_OVERRIDE("nnsslConnectionCreate", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionDestroy", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionDoHandshakeWithCertBuffer", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionGetConnectionId", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionGetNextAlpnProto", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionGetServerCertDetail", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionGetVerifyCertError", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionPeek", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionPending", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionRead", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionSetHostName", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionSetIoMode", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionSetNextAlpnProto", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionSetOption", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionSetServerCertBuffer", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionSetSessionCacheMode", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionSetSocketDescriptor", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionSetVerifyOption", ov_ssl_unavailable);
HOST_OVERRIDE("nnsslConnectionWrite", ov_ssl_unavailable);

HOST_OVERRIDE("_ZN2nn3ldn10InitializeEv", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn8FinalizeEv", ov_ldn_void);
HOST_OVERRIDE("_ZN2nn3ldn8GetStateEv", ov_ldn_state);
HOST_OVERRIDE("_ZN2nn3ldn19GetDisconnectReasonEv", ov_ldn_reason);
HOST_OVERRIDE("_ZN2nn3ldn20MakeBroadcastAddressENS0_11Ipv4AddressENS0_10SubnetMaskE", ov_ldn_broadcast);
HOST_OVERRIDE("_ZN2nn3ldn22AttachStateChangeEventEPNS_2os15SystemEventTypeE", ov_ldn_state_event);
HOST_OVERRIDE("_ZN2nn3ldn10DisconnectEv", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn11OpenStationEv", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn11ScanPrivateEPNS0_11NetworkInfoEPiiRKNS0_10ScanFilterEi", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn11SetProtocolENS0_8ProtocolE", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn12CloseStationEv", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn13CreateNetworkERKNS0_13NetworkConfigERKNS0_14SecurityConfigERKNS0_10UserConfigE", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn14ConnectPrivateERKNS0_13NetworkConfigERKNS0_14SecurityConfigERKNS0_17SecurityParameterERKNS0_"
              "10UserConfigEiNS0_13ConnectOptionE", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn14DestroyNetworkEv", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn14GetIpv4AddressEPNS0_11Ipv4AddressEPNS0_10SubnetMaskE", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn14GetNetworkInfoEPNS0_11NetworkInfoE", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn15OpenAccessPointEv", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn16CloseAccessPointEv", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn16SetAdvertiseDataEPKvm", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn20AddAcceptFilterEntryENS0_10MacAddressE", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn20CreateNetworkPrivateERKNS0_13NetworkConfigERKNS0_14SecurityConfigERKNS0_17SecurityParameterE"
              "RKNS0_10UserConfigEiPKNS0_12AddressEntryE", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn20GetSecurityParameterEPNS0_17SecurityParameterE", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn22SetStationAcceptPolicyENS0_12AcceptPolicyE", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn4ScanEPNS0_11NetworkInfoEPiiRKNS0_10ScanFilterEi", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn6RejectENS0_11Ipv4AddressE", ov_ldn_unavailable);
HOST_OVERRIDE("_ZN2nn3ldn7ConnectERKNS0_11NetworkInfoERKNS0_14SecurityConfigERKNS0_10UserConfigEiNS0_13ConnectOptionE",
              ov_ldn_unavailable);

HOST_OVERRIDE("_ZN2nn7friends13GetFriendListEPiPNS_7account23NetworkServiceAccountIdEiiRKNS0_12FriendFilterE",
              ov_friends_list);
HOST_OVERRIDE("_ZN2nn7friends14AddPlayHistoryERKNS0_26PlayHistoryRegistrationKeyERKNS0_15InAppScreenNameES6_",
              ov_friends_ok);
HOST_OVERRIDE("_ZN2nn7friends14GetProfileListEPNS0_12AsyncContextEPNS0_7ProfileEPKNS_7account23NetworkServiceAccountIdEi",
              ov_friends_profiles);
HOST_OVERRIDE("_ZN2nn7friends16UpdateFriendInfoEPNS0_6FriendEPKNS_7account23NetworkServiceAccountIdEi",
              ov_friends_update);
HOST_OVERRIDE("_ZN2nn7friends25EnsureFriendListAvailableEPNS0_12AsyncContextE", ov_friends_result);
HOST_OVERRIDE("_ZNK2nn7friends6Friend15GetProfileImageEPmPvm", ov_friend_image);
HOST_OVERRIDE("_ZN2nn7friends29GetPlayHistoryRegistrationKeyEPNS0_26PlayHistoryRegistrationKeyEb", ov_friends_unavailable);
HOST_OVERRIDE("_ZN2nn7friends12AsyncContext7HasDoneEPb", ov_friends_done);
HOST_OVERRIDE("_ZNK2nn7friends12AsyncContext9GetResultEv", ov_friends_result);

HOST_OVERRIDE("_ZN2nn4bcat10InitializeEv", ov_bcat_initialize);
HOST_OVERRIDE("_ZN2nn4bcat25MountDeliveryCacheStorageEv", ov_bcat_mount);
HOST_OVERRIDE("_ZN2nn4bcat27UnmountDeliveryCacheStorageEv", ov_bcat_unmount);
HOST_OVERRIDE("_ZN2nn4bcat24RequestSyncDeliveryCacheEPNS0_21DeliveryCacheProgressEPKc", ov_bcat_sync);
HOST_OVERRIDE("_ZN2nn4bcat31EnumerateDeliveryCacheDirectoryEPiPNS0_13DirectoryNameEi", ov_bcat_enumerate);
HOST_OVERRIDE("_ZN2nn4bcat17DeliveryCacheFile4OpenEPKc", ov_bcat_file_open);
HOST_OVERRIDE("_ZN2nn4bcat17DeliveryCacheFile4ReadEPmlPvm", ov_bcat_file_read);
HOST_OVERRIDE("_ZN2nn4bcat17DeliveryCacheFile5CloseEv", ov_bcat_file_close);
HOST_OVERRIDE("_ZN2nn4bcat17DeliveryCacheFile7GetSizeEv", ov_bcat_size);
HOST_OVERRIDE("_ZN2nn4bcat22DeliveryCacheDirectory4OpenEPKc", ov_bcat_dir_open);
HOST_OVERRIDE("_ZN2nn4bcat22DeliveryCacheDirectory4ReadEPiPNS0_27DeliveryCacheDirectoryEntryEi", ov_bcat_dir_read);
HOST_OVERRIDE("_ZN2nn4bcat22DeliveryCacheDirectory5CloseEv", ov_bcat_dir_close);
HOST_OVERRIDE("_ZN2nn4bcat21DeliveryCacheProgress6UpdateEv", ov_bcat_void);
HOST_OVERRIDE("_ZNK2nn4bcat21DeliveryCacheProgress18GetWholeDownloadedEv", ov_bcat_downloaded);
HOST_OVERRIDE("_ZNK2nn4bcat21DeliveryCacheProgress9GetResultEv", ov_bcat_result);
HOST_OVERRIDE("_ZNK2nn4bcat21DeliveryCacheProgress9GetStatusEv", ov_bcat_status);

HOST_OVERRIDE("_ZN2nn3nsd24GetEnvironmentIdentifierEPNS0_21EnvironmentIdentifierE", ov_nsd_environment);
HOST_OVERRIDE("_ZN2nn3nsd9ResolveExEPNS0_4FqdnERKS1_", ov_nsd_resolve);

HOST_OVERRIDE("_ZN2nn3ngc15ProfanityFilter10InitializeEPvm", ov_ngc_ok);
HOST_OVERRIDE("_ZN2nn3ngc15ProfanityFilter8FinalizeEv", ov_ngc_ok);
HOST_OVERRIDE("_ZN2nn3ngc15ProfanityFilter15SkipAtSignCheckENS1_8SkipModeE", ov_ngc_void);
HOST_OVERRIDE("_ZN2nn3ngc15ProfanityFilter24MaskProfanityWordsInTextEPiPcj", ov_ngc_mask);

HOST_OVERRIDE("_ZN2nn2ec24ShowShopAddOnContentListEv", ov_ec_shop);
HOST_OVERRIDE("_ZN2nn3web13ShowLobbyPageEPNS0_20LobbyPageReturnValueERKNS0_16ShowLobbyPageArgE", ov_web_unavailable);
HOST_OVERRIDE("_ZN2nn5album10InitializeEv", ov_album_initialize);
HOST_OVERRIDE("_ZN2nn5album8FinalizeEv", ov_album_void);
HOST_OVERRIDE("_ZN2nn5album14SaveScreenshotEPKvmNS0_9ImageSizeENS0_16ImageOrientationENS0_17AlbumReportOptionE",
              ov_album_unavailable);
HOST_OVERRIDE("_ZN2nn5album22SaveAndShareScreenshotEPNS0_7ShareIdEPKvmNS0_9ImageSizeENS0_16ImageOrientationENS0_"
              "17AlbumReportOptionERKNS_7account3UidE", ov_album_unavailable);
HOST_OVERRIDE("_ZN2nn5album21GetSharePostedEntryIdEPcmRKNS0_7ShareIdE", ov_album_unavailable);
HOST_OVERRIDE("_ZN2nn5album25GetSharePostedServiceNameEPcmRKNS0_7ShareIdE", ov_album_unavailable);

HOST_OVERRIDE("_ZN2nn4pctl28IsFreeCommunicationAvailableEv", ov_pctl_true);
HOST_OVERRIDE("_ZN2nn4pctl25TryBeginFreeCommunicationEb", ov_pctl_true);
HOST_OVERRIDE("_ZN2nn4pctl20EndFreeCommunicationEv", ov_pctl_void);

HOST_OVERRIDE("_ZN2nn7account32IsNetworkServiceAccountAvailableEPbRKNS0_10UserHandleE", ov_nsa_available);
HOST_OVERRIDE("_ZN2nn7account36EnsureNetworkServiceAccountAvailableERKNS0_10UserHandleE", ov_nsa_ensure);
HOST_OVERRIDE("_ZN2nn7account26GetNetworkServiceAccountIdEPNS0_23NetworkServiceAccountIdERKNS0_10UserHandleE",
              ov_nsa_id);
HOST_OVERRIDE("_ZN2nn7account37LoadNetworkServiceAccountIdTokenCacheEPmPcmRKNS0_10UserHandleE", ov_nsa_load);
HOST_OVERRIDE("_ZN2nn7account44EnsureNetworkServiceAccountIdTokenCacheAsyncEPNS0_12AsyncContextERKNS0_10UserHandleE",
              ov_nsa_cache_async);
HOST_OBSERVER("_ZN2nn7account12AsyncContextC1Ev", obs_cache_release);
HOST_OBSERVER("_ZN2nn7account12AsyncContextD1Ev", obs_cache_release);
HOST_OBSERVER("_ZN2nn7account12AsyncContextaSEOS1_", obs_cache_move);
HOST_OBSERVER("_ZN2nn7account12AsyncContext7HasDoneEPb", obs_cache_done);
HOST_OBSERVER("_ZN2nn7account12AsyncContext9GetResultEv", obs_cache_result);
HOST_OBSERVER("_ZN2nn7account12AsyncContext6CancelEv", obs_cache_result);
HOST_OBSERVER("_ZN2nn7account12AsyncContext14GetSystemEventEPNS_2os11SystemEventE", obs_cache_event);
HOST_OVERRIDE("_ZN2nn7account29LoadCachedNintendoAccountInfoEPNS0_25CachedNintendoAccountInfoERKNS0_10UserHandleEPvm",
              ov_nsa_cached_info);

HOST_OVERRIDE("_ZN2nn4time26StandardNetworkSystemClock20IsAccuracySufficientEv", ov_time_accuracy);

HOST_OVERRIDE("_ZN2nn6crypto36GenerateCryptographicallyRandomBytesEPvm", ov_random_bytes);
