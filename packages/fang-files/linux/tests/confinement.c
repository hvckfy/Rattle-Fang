#define _GNU_SOURCE
#ifdef NDEBUG
#undef NDEBUG
#endif
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/openat2.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

/* All knobs belong exclusively to this single-threaded test process. */
static int fail_lookup, fail_write, fail_seal, replace_before_read, data_opens;
static int substitute_file, resize_fd = -1;
static int fail_reopen, replace_relative, lookups;

static long checked_lookup(long nr, int dir, const char *path, struct open_how *how, size_t size) {
    assert(nr == SYS_openat2 && size == sizeof(*how));
    if (dir != AT_FDCWD) {
        assert(how->resolve == (RESOLVE_BENEATH | RESOLVE_NO_XDEV |
                                RESOLVE_NO_MAGICLINKS | RESOLVE_NO_SYMLINKS));
        assert((how->flags & O_PATH) != 0 || (how->flags & O_TMPFILE) == O_TMPFILE);
        assert(how->flags & O_CLOEXEC);
    }
    ++lookups;
    if (fail_lookup) { errno = fail_lookup; return -1; }
    return syscall(nr, dir, path, how, size);
}

static int counted_open(int dir, const char *name, int flags) {
    data_opens++;
    if (fail_reopen) { errno = ENOENT; return -1; }
    if (replace_relative) {
        assert(rename("store/site/assets/page.txt", "store/saved-page") == 0);
        assert(symlink("../../../other", "store/site/assets/page.txt") == 0);
        replace_relative = 0;
    }
    if (replace_before_read) {
        /* Swap the directory entry after the first fstat and before data open. */
        assert(rename("store/object-1", "store/saved") == 0);
        assert(symlink("../other", "store/object-1") == 0);
        replace_before_read = 0;
    }
    if (substitute_file) {
        /* Simulate a bad reopen. The second file passes every check except inode. */
        substitute_file = 0;
        return open("store/object-7", flags);
    }
    if (resize_fd >= 0) {
        /* Deliberately keep a writer across sealing to exercise size revalidation. */
        assert(ftruncate(resize_fd, 2) == 0);
        resize_fd = -1;
    }
    return openat(dir, name, flags);
}

static ssize_t checked_write(int fd, const void *bytes, size_t n) {
    if (fail_write) { errno = ENOSPC; return -1; }
    return write(fd, bytes, n);
}

static int checked_sync(int fd) {
    if (fail_seal) { errno = EIO; return -1; }
    return fsync(fd);
}

#define syscall checked_lookup
#define openat counted_open
#define write checked_write
#define fsync checked_sync
#include "shim.c"
#undef syscall
#undef openat
#undef write
#undef fsync

static int descriptors(void) {
    DIR *dir = opendir("/proc/self/fd");
    assert(dir);
    int count = 0;
    while (readdir(dir)) ++count;
    assert(closedir(dir) == 0);
    return count;
}

static int snapshot(int root, uint64_t id) {
    uint64_t size = 0;
    int fd = fang_files_snapshot(root, id, &size);
    if (fd >= 0) assert(size == 3);
    return fd;
}

static int draft(int root, const char *bytes) {
    int fd = fang_files_create(root);
    assert(fd >= 0);
    assert(fang_files_write(fd, (const uint8_t *)bytes, 3) == 3);
    assert(fang_files_seal(fd) == 0);
    return fd;
}

static void expect(int fd, const char *expected) {
    uint8_t out[4] = {0};
    assert(fd >= 0 && fang_files_read(fd, 0, out, sizeof(out)) == 3);
    assert(memcmp(out, expected, 3) == 0);
    fang_files_close(fd);
}

