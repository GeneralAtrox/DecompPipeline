/* System editor windows use the Saturn tile palette and the firmware font. */
#include <stdio.h>
#include <string.h>
#include "menu_state.h"
#include "scene.h"
#include "pal.h"
#include "backup_menu.h"
#include "editor_skin.h"

static const char *word(int id) { return pal_editor_string(prefs.language,id); }
static int width(const char *s) { return pal_editor_text(s,prefs.language==5,0,0,0,0); }
static void print_at(const char *s,int x,int y,int color)
{
    pal_editor_text(s,prefs.language==5,x,y,window_color[color],1);
}
static void line(const char *s,int x,int y,int selected,int centered,int color)
{
    int w=width(s);
    if (centered) x-=w/2;
    if (selected) scene_box(x,y,w,16,0x984848);
    print_at(s,x,y,color);
}

static void window(int x,int y,int w,int h,int fill,int title)
{
    const u8 (*pattern)[9]=title ? bezel : border;
    u32 *out=scene_draw_pixels();
    for (int j=0;j<h;++j) {
        int v=j<h-1-j ? j : h-1-j;
        for (int i=0;i<w;++i) {
            int u=i<w-1-i ? i : w-1-i;
            int ink=pattern[v<8?v:8][u<8?u:8];
            if (!ink || x+i<5 || x+i>=325 || (unsigned)(y+j)>=SCENE_H) continue;
            u32 *dst=&out[(y+j)*SCENE_W+x+i];
            *dst=scene_blend(*dst,window_color[ink==(title?19:21)?fill:ink],23/32.f);
        }
    }
}
static void titlebar(const char *s,int y)
{
    int w=width(s)+17;
    window(165-w/2,y,w,24,19,1);
    line(s,165,y+4,0,1,2);
}
static void exit_button(int y,int active)
{
    int w=width(word(43))+17;
    window(165-w/2,y,w,32,20,0);
    line(word(43),165,y+8,active,1,2);
}
static void marker(int x,int y)
{
    scene_oval(x,y,4,4,0x8c7018);
    scene_oval(x-1,y-1,3,3,0xe8c840);
    scene_oval(x-2,y-2,1,1,0xffffc0);
}
static void message(char *out,size_t cap,const char *format,const char *value)
{
    const char *p=strstr(format,"%s");
    if (p) snprintf(out,cap,"%.*s%s%s",(int)(p-format),format,value,p+2);
    else snprintf(out,cap,"%s",format);
}

enum { MEM_HOME, MEM_LIST, MEM_CONFIRM, MEM_OVERWRITE, MEM_RESULT };
static int page, action, record, yes, notice;
static int device(void) { return action/3; }
static int enabled(int row)
{
    if (row==6) return 1;
    int d=row/3, count=backup_count(d);
    return count>=0 && (row%3==BACKUP_CLEAR || (count && (row%3!=BACKUP_COPY || backup_count(1-d)>=0)));
}
void memory_enter(void)
{
    backup_menu_open();
    page=MEM_HOME; action=0;
    while (!enabled(action)) ++action;
}
static int first_record(void) { return record/3*3; }
int memory_pointer(int x,int y)
{
    if (page==MEM_HOME) {
        for (int d=0;d<2;++d) {
            int at=y-(73+80*d);
            if (x>=27 && x<303 && at>=0 && at<54) {
                int row=d*3+at/18;
                if (enabled(row)) { action=row; return 1; }
            }
        }
        if (x>=141 && x<=189 && y>=208 && y<237) { action=6; return 1; }
    } else if (page==MEM_LIST) {
        int i=first_record()+(y-155)/17;
        if (y>=155 && y<206 && x>=24 && x<305 && i<backup_count(device())) { record=i; return 1; }
    } else if (page==MEM_RESULT) return x>=22 && x<308 && y>=24 && y<110;
    else if (y>=84 && y<105 && ((x>=67 && x<128)||(x>=176 && x<243))) {
        yes=x<150; return 1;
    }
    return 0;
}
int memory_input(int dx,int dy,int ok,int back)
{
    if (page==MEM_HOME) {
        if (dy) do { action=(action+dy+7)%7; } while (!enabled(action));
        if (back || (ok && action==6)) return 1;
        if (ok && enabled(action)) {
            record=yes=0;
            page=action%3==BACKUP_CLEAR ? MEM_CONFIRM : MEM_LIST;
        }
    } else if (page==MEM_LIST) {
        int n=backup_count(device()), next=record+dy+3*dx;
        if (next>=0 && next<n) record=next;
        if (back) page=MEM_HOME;
        else if (ok && record<n) { yes=0; page=MEM_CONFIRM; }
    } else if (page==MEM_RESULT) {
        if (ok || back) memory_enter();
    } else {
        if (dx) yes=dx<0;
        if (back || (ok && !yes)) page=action%3==BACKUP_CLEAR ? MEM_HOME : MEM_LIST;
        else if (ok) {
            int op=action%3;
            int r=backup_change(device(),op,record,page==MEM_OVERWRITE);
            if (r==BACKUP_EXISTS) { page=MEM_OVERWRITE; yes=0; }
            else {
                static const int success[]={26,32,35}, failed[]={27,33,36};
                notice=r==BACKUP_OK ? success[op] : r==BACKUP_FULL ? 29 : failed[op];
                page=MEM_RESULT;
            }
        }
    }
    return 0;
}

