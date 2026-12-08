/* UTF-8 paths opened through the wide Windows calls (path_utf8.h; port/CONTRACT.md "Paths"). */
#include <limits.h>
#include <share.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include <shellapi.h>
#include "path_utf8.h"

#pragma comment(lib, "shell32.lib") /* CommandLineToArgvW */

/* text read in code page cp, made wide (malloc'd); NULL when it is not valid in that code page */
static wchar_t *widen_strict(const char *s, UINT cp)
{
    DWORD flags = cp == CP_UTF8 || cp == 932 ? MB_ERR_INVALID_CHARS : 0;
    int n = MultiByteToWideChar(cp, flags, s, -1, NULL, 0);
    wchar_t *w;
    if (n <= 0 || (w = (wchar_t *)malloc((size_t)n * sizeof *w)) == NULL) return NULL;
    if (MultiByteToWideChar(cp, flags, s, -1, w, n) <= 0) {
        free(w);
        return NULL;
    }
    return w;
}

wchar_t *port_wide(const char *path)
{
    wchar_t *w;
    if (!path) return NULL;
    w = widen_strict(path, CP_UTF8);
    return w ? w : widen_strict(path, CP_ACP); /* not UTF-8: an ANSI string (an environment variable's) */
}

size_t port_utf8(const wchar_t *wide, char *out, size_t cap)
{
    int n;
    if (!out || !cap) return 0;
    out[0] = 0;
    if (!wide || cap > INT_MAX) return 0;
    n = WideCharToMultiByte(CP_UTF8, 0, wide, -1, out, (int)cap, NULL, NULL);
    if (n <= 0) {
        out[0] = 0;
        return 0;
    }
    return (size_t)n - 1;
}

/* a wide string as a malloc'd UTF-8 one */
static char *narrow_dup(const wchar_t *w)
{
    int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, NULL, 0, NULL, NULL);
    char *s = n > 0 ? (char *)malloc((size_t)n) : NULL;
    if (s) WideCharToMultiByte(CP_UTF8, 0, w, -1, s, n, NULL, NULL);
    return s;
}

char **port_utf8_argv(int *argc)
{
    static char **g_argv;
    static int g_argc;
    if (!g_argv) {
        int n = 0;
        wchar_t **w = CommandLineToArgvW(GetCommandLineW(), &n);
        char **v = (char **)calloc((size_t)(n > 0 ? n : 0) + 2u, sizeof *v);
        if (!v) abort();
        for (int i = 0; w && i < n; i++)
            if ((v[i] = narrow_dup(w[i])) == NULL) abort();
        if (!w || n <= 0) n = 0;
        if (w) LocalFree(w);
        g_argv = v, g_argc = n;
    }
    *argc = g_argc;
    return g_argv;
}

const char *port_utf8_command_line(void)
{
    static char *g_line;
    if (!g_line) g_line = narrow_dup(GetCommandLineW());
    return g_line ? g_line : "";
}

FILE *port_fopen(const char *path, const char *mode)
{
    wchar_t *w = port_wide(path), *m = port_wide(mode);
    FILE *f = w && m ? _wfsopen(w, m, _SH_DENYNO) : NULL;
    free(w);
    free(m);
    return f;
}

FILE *port_sheet_open(const char *path)
{
    FILE *f = port_fopen(path, "r");
    char bom[3];
    if (f && !(fread(bom, 1, 3, f) == 3 && !memcmp(bom, "\xEF\xBB\xBF", 3))) rewind(f);
    return f;
}

/* name read in code page cp, made UTF-8 into out; 0 when it is not valid in that code page */
static int recode(const char *name, UINT cp, char *out, size_t cap)
{
    wchar_t *w = widen_strict(name, cp);
    int ok = w && (port_utf8(w, out, cap) > 0 || !name[0]);
    free(w);
    return ok;
}

int port_sheet_path(const char *dir, const char *name, char *out, size_t cap)
{
    UINT pages[3] = {CP_UTF8, 932, 0};
    const char *d = strchr(name, ':') || name[0] == '\\' || name[0] == '/' ? "" : dir;
    char conv[1024];
    pages[2] = GetACP();
    for (int i = 0; i < 3; i++) {
        if (i && pages[i] == pages[i - 1]) continue;
        if (!recode(name, pages[i], conv, sizeof conv)) continue;
        _snprintf_s(out, cap, _TRUNCATE, "%s%s", d, conv);
        DWORD a = port_file_attributes(out);
        if (a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY)) return 1;
    }
    _snprintf_s(out, cap, _TRUNCATE, "%s%s", d, name);
    return 0;
}

unsigned long port_file_attributes(const char *path)
{
    wchar_t *w = port_wide(path);
    DWORD a = w ? GetFileAttributesW(w) : INVALID_FILE_ATTRIBUTES;
    free(w);
    return a;
}

int port_create_directory(const char *path, void *security)
{
    wchar_t *w = port_wide(path);
    BOOL ok = w && CreateDirectoryW(w, (LPSECURITY_ATTRIBUTES)security);
    DWORD e = GetLastError(); /* the caller may ask for ERROR_ALREADY_EXISTS */
    free(w);
    SetLastError(e);
    return ok;
}