static int relative(int root, const char *name, uint64_t expected) {
    uint64_t size = 0, inode = 0, device = 0;
    int fd = fang_files_open_relative(root, (const uint8_t *)name, strlen(name),
                                      &size, &inode, &device);
    struct stat s;
    assert(fd >= 0 && fd != root && fstat(fd, &s) == 0);
    assert(size == expected && inode == (uint64_t)s.st_ino && device == (uint64_t)s.st_dev);
    int flags = fcntl(fd, F_GETFL);
    assert(flags >= 0 && fcntl(fd, F_GETFD) == FD_CLOEXEC);
    if (size == UINT64_MAX) {
        assert(S_ISDIR(s.st_mode) && (flags & O_PATH));
    } else {
        assert(S_ISREG(s.st_mode) && !(flags & O_PATH));
        assert((flags & O_ACCMODE) == O_RDONLY && size == (uint64_t)s.st_size);
    }
    return fd;
}

static void reject_bytes(int root, const uint8_t *path, size_t length, int expected) {
    int before = descriptors();
    uint64_t size = 11, inode = 12, device = 13;
    assert(fang_files_open_relative(root, path, length, &size, &inode, &device) == expected);
    assert(size == 11 && inode == 12 && device == 13 && descriptors() == before);
}

static void reject(int root, const char *name, int expected) {
    reject_bytes(root, (const uint8_t *)name, strlen(name), expected);
}

static void path_limits(int root) {
    const char *bad[] = {
        "/", "/absolute", "a/", "a//b", ".", "..", ".env", "a/.", "a/..", "a/.x",
        "a\\b", "a%2fb", "a%b", "a\tb", "a\nb", "a\177b"
    };
    int before = lookups;
    for (size_t i = 0; i < sizeof(bad) / sizeof(*bad); ++i) reject(root, bad[i], -1);
    reject_bytes(root, NULL, 1, -1);
    reject_bytes(root, (const uint8_t *)"a\0b", 3, -1);
    uint8_t long_part[256];
    memset(long_part, 'a', sizeof(long_part));
    reject_bytes(root, long_part, sizeof(long_part), -1);
    assert(lookups == before);

    char full[sizeof("store/") + 2049] = "store/";
    char *name = full + strlen(full);
    size_t used = 0;
    for (int level = 0; level < 8; ++level) {
        size_t count = level == 7 ? 254 : 255;
        memset(name + used, 'a', count);
        used += count;
        name[used] = '\0';
        assert(mkdir(full, 0700) == 0);
        name[used++] = '/';
    }
    name[used++] = 'x';
    name[used] = '\0';
    assert(used == 2048);
    int file = open(full, O_WRONLY | O_CLOEXEC | O_CREAT | O_EXCL, 0400);
    assert(file >= 0 && write(file, "max", 3) == 3 && close(file) == 0);
    expect(relative(root, name, 3), "max");
    name[used++] = 'y';
    name[used] = '\0';
    before = lookups;
    reject(root, name, -1);
    assert(lookups == before);
}

