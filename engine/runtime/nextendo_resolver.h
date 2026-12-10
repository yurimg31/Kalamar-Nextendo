#ifndef KALAMAR_NEXTENDO_RESOLVER_H
#define KALAMAR_NEXTENDO_RESOLVER_H

#include <stdint.h>
#include <stdio.h>
#include <string.h>

// nn::socket::AddrInfo and the C resolver expose the same 48-byte record
// but place the sockaddr and optional canonical name in opposite slots.
static inline void nx_addrinfo_pointers(uint64_t *slot24, uint64_t *slot32, int sdk_layout,
                                        uintptr_t address, uintptr_t name) {
    *slot24 = sdk_layout ? address : name;
    *slot32 = sdk_layout ? name : address;
}

// The production NSD environment reported by the runtime is lp1. Only input
// preceding the first NUL in the guest's fixed-size Fqdn is part of the name.
static int nx_expand_fqdn(const char *in, char out[256]) {
    size_t used = 0;
    if (!in) return 0;
    for (size_t i = 0; i < 256; i++) {
        if (!in[i]) {
            out[used] = 0;
            return 1;
        }
        if (in[i] == '%') {
            if (used + 3 >= 256) return 0;
            memcpy(out + used, "lp1", 3);
            used += 3;
        } else {
            if (used + 1 >= 256) return 0;
            out[used++] = in[i];
        }
    }
    return 0;
}

static int nx_ipv4_literal(const char *name, uint8_t address[4]) {
    unsigned ip[4];
    char extra, canonical[16];
    if (strnlen(name, 16) >= 16 ||
        sscanf(name, "%3u.%3u.%3u.%3u%c", &ip[0], &ip[1], &ip[2], &ip[3], &extra) != 4 ||
        ip[0] > 255 || ip[1] > 255 || ip[2] > 255 || ip[3] > 255) return 0;
    snprintf(canonical, sizeof canonical, "%u.%u.%u.%u", ip[0], ip[1], ip[2], ip[3]);
    if (strcmp(name, canonical)) return 0;
    for (int i = 0; i < 4; i++) address[i] = (uint8_t)ip[i];
    return 1;
}

// Recognize a single PIA service label from the title's "%s.%%.p.srv.nintendo.net"
// template. These general services use the provider route, unlike NAT-specific hosts.
static int nx_pia_name(const char *name) {
    const char *dot = strchr(name, '.');
    if (!dot || dot == name || dot - name > 63 || strcmp(dot, ".lp1.p.srv.nintendo.net")) return 0;
    size_t n = (size_t)(dot - name);
    return name[0] != '-' && name[n - 1] != '-' &&
           strspn(name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-") == n;
}

// Port zero is meaningful for a name-only result. A negative return means
// that no local answer applies; callers must not perform arbitrary host DNS.
static int nx_resolve_endpoint(const char *name, const char *service, const char *tenant,
                               const uint8_t provider[4], uint8_t address[4]) {
    if (!tenant[0] || !name || !name[0]) return -1;
    int name_only = !service || !service[0];
    if (!strcmp(name, tenant) && (name_only || !strcmp(service, "443"))) {
        memcpy(address, provider, 4);
        return name_only ? 0 : 443;
    }
    if (name_only && nx_pia_name(name)) {
        memcpy(address, provider, 4);
        return 0;
    }
    if (nx_ipv4_literal(name, address)) {
        if (name_only) return 0;
        if (!strcmp(service, "7575")) return 7575;
        if (!strcmp(service, "3478")) return 3478;
    }
    return -1;
}
#endif
