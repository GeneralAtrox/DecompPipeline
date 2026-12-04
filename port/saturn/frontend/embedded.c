/* Optional Saturn port entry points. */
#include <string.h>
#include "host.h"
#include "startup.h"
#include "pal.h"
#include "present_cpu.h"
#include "sat_disc.h"
#include "exit_codes.h"

int sat_frontend_option(const char *arg, const char *value)
{
    if (!strcmp(arg, "--saturn-menu-hd")) { sat_menu_enabled = sat_menu_hd = 1; return 1; }
    if (!strcmp(arg, "--saturn-intro-hd")) { sat_intro_enabled = sat_intro_hd = 1; return 1; }
    int menu = !strcmp(arg, "--saturn-menu");
    if (!menu && strcmp(arg, "--saturn-intro")) return 0;
    int has_value = value && value[0] != '-';
    int enabled = !has_value || strcmp(value, "off") != 0;
    if (menu) sat_menu_enabled = enabled;
    else sat_intro_enabled = enabled;
    return 1 + has_value;
}

/* An audio CD has no native game image. Use the same host and player before the image check. */
int sat_frontend_audio_disc(const char *cue, int sound)
{
    const char *net = host_arg("--net");
    if (!sat_menu_enabled || !pal_available() || !cue || !*cue || host_arg("--net-host") || host_arg("--net-join") ||
        (net && strcmp(net, "off")) || sat_disc_open(cue) || !sat_disc_audio_only())
        return -1;
    host_phangrade_start();
    if (!cpu_present_open()) return PORT_EXIT_FAILED;
    if (!host_window_hwnd()) return 0;
    port_log("Saturn frontend: audio CD, %u tracks\n",sat_disc_ntracks());
    sat_intro_sound = sound;
    if (sat_intro_enabled) sat_frontend_intro(sound);
    sat_frontend_menu(NULL);
    return 0;
}