static void memory_editor(void)
{
    char text[256],name[12],comment[12],num[24];
    if (page==MEM_HOME) {
        titlebar(word(0),21);
        for (int d=0;d<2;++d) {
            int y=48+80*d;
            window(21,y,288,80,d?17:16,0);
            print_at(word(1+d),29,y+5,2);
            for (int op=0;op<3;++op) {
                int row=d*3+op,top=y+24+18*op;
                message(text,sizeof text,word(op==0 ? 4 : op==1 ? 7 : 8),word(14-d));
                if (row==action) scene_box(29,top,273,17,0x984040);
                line(text,165,top,0,1,enabled(row)?2:4);
            }
        }
        exit_button(207,action==6);
        return;
    }
    int d=device(),op=action%3,n=backup_count(d);
    backup_info(d,record,name,comment);
    const char *fmt=page==MEM_RESULT ? word(notice) : page==MEM_OVERWRITE ? word(28) :
                    page==MEM_LIST ? word(op==BACKUP_COPY?24:30) : word(op==BACKUP_CLEAR?34:op==BACKUP_COPY?25:31);
    message(text,sizeof text,fmt,op==BACKUP_CLEAR?word(13+d):name);
    window(21,24,288,86,31,0);
    char *next=strstr(text,"\\n");
    if (next) { *next=0; print_at(next+2,29,48,2); }
    print_at(text,29,32,2);
    if (page==MEM_CONFIRM || page==MEM_OVERWRITE) {
        line(word(11),96,86,yes,1,2); line(word(12),205,86,!yes,1,2);
    } else if (page==MEM_RESULT) line(word(10),165,86,1,1,2);
    titlebar(word(d+1),108);
    window(21,128,288,104,d?17:16,0);
    const int pos[]={37,85,165,253};
    for (int j=0;j<4;++j) print_at(word(16+j),pos[j],136,2);
    for (int i=first_record();i<n && i<first_record()+3;++i) {
        unsigned blocks=backup_info(d,i,name,comment);
        int y=155+17*(i%3);
        if (page==MEM_LIST && i==record) scene_box(29,y,270,16,0x984040);
        snprintf(num,sizeof num,"%d",i+1); print_at(num,37,y,2);
        print_at(name,85,y,2); print_at(comment,165,y,2);
        snprintf(num,sizeof num,"%u",blocks); print_at(num,253,y,2);
    }
    print_at(word(21),37,208,2);
    snprintf(num,sizeof num,"%u",backup_free(d)); print_at(num,253,208,2);
}

void system_editor(int view)
{
    scene_clear(0);
    for (int y=0;y<256;y+=16) {
        pal_sprite(PAL_SETTINGS_STRIPE,5,y,0,0);
        pal_sprite(PAL_SETTINGS_STRIPE,165,y,1,0);
    }
    if (view==MEMORY) { memory_editor(); return; }
    if (view<CLOCK) {
        static const int ids[]={38,39,41,40};
        titlebar(word(37),29); window(53,64,224,112,21,0);
        for (int i=0;i<4;++i) line(word(ids[i]),165,73+27*i,view==SETTINGS+i,1,2);
        exit_button(184,view==13);
        pal_sprite(PAL_VERSION,221,224,0,0);
    } else if (view<LANGUAGE) {
        titlebar(word(44),29); window(37,64,256,96,22,0);
        int jp=prefs.language==5;
        const int positions[]={jp?69:101,149,197,197,245};
        for (int i=0;i<5;++i) {
            int f=settings_clock_field(CLOCK+i), v=settings_clock_value(f);
            if (jp && f==3) v=(v+11)%12+1;
            int n=f==2?4:2, x=positions[i], y=i<3?80:128;
            if (view==CLOCK+i) scene_box(x,y,16*n,16,0x984848);
            for (int j=n-1;j>=0;--j) {
                char glyph[]="\x82\x4f";
                glyph[1]=(char)(0x4f+v%10);
                if (v || j==n-1 || f==4) pal_editor_text(glyph,1,x+16*j,y,window_color[2],1);
                v/=10;
            }
            if (view==CLOCK+i) {
                int center=x+8*n;
                for (int row=0;row<6;++row) {
                    scene_box(center-row,y-8+row,2*row+1,1,0xe0d000);
                    scene_box(center-row,y+23-row,2*row+1,1,0xe0d000);
                }
            }
        }
        print_at(word(45),133,80,2); print_at(word(46),181,80,2); print_at(word(50),229,128,2);
        if (jp) print_at(word(settings_clock_value(3)<12?48:49),163,128,2);
        exit_button(184,view==CLOCK+5);
    } else if (view<OTHER) {
        static const char *const names[]={"English","Fran\347ais","Italiano","Deutsch","Espa\361ol","\223\372\226\173\214\352"};
        titlebar(word(51),21); window(21,48,288,80,23,0); window(21,130,288,62,22,0);
        for (int i=0;i<6;++i) {
            int x=53+128*(i/3),y=56+24*(i%3);
            int jp=i==5;
            int w=pal_editor_text(names[i],jp,0,0,0,0);
            if (view==LANGUAGE+i) scene_box(x,y,w,16,0x984848);
            pal_editor_text(names[i],jp,x,y,0xc8c8c8,1);
            if (i==prefs.language) marker(x-9,y+8);
        }
        static const int language_name[]={71,73,75,72,74,70};
        int preview=view==LANGUAGE+6 ? prefs.language : view-LANGUAGE;
        char text[256]; message(text,sizeof text,word(52),word(language_name[preview]));
        print_at(text,29,137,2); exit_button(200,view==LANGUAGE+6);
    } else {
        titlebar(word(59),29); window(21,64,288,132,31,0);
        int values[]={prefs.labels_off,prefs.mono,prefs.silent};
        for (int i=0;i<3;++i) {
            int y=72+i*40,id=60+i*3;
            line(word(id),45,y,view==OTHER+i,0,3);
            print_at(word(id+1),53,y+20,2); print_at(word(id+2),181,y+20,2);
            marker(values[i]?173:45,y+28);
        }
        exit_button(200,view==OTHER+3);
    }
}
