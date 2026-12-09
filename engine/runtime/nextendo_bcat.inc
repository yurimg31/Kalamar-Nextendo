// Included by ov_offline.c. The launch pipe supplies immutable files. Guest names
// are looked up in this table and never interpreted as host filesystem paths.
typedef struct {
    char dir[32], name[32];
    uint8_t digest[16];
    uint32_t size;
    uint8_t *data;
} BcatFile;
typedef struct { char name[32]; int64_t size; uint8_t digest[16]; } BcatDirEntry;
_Static_assert(sizeof(BcatDirEntry) == 0x38, "BCAT directory entry ABI");
static BcatFile bcat_files[64];
static int bcat_count, bcat_mounted;
static PlatMutex bcat_lock = PLAT_MUTEX_INIT;
enum { BC_FILE = 1, BC_DIR, BC_SYNC };
typedef struct { uint64_t key; int kind, index, cursor; } BcatHandle;
static BcatHandle bcat_handles[128];

static int bcat_read_snapshot(void) {
    const uint32_t max_file_data = 16u * 1024u * 1024u;
    int count = fgetc(stdin);
    uint32_t total = 0;
    if (count < 1 || count > 64) return 0;
    for (int i = 0; i < count; ++i) {
        BcatFile *f = &bcat_files[i];
        if (fread(f->dir, 1, 32, stdin) != 32 || fread(f->name, 1, 32, stdin) != 32 ||
            !f->dir[0] || !f->name[0] || f->dir[31] || f->name[31] ||
            fread(f->digest, 1, 16, stdin) != 16 || fread(&f->size, 4, 1, stdin) != 1 ||
            f->size > max_file_data - total) return 0;
        total += f->size;
        f->data = malloc(f->size ? f->size : 1);
        if (!f->data || fread(f->data, 1, f->size, stdin) != f->size) return 0;
    }
    bcat_count = count;
    rt_log("nextendo: BCAT snapshot loaded (%d files)", count);
    return 1;
}

