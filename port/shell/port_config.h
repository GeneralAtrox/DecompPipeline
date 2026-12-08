/* The empty game window's identity (port/shell/shell.c, read by port/native/console_native.c). The game's name is given
 * at start (--shell-game, from the game's Start Game.bat), so one build serves every game: the window title and the
 * Copy agent prompt read these arrays, which shell.c fills before the window opens. */
#ifndef PORT_SHELL_CONFIG_H
#define PORT_SHELL_CONFIG_H

extern char pg_shell_game[160];
extern char pg_shell_console[48];

#define PG_NATIVE_ID "shell"
#define PG_NATIVE_NAME pg_shell_console
#define PG_NATIVE_GAME pg_shell_game
#define PG_NATIVE_VERSION "Phangrade empty window 1"

#endif
