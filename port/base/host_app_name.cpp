// The game's full name where Windows names an app (the user, 2026-11-25: the app "is just called Game. It should be the
// fully English name"): port_console.game, the game's own config's name, never a name written here.
//   host_app_identity, before the window: the process's AppUserModelID ("Phangrade.<name>", which the taskbar groups
//   by), and SDL's window class named after the game. The exe's FileDescription and ProductName (Task Manager, the
//   taskbar's and the volume mixer's fallback) are its version resource, written by the build (tools/exe_version.py).
//   host_audio_name, after the output is open: the display name of the process's audio session on that device (the
//   volume mixer), which Windows would otherwise take from the file.
// Nearest existing: host_window.cpp's title (SDL_CreateWindow) - the title bar and Alt+Tab only.
#include <windows.h>
#include <shobjidl.h>
#include <mmdeviceapi.h>
#include <audiopolicy.h>
#include <SDL3/SDL.h>
#define SDL_MAIN_NOIMPL // SDL_RegisterApp is declared here; the program's main is elsewhere
#include <SDL3/SDL_main.h>
#include <cwctype>
#include <string>
#include "host.h"

namespace {

std::wstring wide(const char *s)
{
    int n = MultiByteToWideChar(CP_UTF8, 0, s, -1, nullptr, 0);
    std::wstring w(n > 0 ? static_cast<size_t>(n - 1) : 0u, L'\0');
    if (n > 1) MultiByteToWideChar(CP_UTF8, 0, s, -1, w.data(), n);
    return w;
}

} // namespace

extern "C" void host_app_identity(const char *name)
{
    if (!name || !*name) return;
    std::wstring id = L"Phangrade.";
    for (wchar_t c : wide(name)) // an AppUserModelID: no spaces, at most 128 characters
        if (iswalnum(c) && id.size() < 120) id += c;
    if (FAILED(SetCurrentProcessExplicitAppUserModelID(id.c_str()))) port_log("host: no AppUserModelID\n");
    if (!SDL_RegisterApp(name, CS_BYTEALIGNCLIENT | CS_OWNDC, nullptr)) port_log("host: window class: %s\n", SDL_GetError());
}

extern "C" void host_audio_name(const char *name)
{
    if (!name || !*name) return;
    HRESULT init = CoInitializeEx(nullptr, COINIT_MULTITHREADED); // RPC_E_CHANGED_MODE: this thread has COM already
    IMMDeviceEnumerator *en = nullptr;
    IMMDevice *dev = nullptr;
    IAudioSessionManager *mgr = nullptr;
    IAudioSessionControl *ctl = nullptr;
    bool named = SUCCEEDED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&en))) &&
                 SUCCEEDED(en->GetDefaultAudioEndpoint(eRender, eConsole, &dev)) &&
                 SUCCEEDED(dev->Activate(__uuidof(IAudioSessionManager), CLSCTX_ALL, nullptr, reinterpret_cast<void **>(&mgr))) &&
                 SUCCEEDED(mgr->GetAudioSessionControl(nullptr, 0, &ctl)) && SUCCEEDED(ctl->SetDisplayName(wide(name).c_str(), nullptr));
    for (IUnknown *u : {static_cast<IUnknown *>(ctl), static_cast<IUnknown *>(mgr), static_cast<IUnknown *>(dev), static_cast<IUnknown *>(en)})
        if (u) u->Release();
    if (SUCCEEDED(init)) CoUninitialize();
    port_log("audio: session named %s%s\n", name, named ? "" : " (failed: the volume mixer shows the file's name)");
}
