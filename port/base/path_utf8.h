/* Paths are UTF-8 inside the kit (port/CONTRACT.md "Paths"). host_main.cpp takes the command line wide and hands the kit
 * UTF-8, and sets the C library's LC_CTYPE to UTF-8, so the C and C++ libraries' own opens (fopen, fopen_s, _fsopen,
 * std::filesystem, std::ifstream) take UTF-8 paths. The Windows calls below are the ones a kit used in their ANSI form
 * (CreateFileA and the like): same arguments, a UTF-8 path made wide and given to the W call. So a disc, a data folder,
 * a save or a log whose path is outside the ANSI code page (a Japanese disc name on an English Windows) opens.
 *
 * A path that is not valid UTF-8 (an environment variable, read in the ANSI code page) is read in the ANSI code page,
 * so nothing that opened before stops opening. No windows.h here: base.h includes this header, and game code must not
 * see windows.h through it; the Windows types are spelled as what windows.h makes them. */
#ifndef PORT_PATH_UTF8_H
#define PORT_PATH_UTF8_H

#include <stddef.h>
#include <stdio.h>

#ifdef __cplusplus
extern "C" {
#endif

struct _WIN32_FIND_DATAA;

/* The path made wide, malloc'd (the caller frees it); NULL for NULL or no memory. */
wchar_t *port_wide(const char *path);
/* A wide string made UTF-8 into out (cap bytes, always ended); the length, 0 if it does not fit or fails. */
size_t port_utf8(const wchar_t *wide, char *out, size_t cap);
/* This process's command line, made UTF-8: argv[0..*argc-1], argv[*argc] NULL. Kept for the run (host_main.cpp). */
char **port_utf8_argv(int *argc);
/* This process's command line as one UTF-8 string, kept for the run (the scene dump's, a log's). */
const char *port_utf8_command_line(void);

FILE *port_fopen(const char *path, const char *mode); /* _wfsopen, shared for reading (as fopen) */
/* A disc sheet (.cue, .gdi) for reading, after a UTF-8 byte-order mark if it has one. */
FILE *port_sheet_open(const char *path);
/* The path of a track file a sheet in dir names (dir ends in a slash, or is ""; an absolute name stands alone), into
 * out: the name as UTF-8, else read as Shift-JIS (code page 932), else in this machine's ANSI code page, the first under
 * which the file is there. 1 when one is there; 0 leaves dir + name as given, so the caller's own error names it. */
int port_sheet_path(const char *dir, const char *name, char *out, size_t cap);

/* The ANSI Windows calls, UTF-8 (windows.h's types: DWORD unsigned long, BOOL int, HANDLE and HMODULE pointers). */
unsigned long port_file_attributes(const char *path);
int port_create_directory(const char *path, void *security);
int port_move_file(const char *from, const char *to, unsigned long flags);
int port_copy_file(const char *from, const char *to, int fail_if_there);
int port_delete_file(const char *path);
void *port_create_file(const char *path, unsigned long access, unsigned long share, void *security,
                       unsigned long disposition, unsigned long flags, void *template_file);
unsigned long port_module_file_name(void *module, char *out, unsigned long cap);
unsigned long port_full_path_name(const char *path, unsigned long cap, char *out, char **file_part);
int port_remove_directory(const char *path);
int port_file_attributes_ex(const char *path, int level, void *data); /* GetFileAttributesExA */
void *port_load_library_ex(const char *path, void *file, unsigned long flags); /* LoadLibraryExA: an HMODULE */
void *port_find_first_file(const char *pattern, struct _WIN32_FIND_DATAA *found);
int port_find_next_file(void *find, struct _WIN32_FIND_DATAA *found);

#ifdef __cplusplus
}
#endif

#endif