static const char *bcat_path(const char *p) {
    if (!p) return "";
    if (!strncmp(p, "bcat:/", 6)) p += 6;
    return *p == '/' ? p + 1 : p;
}
static int bcat_lookup(const char *p, int kind) {
    for (int i = 0; i < bcat_count; ++i) {
        const BcatFile *f = &bcat_files[i];
        size_t n = strlen(f->dir);
        if (kind == BC_DIR && !strcmp(p, f->dir)) return i;
        if (kind == BC_FILE && !strncmp(p, f->dir, n) && p[n] == '/' && !strcmp(p+n+1, f->name)) return i;
    }
    return -1;
}
static BcatHandle *bcat_handle(uint64_t key, int kind) {
    for (int i = 0; i < 128; ++i)
        if (bcat_handles[i].key == key && bcat_handles[i].kind == kind) return &bcat_handles[i];
    return NULL;
}
static void bcat_open(Cpu *c, int kind) {
    uint64_t key = arg_x(c, 0);
    const char *p = bcat_path(arg_p(c, 1));
    plat_mutex_lock(&bcat_lock);
    int index = bcat_lookup(p, kind == BC_SYNC ? BC_DIR : kind);
    int present = kind == BC_SYNC ? bcat_count && (!*p || index >= 0) : bcat_mounted && index >= 0;
    BcatHandle *h = bcat_handle(key, kind);
    if (h) memset(h, 0, sizeof *h);
    h = key && present ? bcat_handle(0, 0) : NULL;
    if (h) *h = (BcatHandle){ key, kind, index, 0 };
    plat_mutex_unlock(&bcat_lock);
    if (bcat_count) rt_log("nextendo: BCAT %s %.70s -> %s",
        kind == BC_DIR ? "directory" : kind == BC_FILE ? "file" : "sync", p, h ? "ok" : "unavailable");
    ret_x(c, h ? 0 : R_BCAT_UNAVAILABLE);
}
static void ov_bcat_sync(Cpu *c) { bcat_open(c, BC_SYNC); }
static void ov_bcat_file_open(Cpu *c) { bcat_open(c, BC_FILE); }
static void ov_bcat_dir_open(Cpu *c) { bcat_open(c, BC_DIR); }
static void ov_bcat_close(Cpu *c, int kind) {
    plat_mutex_lock(&bcat_lock);
    BcatHandle *h = bcat_handle(arg_x(c, 0), kind);
    if (h) memset(h, 0, sizeof *h);
    plat_mutex_unlock(&bcat_lock);
}
static void ov_bcat_file_close(Cpu *c) { ov_bcat_close(c, BC_FILE); }
static void ov_bcat_dir_close(Cpu *c) { ov_bcat_close(c, BC_DIR); }
static void ov_bcat_mount(Cpu *c) {
    plat_mutex_lock(&bcat_lock);
    bcat_mounted = bcat_count > 0;
    plat_mutex_unlock(&bcat_lock);
    if (bcat_count) rt_log("nextendo: BCAT mounted");
    ret_x(c, bcat_count ? 0 : R_BCAT_UNAVAILABLE);
}
static void ov_bcat_unmount(Cpu *c) {
    (void)c;
    plat_mutex_lock(&bcat_lock);
    bcat_mounted = 0;
    for (int i = 0; i < 128; ++i)
        if (bcat_handles[i].kind != BC_SYNC) memset(&bcat_handles[i], 0, sizeof bcat_handles[i]);
    plat_mutex_unlock(&bcat_lock);
}
static void ov_bcat_enumerate(Cpu *c) {
    int32_t *count = arg_p(c, 0), cap = (int32_t)arg_x(c, 2);
    char (*out)[32] = arg_p(c, 1);
    plat_mutex_lock(&bcat_lock);
    int ok = bcat_mounted && count && cap >= 0 && (out || !cap);
    if (ok) {
        *count = 0;
        for (int i = 0; i < bcat_count && *count < cap; ++i)
            if (bcat_lookup(bcat_files[i].dir, BC_DIR) == i)
                memcpy(out[(*count)++], bcat_files[i].dir, 32);
    }
    plat_mutex_unlock(&bcat_lock);
    ret_x(c, ok ? 0 : R_BCAT_UNAVAILABLE);
}
static void ov_bcat_dir_read(Cpu *c) {
    int32_t *count = arg_p(c, 1), cap = (int32_t)arg_x(c, 3);
    BcatDirEntry *out = arg_p(c, 2);
    plat_mutex_lock(&bcat_lock);
    BcatHandle *h = bcat_handle(arg_x(c, 0), BC_DIR);
    int ok = h && count && cap >= 0 && (out || !cap);
    if (ok) {
        *count = 0;
        while (h->cursor < bcat_count && *count < cap) {
            const BcatFile *f = &bcat_files[h->cursor++];
            if (strcmp(bcat_files[h->index].dir, f->dir)) continue;
            BcatDirEntry *e = &out[(*count)++];
            memcpy(e->name, f->name, 32);
            e->size = f->size;
            memcpy(e->digest, f->digest, 16);
        }
    }
    plat_mutex_unlock(&bcat_lock);
    ret_x(c, ok ? 0 : R_BCAT_UNAVAILABLE);
}
static void ov_bcat_file_read(Cpu *c) {
    uint64_t *count = arg_p(c, 1), off = arg_x(c, 2), size = arg_x(c, 4);
    void *out = arg_p(c, 3);
    plat_mutex_lock(&bcat_lock);
    BcatHandle *h = bcat_handle(arg_x(c, 0), BC_FILE);
    int ok = h && count && (out || !size) && off <= INT64_MAX;
    if (ok) {
        const BcatFile *f = &bcat_files[h->index];
        uint64_t available = off < f->size ? f->size - off : 0;
        *count = size < available ? size : available;
        if (*count) memcpy(out, f->data + off, (size_t)*count);
    }
    plat_mutex_unlock(&bcat_lock);
    ret_x(c, ok ? 0 : R_BCAT_UNAVAILABLE);
}
static void ov_bcat_size(Cpu *c) {
    plat_mutex_lock(&bcat_lock);
    BcatHandle *h = bcat_handle(arg_x(c, 0), BC_FILE);
    uint64_t size = h ? bcat_files[h->index].size : 0;
    plat_mutex_unlock(&bcat_lock);
    ret_x(c, size);
}
static void ov_bcat_progress(Cpu *c, int size_requested) {
    uint64_t size = 0;
    plat_mutex_lock(&bcat_lock);
    BcatHandle *h = bcat_handle(arg_x(c, 0), BC_SYNC);
    if (h && size_requested) {
        for (int i = 0; i < bcat_count; ++i)
            if (h->index < 0 || !strcmp(bcat_files[i].dir, bcat_files[h->index].dir)) size += bcat_files[i].size;
    }
    plat_mutex_unlock(&bcat_lock);
    ret_x(c, size_requested ? size : h ? 0 : R_BCAT_UNAVAILABLE);
}
static void ov_bcat_result(Cpu *c) { ov_bcat_progress(c, 0); }
static void ov_bcat_downloaded(Cpu *c) { ov_bcat_progress(c, 1); }