static void relative_tree(int root) {
    int before = descriptors(), reads = data_opens;
    uint64_t size = 1, inode = 2, device = 3;
    assert(fang_files_open_relative(root, NULL, 0, NULL, &inode, &device) == -1);
    assert(fang_files_open_relative(root, NULL, 0, &size, NULL, &device) == -1);
    assert(fang_files_open_relative(root, NULL, 0, &size, &inode, NULL) == -1);
    assert(fang_files_open_relative(root, NULL, 0, &size, &size, &device) == -1);
    assert(size == 1 && inode == 2 && device == 3);
    int copy = relative(root, "", UINT64_MAX);
    struct stat original, duplicate;
    assert(fstat(root, &original) == 0 && fstat(copy, &duplicate) == 0);
    assert(original.st_ino == duplicate.st_ino && original.st_dev == duplicate.st_dev);
    fang_files_close(copy);
    assert(descriptors() == before);

    assert(mkdir("store/site", 0700) == 0);
    assert(mkdir("store/site/assets", 0700) == 0);
    int file = open("store/site/assets/page.txt", O_WRONLY | O_CLOEXEC | O_CREAT | O_EXCL, 0400);
    assert(file >= 0 && write(file, "old", 3) == 3 && close(file) == 0);
    const char *page = "site/assets/page.txt";
    reject(root, "absent/child", -2);
    reject(root, "site/assets/absent", -2);
    reject(root, "site/assets/page.txt/child", -1);
    assert(symlink("assets", "store/site/link") == 0);
    reject(root, "site/link/page.txt", -1);
    assert(symlink("absent", "store/site/dangling") == 0);
    reject(root, "site/dangling", -1);
    assert(link("store/site/assets/page.txt", "alias-page") == 0);
    reject(root, page, -1);
    assert(unlink("alias-page") == 0);
    assert(mkfifo("store/site/pipe", 0400) == 0);
    reject(root, "site/pipe", -1);
    assert(chmod("store/site", 0750) == 0);
    reject(root, "site", -1);
    reject(root, page, -1);
    reject(root, "site/missing", -1);
    assert(chmod("store/site", 0700) == 0);
    assert(chmod("store/site/assets/page.txt", 0600) == 0);
    reject(root, page, -1);
    assert(chmod("store/site/assets/page.txt", 0400) == 0);
    for (int i = 0; i < 2; ++i) {
        fail_lookup = i ? EXDEV : ENOSYS;
        reject(root, page, -1);
        reject(root, "site", -1);
    }
    fail_lookup = 0;
    assert(data_opens == reads);

    /* A missing procfs entry is an infrastructure error, never a miss. */
    fail_reopen = 1;
    reject(root, page, -1);
    fail_reopen = 0;
    int directory = relative(root, "site/assets", UINT64_MAX);
    assert(rename("store/site/assets", "store/site/saved") == 0);
    assert(mkdir("store/site/assets", 0700) == 0);
    reject(root, page, -2);
    expect(relative(directory, "page.txt", 3), "old");
    fang_files_close(directory);
    assert(rmdir("store/site/assets") == 0);
    assert(rename("store/site/saved", "store/site/assets") == 0);

    replace_relative = 1;
    int pinned = relative(root, page, 3);
    assert(!replace_relative);
    reject(root, page, -1);
    assert(unlink("store/saved-page") == 0);
    assert(unlink("store/site/assets/page.txt") == 0);
    file = open("store/site/assets/page.txt", O_WRONLY | O_CLOEXEC | O_CREAT | O_EXCL, 0400);
    assert(file >= 0 && write(file, "new", 3) == 3 && close(file) == 0);
    expect(pinned, "old");
    expect(relative(root, page, 3), "new");
    path_limits(root);
    assert(descriptors() == before);
}