int port_move_file(const char *from, const char *to, unsigned long flags)
{
    wchar_t *a = port_wide(from), *b = port_wide(to);
    BOOL ok = a && b && MoveFileExW(a, b, flags);
    DWORD e = GetLastError();
    free(a);
    free(b);
    SetLastError(e);
    return ok;
}

int port_copy_file(const char *from, const char *to, int fail_if_there)
{
    wchar_t *a = port_wide(from), *b = port_wide(to);
    BOOL ok = a && b && CopyFileW(a, b, fail_if_there);
    DWORD e = GetLastError();
    free(a);
    free(b);
    SetLastError(e);
    return ok;
}

int port_delete_file(const char *path)
{
    wchar_t *w = port_wide(path);
    BOOL ok = w && DeleteFileW(w);
    DWORD e = GetLastError();
    free(w);
    SetLastError(e);
    return ok;
}

void *port_create_file(const char *path, unsigned long access, unsigned long share, void *security,
                       unsigned long disposition, unsigned long flags, void *template_file)
{
    wchar_t *w = port_wide(path);
    HANDLE h = w ? CreateFileW(w, access, share, (LPSECURITY_ATTRIBUTES)security, disposition, flags, template_file)
                 : INVALID_HANDLE_VALUE;
    DWORD e = GetLastError();
    free(w);
    SetLastError(e);
    return h;
}

/* As GetModuleFileNameA: the length, or cap when the name did not fit (cut, ended); 0 on failure. */
unsigned long port_module_file_name(void *module, char *out, unsigned long cap)
{
    wchar_t *w = (wchar_t *)malloc(32768 * sizeof *w);
    DWORD n = w ? GetModuleFileNameW((HMODULE)module, w, 32768) : 0;
    size_t got = 0;
    if (n && n < 32768) got = port_utf8(w, out, cap);
    if (n && n < 32768 && !got && cap) {
        WideCharToMultiByte(CP_UTF8, 0, w, -1, out, (int)cap, NULL, NULL);
        out[cap - 1] = 0;
        got = cap;
    }
    free(w);
    return (unsigned long)got;
}

/* As GetFullPathNameA, for its callers' test (0, or not under cap: failed or did not fit); file_part is not set. */
unsigned long port_full_path_name(const char *path, unsigned long cap, char *out, char **file_part)
{
    wchar_t *w = port_wide(path), full[MAX_PATH * 4];
    DWORD n = w ? GetFullPathNameW(w, MAX_PATH * 4, full, NULL) : 0;
    size_t got = n && n < MAX_PATH * 4 ? port_utf8(full, out, cap) : 0;
    free(w);
    if (file_part) *file_part = NULL;
    return n && !got ? cap : (unsigned long)got;
}

/* A found entry's wide data as the ANSI struct, its names UTF-8 (a name over 259 bytes: its short name, or none). */
static void found_narrow(const WIN32_FIND_DATAW *w, WIN32_FIND_DATAA *a)
{
    memset(a, 0, sizeof *a);
    a->dwFileAttributes = w->dwFileAttributes;
    a->ftCreationTime = w->ftCreationTime;
    a->ftLastAccessTime = w->ftLastAccessTime;
    a->ftLastWriteTime = w->ftLastWriteTime;
    a->nFileSizeHigh = w->nFileSizeHigh;
    a->nFileSizeLow = w->nFileSizeLow;
    port_utf8(w->cAlternateFileName, a->cAlternateFileName, sizeof a->cAlternateFileName);
    if (!port_utf8(w->cFileName, a->cFileName, sizeof a->cFileName))
        strcpy_s(a->cFileName, sizeof a->cFileName, a->cAlternateFileName);
}

void *port_find_first_file(const char *pattern, struct _WIN32_FIND_DATAA *found)
{
    WIN32_FIND_DATAW fw;
    wchar_t *w = port_wide(pattern);
    HANDLE h = w ? FindFirstFileW(w, &fw) : INVALID_HANDLE_VALUE;
    DWORD e = GetLastError();
    free(w);
    if (h != INVALID_HANDLE_VALUE) found_narrow(&fw, found);
    SetLastError(e);
    return h;
}

int port_find_next_file(void *find, struct _WIN32_FIND_DATAA *found)
{
    WIN32_FIND_DATAW fw;
    if (!FindNextFileW((HANDLE)find, &fw)) return 0;
    found_narrow(&fw, found);
    return 1;
}

int port_remove_directory(const char *path)
{
    wchar_t *w = port_wide(path);
    BOOL ok = w && RemoveDirectoryW(w);
    DWORD e = GetLastError();
    free(w);
    SetLastError(e);
    return ok;
}

int port_file_attributes_ex(const char *path, int level, void *data)
{
    wchar_t *w = port_wide(path);
    BOOL ok = w && GetFileAttributesExW(w, (GET_FILEEX_INFO_LEVELS)level, data);
    DWORD e = GetLastError();
    free(w);
    SetLastError(e);
    return ok;
}

void *port_load_library_ex(const char *path, void *file, unsigned long flags)
{
    wchar_t *w = port_wide(path);
    HMODULE m = w ? LoadLibraryExW(w, (HANDLE)file, flags) : NULL;
    DWORD e = GetLastError();
    free(w);
    SetLastError(e);
    return m;
}
