#pragma once
/* One visible Dreamcast port owns the window, controller and presentation.
   Pointer coordinates are in the base presenter's 640 x 480 screen. */
#ifdef DC_FRONTEND_BUILD
#define DC_FRONTEND_API __declspec(dllexport)
#else
#define DC_FRONTEND_API __declspec(dllimport)
#endif
#ifdef __cplusplus
extern "C" {
#endif
enum { DC_LEFT = 1, DC_RIGHT = 2, DC_UP = 4, DC_DOWN = 8, DC_CONFIRM = 16, DC_BACK = 32 };
typedef struct DcMenuInput {
    unsigned buttons, mouse_held, mouse_pressed; /* mouse bit 0 left, bit 1 right */
    int mouse_x, mouse_y, pointer_active;
} DcMenuInput;
typedef struct DcFrontendHost {
    void (*poll)(DcMenuInput *input);
    void (*present)(const unsigned *xrgb); /* 640 by 480, top row first */
    int disc_ready;
    void (*music)(const void *wav, unsigned bytes); /* optional; NULL data stops the intro sound */
} DcFrontendHost;
/* 1: Play handed back to the port. 0: initialization failed; reason is filled. */
DC_FRONTEND_API int dc_frontend_run(const DcFrontendHost *host, char *reason, unsigned capacity);
/* The native port presents the menu texture directly on this same D3D11 device.
   The existing CPU callback still presents the startup recording. */
struct ID3D11Device;
struct ID3D11Texture2D;
typedef void (*DcPresentTexture)(struct ID3D11Texture2D *frame);
DC_FRONTEND_API int dc_frontend_run_gpu(const DcFrontendHost *host, struct ID3D11Device *device,
                                        DcPresentTexture present, char *reason, unsigned capacity);
#ifdef __cplusplus
}
#endif
