/* Valgrind maps the main stack in small steps. The Rattle runtime looks for mapped memory before it trusts
   the stack limit, so touch the stack once before the program starts. */
#include <alloca.h>
#include <stddef.h>

__attribute__((constructor, noinline)) static void grow(void) {
    size_t size = 7u << 20;
    volatile char *stack = alloca(size);
    for (size_t at = size; at >= 4096; at -= 4096) stack[at - 1] = 0;
}
