// The program's entry, after Lodoss's main.cpp and desktop_application (MIT, the user's own): install the crash
// reporter, prepare the data folder, then hand the kit's start-up (runtime/main.c port_main) one argument list:
//   port.exe, the defaults, the saved settings, the command line
// The kit parses it in order and a later option wins, so the command line overrides the settings, which override the
// defaults. A scripted run (--fixed-clock other than 0, or --headless) reads no settings and gets no defaults, so
// its result depends on its command line alone; --settings none leaves out the saved settings of a play run. A play
// run's defaults: in-between frames (--present auto: the game's own tick, drawn at the display's rate when the frame cap allows more),
// a frame-rate cap of 144 (--fps 144; the menu's None, saved as fps 0, is uncapped) and above-normal process priority.
//
// The launcher contract (Lodoss's, port/README.md) is handled here, before the kit starts:
//   --version                       prints the build's identity and exits
//   --data-directory DIR            the data folder (settings, saves, logs, dumps) instead of data\ beside the exe
//   --assets DIR                    the disc image is the .cue or .gdi in DIR (what --setup-only copied)
//   --setup-only, --verify-assets   runtime/install.c, without a window or sound
//   --no-dialog                     no message box, even for a crash
#include <clocale>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <windows.h>
#include "host.h"
#include "host_internal.hpp"
#include "path_utf8.h"

// Hybrid laptops (an Intel or AMD integrated GPU beside an NVIDIA or AMD one): these two exports from the exe ask the
// drivers to run the program on the discrete GPU. They live here, in the object that holds main(), so every Core-built
// game has them: the linker always takes this object, also when the Core is a static library (Deathrow's CMake), where
// a file of its own could be dropped. A game must not define them as well (a duplicate symbol). The log's
// "gfx: drawing on <card>" (present_device.c) says which GPU a run got. tests/test_native_game.py reads the exe's exports.
extern "C" {
__declspec(dllexport) unsigned long NvOptimusEnablement = 1;
__declspec(dllexport) int AmdPowerXpressRequestHighPerformance = 1;
}

namespace {

const char *option(int argc, char **argv, const char *name) // the last value of an option, or nullptr
{
    const char *found = nullptr;
    for (int i = 1; i + 1 < argc; i++)
        if (!std::strcmp(argv[i], name)) found = argv[i + 1];
    return found;
}

bool has_flag(int argc, char **argv, const char *name)
{
    for (int i = 1; i < argc; i++)
        if (!std::strcmp(argv[i], name)) return true;
    return false;
}

// --setup-only or --verify-assets: the exit code (runtime/install.c), logged to the data folder's logs\setup.log.
int install(int argc, char **argv, const char *data)
{
    bool setup = has_flag(argc, argv, "--setup-only");
    const char *disc = option(argc, argv, "--disc"), *assets = option(argc, argv, "--assets");
    if (setup && !data) {
        std::fprintf(stderr, "error: --setup-only needs --data-directory\n");
        return 1;
    }
    if (data) {
        host::prepare_data_dir();
        port_log_open((host::logs_dir() / "setup.log").string().c_str());
    }
    port_log("%s\n", port_console.version);
    if (setup) {
        if (!disc) {
            std::fprintf(stderr, "error: --setup-only needs --disc\n");
            return 4;
        }
        return port_setup(disc, std::filesystem::absolute(data).string().c_str());
    }
    if (!assets) {
        std::fprintf(stderr, "error: --verify-assets needs --assets\n");
        return 4;
    }
    return port_verify_assets(assets);
}

} // namespace

