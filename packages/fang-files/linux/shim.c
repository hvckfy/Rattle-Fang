#define _GNU_SOURCE
#include "shim.h"

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <linux/magic.h>
#include <linux/openat2.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/vfs.h>
#include <unistd.h>

/* No compatibility path when openat2 or any required resolution flag fails. */
#define UNDER_ROOT (RESOLVE_BENEATH | RESOLVE_NO_XDEV | RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS)
#define MAX_CHUNK 1048576u
#define NAME_BYTES 32
#define RELATIVE_BYTES 2048u
#define COMPONENT_BYTES 255u

static int lookup(int dir, const char *path, uint64_t flags, uint64_t mode, uint64_t resolve) {
    struct open_how how = { .flags = flags | O_CLOEXEC, .mode = mode, .resolve = resolve };
    return (int)syscall(SYS_openat2, dir, path, &how, sizeof(how));
}

static int object_name(char *name, uint64_t id) {
    if (id == 0) return -1;
    int n = snprintf(name, NAME_BYTES, "object-%" PRIu64, id);
    return n > 0 && n < NAME_BYTES ? 0 : -1;
}

static int private_mode(const struct stat *s) {
    return S_ISDIR(s->st_mode) && s->st_uid == geteuid() && (s->st_mode & 07777) == 0700;
}

static int private_directory(int dir) {
    struct stat s;
    return fstat(dir, &s) == 0 && private_mode(&s);
}

int32_t fang_files_root(const uint8_t *path, size_t length) {
    char terminated[4096];
    if (!path || length < 2 || length >= sizeof(terminated) ||
        path[0] != '/' || memchr(path, 0, length)) return -1;
    memcpy(terminated, path, length);
    terminated[length] = 0;
    /* The operator selects the initial mount. Descendant crossings are forbidden. */
    int dir = lookup(AT_FDCWD, terminated, O_PATH | O_DIRECTORY, 0,
                     RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS);
    if (dir < 0) return -1;
    if (private_directory(dir)) return dir;
    close(dir);
    return -1;
}

/* Linux exposes the pinned open file description through trusted procfs.
 * Neither reopen nor publication evaluates the original object name again.
 * Process fd ownership and an authentic, stable procfs are prerequisites. */
static int proc_reference(int fd, char *name) {
    int n = snprintf(name, NAME_BYTES, "%d", fd);
    if (fd < 0 || n <= 0 || n >= NAME_BYTES) return -1;
    int dir = open("/proc/self/fd", O_PATH | O_DIRECTORY | O_CLOEXEC);
    if (dir < 0) return -1;
    struct statfs fs;
    if (fstatfs(dir, &fs) == 0 && fs.f_type == PROC_SUPER_MAGIC) return dir;
    close(dir);
    return -1;
}

static int published(const struct stat *s) {
    return S_ISREG(s->st_mode) && (s->st_mode & 07777) == 0400 &&
        s->st_uid == geteuid() && s->st_nlink == 1 && s->st_size >= 0;
}

/* Takes ownership of path. Only an accepted directory keeps the O_PATH fd.
 * Reopen regular files through the same pinned object in both read APIs. */
static int open_selected(int path, int allow_directory, struct stat *selected) {
    char ref[NAME_BYTES];
    struct stat before = {0}, after;
    int file = -1;
    /* O_PATH performs no device open or FIFO read. Reject before data access. */
    if (fstat(path, &before) != 0) {
        close(path);
        return -1;
    }
    if (allow_directory && private_mode(&before)) {
        *selected = before;
        return path;
    }
    if (published(&before)) {
        int proc = proc_reference(path, ref);
        if (proc >= 0) {
            file = openat(proc, ref, O_RDONLY | O_CLOEXEC | O_NOCTTY | O_NONBLOCK);
            close(proc);
        }
    }
    close(path);
    if (file < 0) return -1;
    if (fstat(file, &after) != 0 || !published(&after) || after.st_dev != before.st_dev ||
        after.st_ino != before.st_ino || after.st_size != before.st_size) {
        close(file);
        return -1;
    }
    *selected = after;
    return file;
}

int32_t fang_files_snapshot(int32_t root, uint64_t id, uint64_t *size) {
    char name[NAME_BYTES];
    if (!size || object_name(name, id) || !private_directory(root)) return -1;
    int path = lookup(root, name, O_PATH, 0, UNDER_ROOT);
    if (path < 0) return -1;
    struct stat selected;
    int file = open_selected(path, 0, &selected);
    if (file < 0) return -1;
    *size = (uint64_t)selected.st_size;
    return file;
}

