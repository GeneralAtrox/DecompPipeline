/* --survey 1: the boot survey (runtime/survey.c). Off by default; off, nothing here runs and no line is logged. */
#ifndef PORT_SURVEY_H
#define PORT_SURVEY_H

#include "rd_rt.h"

extern int g_survey;
int survey_option(const char *arg, const char *value);
void survey_start(void);  /* after dispatch_install, on the game thread */
u32 survey_stub(u32 addr, const char *name, int first); /* port_stub.c, survey on: r0 the stub returns */
void survey_stop(void);   /* port_exit, first */
void survey_report(void); /* port_exit */

#endif
