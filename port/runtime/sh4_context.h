/* The translated SH-4 registers saved around an interrupt or a cooperative context switch. */
#ifndef PORT_SH4_CONTEXT_H
#define PORT_SH4_CONTEXT_H

typedef struct {
    u32 fr[16], xf[16], gs[7], ro[4], lo[4], t, gbr, sr, fpscr;
} Sh4Context;

void sh4_context_save(Sh4Context *c);
void sh4_context_load(const Sh4Context *c);

#endif