static int relative_name(const uint8_t *path, size_t length) {
    if (!path || !length || length > RELATIVE_BYTES) return 0;
    size_t component = 0;
    for (size_t i = 0; i < length; ++i) {
        uint8_t byte = path[i];
        if (byte == '/') {
            if (!component) return 0;
            component = 0;
        } else {
            if (byte < 32 || byte == 127 || byte == '%' || byte == '\\' ||
                (!component && byte == '.') || component == COMPONENT_BYTES) return 0;
            ++component;
        }
    }
    return component != 0;
}

/* Check intermediate directory permissions without granting authority to
 * a moved parent. Every lookup starts at the retained root, including the
 * final whole-name lookup. Writers must keep the tree's permissions stable. */
static int select_relative(int root, char *name) {
    for (char *slash = strchr(name, '/'); slash; slash = strchr(slash + 1, '/')) {
        *slash = '\0';
        int dir = lookup(root, name, O_PATH | O_DIRECTORY, 0, UNDER_ROOT);
        if (dir < 0) return errno == ENOENT ? -2 : -1;
        *slash = '/';
        int accepted = private_directory(dir);
        close(dir);
        if (!accepted) return -1;
    }
    int fd = lookup(root, name, O_PATH, 0, UNDER_ROOT);
    if (fd < 0) return errno == ENOENT ? -2 : -1;
    return fd;
}

int32_t fang_files_open_relative(int32_t root, const uint8_t *path, size_t length,
                                 uint64_t *size, uint64_t *inode, uint64_t *device) {
    if (!size || !inode || !device || size == inode || size == device || inode == device ||
        !private_directory(root)) return -1;
    int path_fd;
    if (!length) {
        int flags = fcntl(root, F_GETFL);
        if (flags < 0 || !(flags & O_PATH)) return -1;
        path_fd = fcntl(root, F_DUPFD_CLOEXEC, 0);
    } else {
        char name[RELATIVE_BYTES + 1];
        if (!relative_name(path, length)) return -1;
        memcpy(name, path, length);
        name[length] = '\0';
        path_fd = select_relative(root, name);
    }
    if (path_fd < 0) return path_fd;
    struct stat selected;
    int file = open_selected(path_fd, 1, &selected);
    if (file < 0) return -1;
    *size = S_ISDIR(selected.st_mode) ? UINT64_MAX : (uint64_t)selected.st_size;
    *inode = (uint64_t)selected.st_ino;
    *device = (uint64_t)selected.st_dev;
    return file;
}

int32_t fang_files_read(int32_t file, uint64_t offset, uint8_t *out, size_t length) {
    if (!out || length == 0 || length > MAX_CHUNK || offset > INT64_MAX) return -1;
    struct stat s;
    /* An unlinked old version can complete an already admitted response. */
    if (fstat(file, &s) != 0 || !S_ISREG(s.st_mode) || s.st_uid != geteuid() ||
        (s.st_mode & 07777) != 0400 || s.st_nlink > 1) return -1;
    return (int32_t)pread(file, out, length, (off_t)offset);
}

int32_t fang_files_create(int32_t root) {
    if (!private_directory(root)) return -1;
    /* O_EXCL with O_TMPFILE would prohibit subsequent publication. */
    int file = lookup(root, ".", O_TMPFILE | O_WRONLY, 0600, UNDER_ROOT);
    if (file < 0) return -1;
    struct stat s;
    if (fstat(file, &s) == 0 && S_ISREG(s.st_mode) && s.st_uid == geteuid() &&
        s.st_nlink == 0 && (s.st_mode & 07777) == 0600) return file;
    close(file);
    return -1;
}

int32_t fang_files_write(int32_t file, const uint8_t *data, size_t length) {
    if (!data || length == 0 || length > MAX_CHUNK) return -1;
    return (int32_t)write(file, data, length);
}

int32_t fang_files_seal(int32_t file) {
    if (fchmod(file, 0400) != 0) return -1;
    return fsync(file);
}

int32_t fang_files_publish(int32_t root, int32_t file, uint64_t id) {
    char name[NAME_BYTES], ref[NAME_BYTES];
    struct stat s;
    if (object_name(name, id) || !private_directory(root) || fstat(file, &s) != 0 ||
        !S_ISREG(s.st_mode) || s.st_uid != geteuid() || s.st_nlink != 0 ||
        (s.st_mode & 07777) != 0400) return -1;
    int proc = proc_reference(file, ref);
    if (proc < 0) return -1;
    /* The trusted source is the still-open unnamed inode. The destination
     * has no parent components. linkat never replaces an existing name. */
    int result = linkat(proc, ref, root, name, AT_SYMLINK_FOLLOW);
    close(proc);
    return result;
}

void fang_files_close(int32_t file) {
    if (file >= 0) close(file);
}
