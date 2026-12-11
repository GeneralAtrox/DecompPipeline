/* The original Xbox kit's side of the port base (base/console.h): the identity, guest memory for the scene dump and the hooks
 * the base calls into the machine through. The rest of the machine is the other xbp_*.c files.
 *
 * Nearest existing: targets/gamecube_ppc/port/runtime/console_gc.c (the same interface for the GameCube kit; guest
 * memory here is little-endian, so the scene dump reads it in place). */
#include <windows.h>
#include <string.h>
#include "xbp.h"
#include "console.h"
#include "scene_json.h"
#include "scene_dump.h"
#include "present.h"

const PortConsole port_console = {"xbox", "Xbox", "Xbox", "xbox kit 0", 640u, 480u, 60u, PORT_CONSOLE_FCAP | PORT_CONSOLE_SPEED, 2u,
                                  "the kit has no fixed-clock replay yet"};
const PortOptions port_console_options = {NULL, 0u};

u32 port_vblank_count(void) { return xbp_frame_number(); }
int port_extra_drawing(void) { return 0; }

/* guest RAM is little-endian, as the host: handed over in place */
const u8 *console_guest_ptr(u32 addr, u32 size) { return size ? xbp_ram(addr, size) : NULL; }

void console_scene_extra(struct Json *j) { json_f(j, ",\n    \"frame\": {\"number\": %u}", xbp_frame_number()); }

void console_replay_args(struct Json *j, int after)
{
    if (!after) scene_carry(j, "--iso", 1);
}

int console_capture_bmp(const char *path)
{
    (void)path;
    return 0; /* nothing is drawn before M2 */
}

void console_view(PortView *v)
{
    memset(v, 0, sizeof *v);
    v->headless = g_gfx.headless;
    v->warp = g_gfx.warp;
    v->out_w = g_gfx.out_w;
    v->out_h = g_gfx.out_h;
    v->frame_w = g_gfx.frame_w;
    v->frame_h = g_gfx.frame_h;
    v->presented_fps = (float)gfx_presented_fps();
}

void console_watch(u32 word, u32 tick) { (void)word, (void)tick; }

int console_poke(u32 addr, u8 value)
{
    u8 *p = xbp_ram(addr, 1);
    if (!p) return 0;
    *p = value;
    return 1;
}

int console_lockstep_pad(HostPad *pad)
{
    (void)pad;
    return 0;
}
s32 console_lockstep_timer(s32 live) { return live; }
int console_lockstep_time(HostTime *t)
{
    (void)t;
    return 0;
}

const PortMenuItem *console_menu_extra(unsigned *count)
{
    *count = 0;
    return NULL;
}

void console_pads_changed(void) {}

/* The Xbox controller's buttons, each assignable (Input > Controls); the extra host buttons start unassigned */
static const PortAction k_actions[] = {{"A", "A"},     {"B", "B"},         {"X", "X"},         {"Y", "Y"},
                                       {"BLACK", "RB"}, {"WHITE", "LB"},    {"START", "START"}, {"BACK", "BACK"},
                                       {"L", "LT"},     {"R", "RT"},        {"UP", "UP"},       {"DOWN", "DOWN"},
                                       {"LEFT", "LEFT"}, {"RIGHT", "RIGHT"}, {"LS", "LS"},       {"RS", "RS"}};

const PortAction *console_actions(unsigned *count)
{
    *count = (unsigned)(sizeof k_actions / sizeof k_actions[0]);
    return k_actions;
}

int console_install(const char *image, const char *work, const char *assets)
{
    (void)image, (void)work, (void)assets;
    return -1;
}

int console_check_image(const char *image) { return port_install_fail(5, "%s: the original Xbox kit has no launcher path yet", image); }

int console_present_option(const char *arg, const char *value)
{
    (void)arg, (void)value;
    return 0;
}
void console_present_over(void *back_buffer) { (void)back_buffer; }
void console_present_release(void) {}
int console_widens(void) { return 0; }
void extra_set_interp(int on) { (void)on; }
int extra_interp(void) { return 0; }
void extra_set_fps(unsigned fps) { (void)fps; }
unsigned extra_fps(void) { return 0; }
