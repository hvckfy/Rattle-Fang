/* Start a static x86-64 PIE inside this process, so that it can run under Valgrind.
 *
 * Valgrind maps the main stack in small steps, and the Rattle runtime looks for mapped memory below its stack
 * pointer before it trusts the stack limit. A static program has no dynamic loader that could run code first, so
 * this program touches its own stack, maps the target from its file, and enters it with the original stack.
 *
 * Usage: loader TARGET ARGV0
 */
#define _GNU_SOURCE
#include <alloca.h>
#include <elf.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define PAGE 4096ul
#define DOWN(x) ((x) & ~(PAGE - 1))
#define UP(x) DOWN((x) + PAGE - 1)

static void check(int good, const char *what) {
    if (!good) {
        perror(what);
        exit(2);
    }
}

__attribute__((noinline)) static void grow(void) {
    size_t size = 7ul << 20;
    volatile char *stack = alloca(size);
    for (size_t at = size; at >= PAGE; at -= PAGE) stack[at - 1] = 0;
}

int main(int argc, char **argv, char **envp) {
    check(argc == 3, "arguments");
    grow();
    int file = open(argv[1], O_RDONLY);
    check(file >= 0, "open");
    Elf64_Ehdr header;
    check(pread(file, &header, sizeof header, 0) == sizeof header, "header");
    check(!memcmp(header.e_ident, ELFMAG, SELFMAG) && header.e_type == ET_DYN && header.e_machine == EM_X86_64
          && header.e_phentsize == sizeof(Elf64_Phdr) && header.e_phnum <= 32, "format");
    Elf64_Phdr part[32];
    size_t bytes = header.e_phnum * sizeof *part;
    check(pread(file, part, bytes, header.e_phoff) == (ssize_t)bytes, "program headers");
    size_t end = 0;
    for (int i = 0; i < header.e_phnum; i++) {
        check(part[i].p_type != PT_INTERP, "a dynamic program needs no loader");
        if (part[i].p_type == PT_LOAD && part[i].p_vaddr + part[i].p_memsz > end) end = part[i].p_vaddr + part[i].p_memsz;
    }
    char *base = mmap(NULL, UP(end), PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    check(base != MAP_FAILED, "reserve");
    for (int i = 0; i < header.e_phnum; i++) {
        if (part[i].p_type != PT_LOAD) continue;
        int access = (part[i].p_flags & PF_R ? PROT_READ : 0) | (part[i].p_flags & PF_W ? PROT_WRITE : 0)
            | (part[i].p_flags & PF_X ? PROT_EXEC : 0);
        size_t start = DOWN(part[i].p_vaddr), data = part[i].p_vaddr + part[i].p_filesz;
        size_t stop = UP(part[i].p_vaddr + part[i].p_memsz);
        check(mmap(base + start, data - start, access, MAP_PRIVATE | MAP_FIXED, file, DOWN(part[i].p_offset)) != MAP_FAILED,
              "map file");
        if (part[i].p_memsz > part[i].p_filesz) {
            memset(base + data, 0, (UP(data) < stop ? UP(data) : stop) - data);
            if (UP(data) < stop)
                check(mmap(base + UP(data), stop - UP(data), access, MAP_PRIVATE | MAP_FIXED | MAP_ANONYMOUS, -1, 0)
                      != MAP_FAILED, "map zeros");
        }
    }
    close(file);
    while (*envp) envp++;
    for (Elf64_auxv_t *item = (Elf64_auxv_t *)(envp + 1); item->a_type != AT_NULL; item++) {
        if (item->a_type == AT_PHDR) item->a_un.a_val = (size_t)base + header.e_phoff;
        if (item->a_type == AT_PHNUM) item->a_un.a_val = header.e_phnum;
        if (item->a_type == AT_ENTRY) item->a_un.a_val = (size_t)base + header.e_entry;
        if (item->a_type == AT_BASE) item->a_un.a_val = 0;
    }
    /* Drop two arguments, which keeps the stack aligned to 16 bytes. */
    argv[1] = (char *)1;
    __asm__ volatile("mov %0, %%rsp\n\txor %%edx, %%edx\n\tjmp *%1" : : "r"(&argv[1]), "r"(base + header.e_entry) : "memory");
    __builtin_unreachable();
}