int main(int, char **)
{
    // Paths are UTF-8 (port/CONTRACT.md "Paths"): the command line is taken wide and handed on as UTF-8, and the C
    // library's narrow opens read UTF-8, so a disc or folder outside the ANSI code page (a Japanese disc name on an
    // English Windows) opens. LC_CTYPE only: numbers print and parse as before. Before anything opens a file.
    const bool utf8_crt = std::setlocale(LC_CTYPE, ".UTF8") != nullptr;
    int argc = 0;
    char **argv = port_utf8_argv(&argc);
    if (!utf8_crt)
        port_log_early("paths: this C library has no UTF-8 locale; a path outside the ANSI code page may not open\n");
#if defined(__SANITIZE_ADDRESS__)
    // An AddressSanitizer build's planted error (tools/build.py --asan, DP_ASAN_PLANT=1): one byte written past a heap block,
    // so a checked run proves that the build reports one before its silence is taken as clean.
#pragma warning(suppress : 4996)
    if (const char *plant = std::getenv("DP_ASAN_PLANT"); plant && plant[0] == '1') {
        volatile char *block = static_cast<volatile char *>(std::malloc(8));
        block[8] = 1;
        std::free(const_cast<char *>(block));
    }
#endif
    const char *fixed = option(argc, argv, "--fixed-clock"), *settings = option(argc, argv, "--settings");
    const char *data = option(argc, argv, "--data-directory"), *assets = option(argc, argv, "--assets");
    if (has_flag(argc, argv, "--version")) {
        std::printf("%s\n", port_console.version);
        return 0;
    }
    if (has_flag(argc, argv, "--stopped-screen")) return host::stopped_screen_main(); // host_stopped.cpp started it
    bool installing = has_flag(argc, argv, "--setup-only") || has_flag(argc, argv, "--verify-assets");
    bool scripted = (fixed && std::strcmp(fixed, "0") != 0) || has_flag(argc, argv, "--headless") || installing;
    // --no-window is a play run (settings, defaults, game log, log rotation) that opens nothing: not scripted
    std::vector<std::string> args{argc > 0 ? argv[0] : "port.exe"};
    host::resume_wait(); // Help > Resume before the last crash started this run: the one that did ends first
    if (data) host::set_data_dir(data);
    host::crash_install(!scripted && !has_flag(argc, argv, "--no-dialog") && !has_flag(argc, argv, "--no-window"));
    if (installing) return install(argc, argv, data);
    if (!scripted || data) {
        host::prepare_data_dir();
        if (!scripted) host::rotate_logs();
        args.insert(args.end(), {"--log", (host::logs_dir() / "port.log").string()});
    }
    if ((assets || data) && !scripted) args.insert(args.end(), {"--seconds", "0"}); // a launcher's or Start Game.bat play run: no watchdog
    if (data) args.insert(args.end(), {"--save-dir", (host::data_dir() / "saves").string(), "--dump-dir",
                                       (host::data_dir() / "dumps").string()});
    if (!scripted) {
        // A play run gets above-normal priority. At normal priority a background job using every core (a compiler,
        // measured on build box A) held the game's thread for up to 600 ms at a time: the sound ran dry and the picture
        // stalled. Scripted runs stay at normal priority, so a test never crowds the machine's other work.
        SetPriorityClass(GetCurrentProcess(), ABOVE_NORMAL_PRIORITY_CLASS);
        // Nor is it power throttled. Windows 11 may move a process with no visible window, whose game thread sleeps
        // between polls, onto slow cores and coarse timers (EcoQoS): on a hybrid laptop the movie wait's naps then
        // stretched one blank in twelve to 33-55 ms. --power-throttle leaves it to Windows, for comparing.
        if (!has_flag(argc, argv, "--power-throttle")) {
            PROCESS_POWER_THROTTLING_STATE pt{};
            pt.Version = PROCESS_POWER_THROTTLING_CURRENT_VERSION;
            pt.ControlMask = PROCESS_POWER_THROTTLING_EXECUTION_SPEED | 0x4u; // 0x4: ..._IGNORE_TIMER_RESOLUTION
            pt.StateMask = 0;                                                  // 0: throttle neither
            SetProcessInformation(GetCurrentProcess(), ProcessPowerThrottling, &pt, sizeof pt);
        }
        args.insert(args.end(), {"--present", "auto", "--fps", "144", "--game-log", "on"});
        if (!settings || std::strcmp(settings, "none") != 0) {
            std::filesystem::path file = settings ? std::filesystem::path(settings) : host::data_dir() / "settings.txt";
            if (settings && host::settings_is_json(file)) {
                port_log_early("settings: %s is an older build's JSON; left as it is (read once to carry over), this build's "
                               "settings are %s\n", file.string().c_str(), (host::data_dir() / "settings.txt").string().c_str());
                host::settings_legacy(file);
                file = host::data_dir() / "settings.txt";
            }
            std::vector<std::string> saved = host::settings_args(file);
            args.insert(args.end(), saved.begin(), saved.end());
            host::settings_use(file); // the menu's choices go back into it
        }
    }
    if (assets) {
        char image[1024];
        if (!port_find_image(assets, image, sizeof image)) {
            std::fprintf(stderr, "error: no disc image (.cue or .gdi) in %s\n", assets);
            host_stopped("no disc image (.cue or .gdi) in the --assets folder", 4, HOST_STOPPED_AUTO);
            return 4;
        }
        args.insert(args.end(), {"--disc", image});
    }
    for (int i = 1; i < argc; i++) args.emplace_back(argv[i]);
    std::vector<char *> list;
    for (std::string &a : args) list.push_back(a.data());
    list.push_back(nullptr);
    int code = port_main(static_cast<int>(args.size()), list.data());
    // A start-up the kit gave up on (no disc, no device, no boot file): its log says why; the window says so too.
    if (code) host_stopped("the start-up stopped before the game ran (the log above says why)", code, HOST_STOPPED_AUTO);
    return code;
}
