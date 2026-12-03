#include "submenus.hpp"
#include "renderer.hpp"
#include <windows.h>
#include <compressapi.h>
#include <GL/gl.h>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <map>
#include <string>
#include <vector>

extern "C" IMAGE_DOS_HEADER __ImageBase;
namespace dc_menu::submenus {
namespace {
struct Layer { GLuint list; std::array<unsigned short,30> rightEdge{}; };
std::map<std::string,Layer,std::less<>> layers;
std::vector<GLuint> textures;
void layer(const char* name){
    const auto found=layers.find(name);
    if(found!=layers.end()){glColor4ub(255,255,255,255);glCallList(found->second.list);}
}
void variant(const char* name,int i){
    char key[40];std::snprintf(key,sizeof key,"%s%d",name,i);layer(key);
}
void rectangle(float x,float y,float w,float h){
    glBegin(GL_QUADS);glVertex2f(x,y);glVertex2f(x+w,y);glVertex2f(x+w,y+h);glVertex2f(x,y+h);glEnd();
}
void focus(float x,float y,double seconds){
    const float pulse=float(.5+.5*std::cos(seconds*6.2831853));
    glColor4f(.78f,.78f,.02f,.48f+.4f*pulse);
    glBegin(GL_TRIANGLE_FAN);glVertex2f(x,y);
    for(int n=0;n<=24;++n){
        const float a=float(n)*6.2831853f/24;
        glVertex2f(x+22*std::cos(a)+5*std::sin(a),y-19*std::sin(a));
    }
    glEnd();
}
void outline(float x,float y,float w,float h){
    glColor3ub(240,216,60);rectangle(x,y,w,2);rectangle(x,y+h-2,w,2);
    rectangle(x,y,2,h);rectangle(x+w-2,y,2,h);
}
// Clip a layer in logical coordinates, independently of the host viewport.
void slice(const char* name,int id,int x,int y,int w,int h){
    GLint vp[4];glGetIntegerv(GL_VIEWPORT,vp);
    int l=vp[0]+x*vp[2]/640,r=vp[0]+(x+w)*vp[2]/640;
    int b=vp[1]+(480-y-h)*vp[3]/480,t=vp[1]+(480-y)*vp[3]/480;
    glEnable(GL_SCISSOR_TEST);glScissor(l,b,r-l,t-b);variant(name,id);glDisable(GL_SCISSOR_TEST);
}
void monoIcon(int id,float x,float y,float size){
    glColor3ub(192,197,92);rectangle(x,y,size,size);
    glPushMatrix();glTranslatef(x,y,0);glScalef(size/32,size/32,1);variant("icon",id);glPopMatrix();
}
constexpr unsigned palette[]{
    0xbcbcbc,0x087b39,0x282828,0xb90000,0xbabc00,0x0000b8,0x21b82f,0x609dba,
    0xae0058,0x769c7d,0xac9d88,0x402008,0x5c4800,0x490000,0xbabc77,0x0077aa,
    0xb03438,0xb87b9e,0x676287,0x080066,0xb57b68,0xb76b12,0x887900,0xa900ad,
    0x888888,0x580055,0x003d16,0x655137,0x3218a3,0x649900,0x990022,0x000000};
void card(const Card& c,float x,float y,float size){
    const unsigned rgb=palette[c.colour];
    glPushMatrix();glTranslatef(x-7*size/64,y-14*size/64,0);glScalef(size/64,size/64,1);
    auto shell=layers.find("shell");
    if(shell!=layers.end()){
        glColor4ub(rgb>>16,(rgb>>8)&255,rgb&255,c.transparent?130:255);glCallList(shell->second.list);
        layer("cardbuttons");
    }
    glPopMatrix();
    monoIcon(c.icon,x,y,size);
}
}

bool load(){
    const auto mod=reinterpret_cast<HMODULE>(&__ImageBase);
    auto res=FindResourceW(mod,L"DC_SUBMENUS",RT_RCDATA);
    if(!res)return false;
    const auto bytes=SizeofResource(mod,res);
    auto blob=static_cast<const unsigned char*>(LockResource(LoadResource(mod,res)));
    if(!blob || bytes<8)return false;
    unsigned size;std::memcpy(&size,blob,4);if(size<8||size>64*1024*1024)return false;
    std::vector<unsigned char> raw(size);
    DECOMPRESSOR_HANDLE decoder;SIZE_T written=0;
    if(!CreateDecompressor(COMPRESS_ALGORITHM_LZMS,nullptr,&decoder))return false;
    BOOL ok=Decompress(decoder,blob+4,bytes-4,raw.data(),size,&written);CloseDecompressor(decoder);
    if(!ok||written!=size)return false;
    const auto* p=raw.data();const auto* end=p+size;
    auto take=[&](auto& value){if(size_t(end-p)<sizeof value)return false;
        std::memcpy(&value,p,sizeof value);p+=sizeof value;return true;};
    unsigned tiles,count;
    if(!take(tiles)||!take(count)||tiles>65535||tiles*1024u>size_t(end-p))return false;
    // Each texture is 256x256, including on the Windows OpenGL 1.1 software renderer.
    textures.resize((tiles+255)/256);glGenTextures(GLsizei(textures.size()),textures.data());
    std::vector<unsigned char> atlas(256*256*4);
    std::vector<unsigned char> inkWidth(tiles);
    for(unsigned page=0;page<textures.size();++page){
        for(unsigned i=0;i<256&&page*256+i<tiles;++i){
            auto& ink=inkWidth[page*256+i];
            for(unsigned row=0;row<16;++row){
                for(int x=15;x>=ink;--x)if(p[4*x+3]){ink=static_cast<unsigned char>(x+1);break;}
                std::memcpy(&atlas[((i/16*16+row)*256+i%16*16)*4],p,64);p+=64;
            }
        }
        glBindTexture(GL_TEXTURE_2D,textures[page]);
        glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);
        glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);
        glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,256,256,0,GL_RGBA,GL_UNSIGNED_BYTE,atlas.data());
    }
    for(unsigned i=0;i<count;++i){
        char key[32];unsigned n;
        if(!take(key)||!std::memchr(key,0,sizeof key)||!take(n)||n>1200||n*4>size_t(end-p))return false;
        GLuint list=glGenLists(1);if(!list)return false;
        auto& layer=layers.emplace(key,Layer{list}).first->second;
        glNewList(list,GL_COMPILE);glEnable(GL_TEXTURE_2D);
        int bound=-1;
        for(unsigned j=0;j<n;++j){
            unsigned short tile,cell;take(tile);take(cell);
            if(tile>=tiles||cell>=1200){if(bound>=0)glEnd();glEndList();return false;}
            // Keep the visible label width so translated options have matching click targets.
            auto& right=layer.rightEdge[cell/40];
            right=std::max(right,static_cast<unsigned short>((cell%40)*16+inkWidth[tile]));
            int page=tile/256;
            if(page!=bound){if(bound>=0)glEnd();glBindTexture(GL_TEXTURE_2D,textures[page]);glBegin(GL_QUADS);bound=page;}
            float x=float(cell%40*16),y=float(cell/40*16),u=tile%16/16.f,v=(tile/16%16)/16.f;
            glTexCoord2f(u,v);glVertex2f(x,y);glTexCoord2f(u+1/16.f,v);glVertex2f(x+16,y);
            glTexCoord2f(u+1/16.f,v+1/16.f);glVertex2f(x+16,y+16);glTexCoord2f(u,v+1/16.f);glVertex2f(x,y+16);
        }
        if(bound>=0)glEnd();glDisable(GL_TEXTURE_2D);glEndList();
    }
    return p==end;
}
void release(){
    for(const auto& v:layers)glDeleteLists(v.second.list,1);layers.clear();
    glDeleteTextures(GLsizei(textures.size()),textures.data());textures.clear();
}
void homeLabels(int language){variant("thome",language);}
void timestamp(const std::tm& t,int lang,unsigned digits,float x,float y,float advance,float height){
    char buf[40];int d=t.tm_mday,m=t.tm_mon+1,year=t.tm_year+1900;
    if(lang==0)std::snprintf(buf,sizeof buf,"%04d/%02d/%02d",year,m,d);
    else if(lang==2)std::snprintf(buf,sizeof buf,"%02d.%02d.%04d",d,m,year);
    else std::snprintf(buf,sizeof buf,"%02d/%02d/%04d",lang==1?m:d,lang==1?d:m,year);
    std::snprintf(buf+10,sizeof(buf)-10," %02d:%02d",t.tm_hour,t.tm_min);
    glEnable(GL_TEXTURE_2D);glBindTexture(GL_TEXTURE_2D,digits);
    for(const char* c=buf;*c;++c,x+=advance){
        if(*c=='.'){glDisable(GL_TEXTURE_2D);rectangle(x+advance*.4f,y+height*.8f,2,2);glEnable(GL_TEXTURE_2D);continue;}
        const char alphabet[]="0123456789/: ";const char* glyph=std::strchr(alphabet,*c);if(!glyph)continue;
        int i=int(glyph-alphabet);float u=i%4*.25f,v=i/4*.25f;
        glBegin(GL_QUADS);
        glTexCoord2f(u,v);glVertex2f(x,y);glTexCoord2f(u+11.f/64,v);glVertex2f(x+advance,y);
        glTexCoord2f(u+11.f/64,v+.25f);glVertex2f(x+advance,y+height);glTexCoord2f(u,v+.25f);glVertex2f(x,y+height);
        glEnd();
    }
    glDisable(GL_TEXTURE_2D);
}

