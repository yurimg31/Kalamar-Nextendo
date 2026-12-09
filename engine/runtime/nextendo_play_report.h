#ifndef KALAMAR_NEXTENDO_PLAY_REPORT_H
#define KALAMAR_NEXTENDO_PLAY_REPORT_H

#include <stdint.h>
#include <stdio.h>
#include <string.h>

// Read the SDK's MessagePack buffer without retaining unrelated fields or identifiers.
typedef struct { const uint8_t *p, *end; } ReportCursor;
typedef struct { const uint8_t *text; uint32_t size, children; uint64_t number; int is_uint; } ReportValue;
typedef struct {
    char mode[64], result[64], players[24], elapsed[24];
    char error_level[64], common_error[64], application_error[24], section_seconds[24];
} SessionReport;

static int report_uint(ReportCursor *c, unsigned bytes, uint64_t *out) {
    if ((size_t)(c->end - c->p) < bytes) return 0;
    *out = 0;
    for (unsigned i = 0; i < bytes; i++) *out = (*out << 8) | *c->p++;
    return 1;
}

static int report_value(ReportCursor *c, ReportValue *v) {
    if (c->p == c->end) return 0;
    unsigned tag = *c->p++;
    uint64_t len = 0;
    *v = (ReportValue){0};
    if (tag <= 0x7f) { v->is_uint = 1; v->number = tag; return 1; }
    if (tag >= 0xe0 || tag == 0xc0 || tag == 0xc2 || tag == 0xc3) return 1;
    if (tag == 0xc1) return 0;
    if (tag < 0x90) v->children = (tag & 15) * 2;
    else if (tag < 0xa0) v->children = tag & 15;
    else if (tag < 0xc0) { len = tag & 31; v->text = c->p; }
    else if (tag >= 0xcc && tag <= 0xd3) {
        unsigned bytes = 1u << ((tag - 0xcc) & 3);
        if (!report_uint(c, bytes, &v->number)) return 0;
        v->is_uint = tag <= 0xcf || (v->number >> (8 * bytes - 1)) == 0;
    } else if (tag == 0xca || tag == 0xcb) len = tag == 0xca ? 4 : 8;
    else if (tag >= 0xd4 && tag <= 0xd8) len = 1 + (1u << (tag - 0xd4));
    else if (tag >= 0xdc) {
        if (!report_uint(c, tag & 1 ? 4 : 2, &len)) return 0;
        if (tag >= 0xde) len *= 2;
        if (len > (uint64_t)(c->end - c->p)) return 0;
        v->children = (uint32_t)len;
        return 1;
    } else {
        unsigned base = tag >= 0xd9 ? 0xd9 : tag >= 0xc7 ? 0xc7 : 0xc4;
        if (!report_uint(c, 1u << (tag - base), &len)) return 0;
        if (base == 0xd9) v->text = c->p;
        if (base == 0xc7) len++; // extension type byte
    }
    if (len > (uint64_t)(c->end - c->p)) return 0;
    v->size = (uint32_t)len;
    c->p += len;
    return 1;
}

static int report_key(ReportValue v, const char *key) {
    return v.text && strlen(key) == v.size && !memcmp(v.text, key, v.size);
}

static void report_label(ReportValue v, char *out, size_t cap) {
    if (!v.text || !v.size || v.size >= cap) return;
    for (uint32_t i = 0; i < v.size; i++) {
        unsigned ch = v.text[i];
        if (ch < ' ' || ch > '~') return;
    }
    memcpy(out, v.text, v.size);
    out[v.size] = 0;
}

// 1 = CreateSession, 0 = another operation, -1 = malformed or incomplete report.
static int read_session_report(const uint8_t *data, size_t size, int network_error, SessionReport *out) {
    if (!size || size > 65536) return -1;
    if ((data[0] & 0xf0) != 0x80 && data[0] != 0xde && data[0] != 0xdf) return -1;
    ReportCursor c = {data, data + size};
    ReportValue map, key, value;
    if (!report_value(&c, &map)) return -1;
    *out = (SessionReport){"?", "?", "?", "?", "?", "?", "?", "?"};
    int create = -1;
    for (uint32_t i = 0; i < map.children; i += 2) {
        if (!report_value(&c, &key) || !key.text || !report_value(&c, &value)) return -1;
        if (report_key(key, "ApiType")) create = report_key(value, "CreateSession");
        else if (report_key(key, "Mode")) report_label(value, out->mode, sizeof out->mode);
        else if (report_key(key, "Result")) report_label(value, out->result, sizeof out->result);
        else if (report_key(key, "LocalPlayerNum") && value.is_uint)
            snprintf(out->players, sizeof out->players, "%llu", (unsigned long long)value.number);
        else if (report_key(key, "ElapsedTime_msec") && value.is_uint)
            snprintf(out->elapsed, sizeof out->elapsed, "%llu", (unsigned long long)value.number);
        else if (report_key(key, "ApplicationErrorId") && value.is_uint)
            snprintf(out->application_error, sizeof out->application_error, "%llu", (unsigned long long)value.number);
        else if (report_key(key, "SectionTime_sec") && value.is_uint)
            snprintf(out->section_seconds, sizeof out->section_seconds, "%llu", (unsigned long long)value.number);
        else if (report_key(key, "ErrorLevel")) report_label(value, out->error_level, sizeof out->error_level);
        else if (report_key(key, "CommonError")) report_label(value, out->common_error, sizeof out->common_error);
        // Containers are skipped iteratively; every element consumes at least one byte.
        uint64_t left = value.children;
        while (left) {
            if (!report_value(&c, &value)) return -1;
            left = left - 1 + value.children;
            if (left > (uint64_t)(c.end - c.p)) return -1;
        }
    }
    if (c.p != c.end) return -1;
    return network_error ? 1 : create;
}
#endif