int main(void) {
    char dir[PATH_MAX];
    const char *temp = getenv("TEST_TMPDIR");
    assert(temp && chdir(temp) == 0 && mkdir("store", 0700) == 0);
    assert(realpath("store", dir));
    int before = descriptors();
    fail_lookup = ENOSYS;
    assert(fang_files_root((uint8_t *)dir, strlen(dir)) < 0);
    fail_lookup = 0;
    int root = fang_files_root((uint8_t *)dir, strlen(dir));
    assert(root >= 0 && snapshot(root, 1) < 0 && snapshot(root, 0) < 0);
    int other = open("other", O_WRONLY | O_CLOEXEC | O_CREAT | O_EXCL, 0400);
    assert(other >= 0 && write(other, "bad", 3) == 3 && close(other) == 0);
    assert(symlink("../other", "store/object-2") == 0);
    assert(mkfifo("store/object-3", 0400) == 0);
    assert(link("other", "store/object-4") == 0);
    assert(mkdir("store/object-5", 0700) == 0);
    int mutable = open("store/object-6", O_CREAT | O_EXCL | O_WRONLY, 0600);
    assert(mutable >= 0 && close(mutable) == 0);
    for (int id = 2; id <= 6; id++) assert(snapshot(root, id) < 0);
    assert(data_opens == 0);

    int first = draft(root, "one");
    assert(fang_files_publish(root, first, 1) == 0);
    fang_files_close(first);
    uint64_t unchanged = UINT64_MAX;
    int stable = descriptors();
    for (int i = 0; i < 2; ++i) {
        fail_lookup = i ? EXDEV : ENOSYS;
        assert(fang_files_snapshot(root, 1, &unchanged) < 0 && fang_files_create(root) < 0);
        assert(unchanged == UINT64_MAX && data_opens == 0 && descriptors() == stable);
    }
    fail_lookup = 0;
    int second = draft(root, "two");
    /* A retained descriptor must not bypass a change of publication policy. */
    assert(chmod("store", 0750) == 0);
    assert(fang_files_snapshot(root, 1, &unchanged) < 0 && fang_files_create(root) < 0);
    assert(fang_files_publish(root, second, 7) < 0);
    assert(unchanged == UINT64_MAX && data_opens == 0 && descriptors() == stable + 1);
    assert(chmod("store", 0700) == 0);
    assert(fang_files_publish(root, second, 1) < 0);
    assert(fang_files_publish(root, second, 2) < 0);
    assert(fang_files_publish(root, second, 3) < 0);
    fang_files_close(second);
    int pinned = snapshot(root, 1);
    assert(pinned >= 0 && link("store/object-1", "alias") == 0);
    uint8_t unread[3] = {1, 2, 3};
    assert(fang_files_read(pinned, 0, unread, sizeof(unread)) < 0);
    assert(unread[0] == 1 && unread[1] == 2 && unread[2] == 3);
    assert(unlink("alias") == 0);
    expect(pinned, "one");
    assert(descriptors() == stable);

    int writer = draft(root, "two");
    assert(fang_files_publish(root, writer, 7) == 0);
    int admitted = descriptors();
    uint64_t size = UINT64_MAX;
    substitute_file = 1;
    assert(fang_files_snapshot(root, 1, &size) < 0);
    assert(!substitute_file && size == UINT64_MAX && descriptors() == admitted);
    substitute_file = 1;
    reject(root, "object-1", -1);
    assert(!substitute_file);
    resize_fd = writer;
    assert(fang_files_snapshot(root, 7, &size) < 0);
    assert(resize_fd == -1 && size == UINT64_MAX && descriptors() == admitted);
    fang_files_close(writer);
    int resized = fang_files_snapshot(root, 7, &size);
    assert(resized >= 0 && size == 2);
    uint8_t bytes[3];
    assert(fang_files_read(resized, 0, bytes, sizeof(bytes)) == 2);
    assert(memcmp(bytes, "tw", 2) == 0);
    fang_files_close(resized);

    replace_before_read = 1;
    int held = snapshot(root, 1);
    assert(!replace_before_read && snapshot(root, 1) < 0);
    assert(unlink("store/saved") == 0);
    /* A new regular entry with a different size cannot change an admitted read. */
    assert(unlink("store/object-1") == 0);
    assert(rename("store/object-7", "store/object-1") == 0);
    expect(held, "one");
    assert(unlink("store/object-1") == 0);

    int failed = fang_files_create(root);
    assert(failed >= 0);
    fail_write = 1;
    assert(fang_files_write(failed, (const uint8_t *)"bad", 3) < 0);
    fail_write = 0;
    fang_files_close(failed);
    failed = fang_files_create(root);
    assert(failed >= 0);
    fail_seal = 1;
    assert(fang_files_seal(failed) < 0);
    fail_seal = 0;
    fang_files_close(failed);
    assert(snapshot(root, 1) < 0);

    relative_tree(root);
    /* Replacing the configured directory name cannot retarget the root fd. */
    assert(rename("store", "old") == 0 && symlink("old", "store") == 0);
    assert(fang_files_root((uint8_t *)dir, strlen(dir)) < 0);
    assert(unlink("store") == 0 && mkdir("store", 0700) == 0);
    expect(relative(root, "site/assets/page.txt", 3), "new");
    int fresh = draft(root, "new");
    assert(fang_files_publish(root, fresh, 1) == 0);
    fang_files_close(fresh);
    assert(access("store/object-1", F_OK) < 0 && access("old/object-1", F_OK) == 0);
    expect(snapshot(root, 1), "new");
    fang_files_close(root);
    assert(descriptors() == before);
    return 0;
}