namespace {
float dateArrowX(int language,int field){
    constexpr float fields[][5]={{180,240,273,310,340},{168,202,252,299,333}};
    return fields[language!=0][field];
}
}
int hitTest(const Scene& s,float x,float y){
    auto box=[&](float left,float top,float width,float height){
        return x>=left&&x<left+width&&y>=top&&y<top+height;
    };
    auto oval=[&](float cx,float cy,float rx,float ry){
        float dx=(x-cx)/rx,dy=(y-cy)/ry;return dx*dx+dy*dy<=1;
    };
    // The coloured marker and its caption form one option. Ignore other rows,
    // instructions, and controls that are visible behind the current dialog.
    auto option=[&](float cx,float cy,const char* name,int variant){
        if(std::abs(y-cy)>20)return false;
        if(oval(cx,cy,24,20))return true;
        char key[40];std::snprintf(key,sizeof key,"%s%d",name,variant);
        auto it=layers.find(key);
        return it!=layers.end()&&x>=cx&&x<it->second.rightEdge[int(cy)/16]+1;
    };
    int lang=s.language;
    switch(s.page){
    case Page::Play:case Page::ClockDone:
        if(oval(320,301,24,21))return 0;
        break;
    case Page::Cards:
        for(int i=0;i<2;++i)
            if(box(180,203+130*i,79,116)||oval(142,286+124*i,27,22))return i;
        if(box(49,367,61,59))return 2;
        break;
    case Page::Contents:
        if(oval(146,158,30,30))return 0;
        if(box(46,367,59,59))return 1;
        break;
    case Page::All:
        if(option(126,239,"tall",lang))return 1;
        if(option(126,297,"tall",lang))return 2;
        break;
    case Page::Reset:
        for(int i=0;i<2;++i)if(option(291,215+53*i,"treset",lang))return i;
        break;
    case Page::Icon:case Page::Colour:{
        const bool icon=s.page==Page::Icon;
        const int count=icon?Scene::iconCount:32;
        const char* labels=icon?"iconslabels":"colourslabels";
        for(int i=0;i<(icon?16:32);++i){
            if(icon&&box(284+i%4*56,188+i/4*56,32,32))return s.iconTop*4+i;
            if(!icon&&box(304+i%4*44,171+i/4*24,32,16))return i;
        }
        if(icon){
            if(s.iconTop>0&&box(372,156,25,26))return IconsUp;
            if(s.iconTop<Scene::iconCount/4-4&&box(372,394,25,26))return IconsDown;
        }else if(box(311,380,166,25))return 34;
        if(option(180,343,labels,lang))return count;
        if(option(180,394,labels,lang))return count+1;
        break;
    }
    case Page::Format:
        for(int i=0;i<2;++i)if(option(344,268+i*54,"formatlabels",lang))return i;
        break;
    case Page::Music:
        if(box(68,380,60,59))return 0;
        for(int i=1;i<6;++i)if(oval(183+(i-1)*90.5f,409,43,22))return i;
        break;
    case Page::Settings:{
        constexpr int tops[]{52,129,209,286};
        for(int i=0;i<4;++i)
            if(box(67,tops[i],555,54)||oval(67,tops[i]+27,27,27))return i;
        if(box(187,340,435,94))return 4;
        if(box(90,373,60,59))return 5;
        break;
    }
    case Page::Language:
        for(int i=0;i<7;++i)if(option(265,139+i*42.6f,"langchoice",lang*7+s.cursor))return i;
        break;
    case Page::Date:{
        if(s.cursor<5){
            float cx=dateArrowX(lang,s.cursor);
            if(y>=257&&y<=279&&std::abs(x-cx)<=(y-257)*10/22)return DateUp;
            if(y>=312&&y<=333&&std::abs(x-cx)<=(333-y)*10/21)return DateDown;
        }
        int col=0;
        for(int i=0;i<5;++i){
            int length=s.dateField(i)==2?4:2;
            if(box(156+11.8f*col,282,11.8f*length,23))return i;
            col+=length+1;
        }
        for(int i=0;i<2;++i)if(option(414,268+i*61,"tdate",lang))return 5+i;
        break;
    }
    case Page::Sound:case Page::AutoStart:{
        const bool sound=s.page==Page::Sound;
        for(int i=0;i<3;++i)
            if(option(sound?288:227,(sound?214:227)+i*(sound?50:49),
                      sound?"soundchoice":"autochoice",lang*3+s.cursor))return i;
        break;
    }
    case Page::CardClock:
        for(int i=0;i<2;++i)if(option(414,268+i*61,"tadjust",lang))return i;
        break;
    case Page::Home:break;
    }
    return NoHit;
}
void draw(const Scene& s,double seconds,unsigned digits){
    const int sel=s.cursor,lang=s.language;
    auto words=[&](const char* key){variant(key,lang);};
    auto time=[&](const std::tm& t,float x,float y){
        glColor3ub(216,216,210);timestamp(t,lang,digits,x,y,11.8f,23);
    };
    if(s.page==Page::Play){layer("play");focus(320,301,seconds);words("tplay");return;}
    if(s.page==Page::Music){
        variant("music",sel);
        return;
    }
    if(s.page==Page::Cards){
        variant("cards",sel);
        slice("tcards",lang,0,0,640,124);
        if(sel<2){
            slice("tcards",lang,0,124,640,116);variant("cardid",sel);
        }
        for(int i=0;i<2;++i)if(s.cards[i].icon!=5||s.cards[i].colour!=0||s.cards[i].transparent)
            card(s.cards[i],188,216+130.f*i,64);
        return;
    }
    if(s.focus==Item::File){
        const bool wizard=s.page==Page::Icon||s.page==Page::Colour||s.page==Page::Format;
        if(wizard){
            const bool icons=s.page==Page::Icon,colors=s.page==Page::Colour;
            const char* name=icons?"icons":colors?"colours":"format";
            variant(name,lang);variant("deviceid",s.slot);
            if(icons||colors){
                int n=icons?Scene::iconCount:32;
                if(icons){
                    for(int i=0;i<16;++i)monoIcon(s.iconTop*4+i,284.f+i%4*56,188.f+i/4*56,32);
                }
                if(sel<n){
                    if(icons)outline(281.f+(sel%4)*56,185.f+(sel/4-s.iconTop)*56,38,38);
                    else outline(301.f+sel%4*44,168.f+sel/4*24,38,22);
                }else if(sel==34&&!icons)outline(308,379,28,28);
                else focus(180,sel==n?343:394,seconds);
                if(colors&&s.draftCard.transparent){glColor3ub(225,225,214);rectangle(317,387,11,11);}
                card(s.draftCard,181,181,64);
            }else{focus(344,sel==0?268:322,seconds);card(s.draftCard,207,237,64);}
            slice(icons?"iconslabels":colors?"colourslabels":"formatlabels",lang,100,icons||colors?318:240,350,96+(icons||colors?0:18));
            return;
        }
        variant("contents",s.page==Page::Contents?sel:0);
        if(s.page==Page::Reset){words("question");slice("tcontents",lang,0,138,640,342);}
        else words("tcontents");
        variant("deviceid",s.slot);
        if(s.cards[s.slot].icon!=5||s.cards[s.slot].colour!=0||s.cards[s.slot].transparent)card(s.cards[s.slot],46,136,64);
        if(s.page==Page::All){layer("all");focus(126,sel==1?239:297,seconds);words("tall");}
        if(s.page==Page::Reset){layer("reset");focus(291,sel==0?215:268,seconds);words("treset");}
        return;
    }
    variant("gsettings",s.page==Page::Settings?sel:s.setting);
    words("settings");words(s.mono?"mono":"stereo");words(s.autoStart?"on":"off");
    const auto current=s.clock(seconds);time(current,266,143);
    switch(s.page){
    case Page::Language:
        layer("lang");focus(265,139+42.6f*sel,seconds);
        variant("langchoice",lang*7+sel);
        break;
    case Page::Date:{
        layer("date");
        if(sel<5){
            float x=dateArrowX(lang,sel);glColor3ub(45,130,82);glBegin(GL_TRIANGLES);
            glVertex2f(x,257);glVertex2f(x-10,279);glVertex2f(x+10,279);
            glVertex2f(x,333);glVertex2f(x-10,312);glVertex2f(x+10,312);glEnd();
        }else focus(414,sel==5?268:329,seconds);
        words("tdate");time(s.draftTime,156,282);break;
    }
    case Page::Sound:case Page::AutoStart:{
        const bool sound=s.page==Page::Sound;layer(sound?"sound":"auto");
        focus(sound?288.f:227.f,(sound?214.f:227.f)+sel*(sound?50.f:49.f),seconds);
        variant(sound?"soundchoice":"autochoice",lang*3+sel);
        break;
    }
    case Page::CardClock:case Page::ClockDone:
        layer("adjust");focus(414,s.page==Page::ClockDone||sel==0?268:329,seconds);
        words("tadjust");time(current,156,293);
        if(s.page==Page::ClockDone){layer("done");focus(320,301,seconds);words("tdone");}
        break;
    default:break;
    }
}
}
