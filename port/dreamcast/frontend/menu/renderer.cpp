#include "renderer.hpp"
#include "submenus.hpp"
#include <windows.h>
#include <GL/gl.h>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <vector>

extern "C" IMAGE_DOS_HEADER __ImageBase;
namespace dc_menu {
namespace {
struct Vertex { float xyz[3], normal[3]; GLubyte rgba[4]; };
static_assert(sizeof(Vertex)==28);
struct Part { const Vertex* mesh; GLsizei count; const float* matrices; };
std::vector<std::array<GLubyte,4>> shades;
std::array<std::vector<Part>,4> parts;
GLuint logo, clouds, digits;
std::array<GLuint,4> labels{}, buttons{};
std::array<std::array<float,2>,4> origins;

GLuint texture(const void* pixels,int w,int h,GLenum format=GL_RGBA,GLint filter=GL_LINEAR) {
    GLuint id;
    glGenTextures(1,&id); glBindTexture(GL_TEXTURE_2D,id);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,filter);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,filter);
    constexpr GLint clampToEdge=0x812F;
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,clampToEdge);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,clampToEdge);
    glTexImage2D(GL_TEXTURE_2D,0,format,w,h,0,format,GL_UNSIGNED_BYTE,pixels);
    return id;
}
void quad(float x,float y,float w,float h,float u=1,float v=1) {
    glBegin(GL_QUADS);
    glTexCoord2f(0,0);glVertex2f(x,y);glTexCoord2f(u,0);glVertex2f(x+w,y);
    glTexCoord2f(u,v);glVertex2f(x+w,y+h);glTexCoord2f(0,v);glVertex2f(x,y+h);
    glEnd();
}
void ortho(float left,float right,float bottom,float top) {
    glMatrixMode(GL_PROJECTION);glLoadIdentity();glOrtho(left,right,bottom,top,-120,120);
    glMatrixMode(GL_MODELVIEW);glLoadIdentity();
}
struct CloudPoint { float base[4], cosine[4], sine[4]; };
struct CloudMotion { CloudPoint floor[13][13], sky[16][16]; };
const CloudMotion* motion;
struct FacePoint { float x,y; GLubyte rgba[4]; };
struct ButtonArt {
    FacePoint face[18],rim[38];
    float labelX,labelY;
    GLubyte lettering[32*128*2];
};
struct Surface { ButtonArt button[4]; GLubyte digits[64*64]; };
const Surface* surfaceArt;
std::array<int,4> displayedFrames{};
static_assert(sizeof(Surface)==39584 && sizeof(CloudMotion)==20400);

struct Viewport {
    int w,h,left,bottom;
    Viewport(int width,int height):w(std::min(width,height*4/3)),h(w*3/4),
        left((width-w)/2),bottom((height-h)/2){}
};
struct Point {float x,y;};
bool insideTriangle(Point p,Point a,Point b,Point c){
    auto edge=[](Point a,Point b,Point p){return (b.x-a.x)*(p.y-a.y)-(b.y-a.y)*(p.x-a.x);};
    float area=edge(a,b,c);
    if(area==0)return false;
    float ab=edge(a,b,p),bc=edge(b,c,p),ca=edge(c,a,p);
    return area>0 ? ab>=0&&bc>=0&&ca>=0 : ab<=0&&bc<=0&&ca<=0;
}
template<size_t N> bool hitsStrip(Point p,const FacePoint (&v)[N]){
    for(size_t i=2;i<N;++i)
        if(insideTriangle(p,{v[i-2].x,v[i-2].y},{v[i-1].x,v[i-1].y},{v[i].x,v[i].y}))return true;
    return false;
}
bool hitsIcon(Point p,int item){
    for(const auto& part:parts[item]){
        const float* m=part.matrices+displayedFrames[item]*16;
        auto project=[m](const Vertex& vertex){
            const float* v=vertex.xyz;
            auto axis=[&](int i){return m[i]*v[0]+m[i+4]*v[1]+m[i+8]*v[2]+m[i+12];};
            const float zoom=4000.f/(339.84375f-axis(2));
            return Point{320+zoom*axis(0),240-zoom*axis(1)};
        };
        for(int i=0;i+2<part.count;i+=3)
            if(insideTriangle(p,project(part.mesh[i]),project(part.mesh[i+1]),project(part.mesh[i+2])))return true;
    }
    return false;
}

template<size_t N>
void cloudGrid(const CloudPoint (&grid)[N][N],unsigned phase) {
    const double angle=(phase & 65535)*(6.283185307179586/65536);
    const float c=float(std::cos(angle)), s=float(std::sin(angle));
    struct Vertex2D { float x,y,q; GLubyte alpha; } vertices[N][N];
    for(size_t x=0;x<N;++x) for(size_t y=0;y<N;++y){
        const auto& p=grid[x][y];
        auto channel=[&](int i){return p.base[i]+p.cosine[i]*c+p.sine[i]*s;};
        const float q=1/channel(2);
        vertices[x][y]={channel(0)*q,channel(1)*q,q,GLubyte(std::clamp(channel(3),0.f,255.f))};
    }
    for(size_t x=0;x+1<N;++x){
        glBegin(GL_TRIANGLE_STRIP);
        for(size_t y=0;y<N;++y) for(size_t col=x;col<=x+1;++col){
            const auto& p=vertices[col][y];
            glColor4ub(255,255,255,p.alpha);
            glTexCoord4f(col*p.q/(N-1),y*p.q/(N-1),0,p.q);
            glVertex2f(p.x,p.y);
        }
        glEnd();
    }
}
void buildSurfaces(const Surface& s) {
    digits=texture(s.digits,64,64,GL_ALPHA,GL_NEAREST);
    for(int i=0;i<4;++i){
        const auto& b=s.button[i];
        labels[i]=texture(b.lettering,128,32,GL_LUMINANCE_ALPHA,GL_NEAREST);
        buttons[i]=glGenLists(1);glNewList(buttons[i],GL_COMPILE);
        glBegin(GL_TRIANGLE_STRIP);
        for(const auto& p:b.face){glColor4ubv(p.rgba);glVertex2f(p.x,p.y);}
        glEnd();glBegin(GL_TRIANGLE_STRIP);
        for(const auto& p:b.rim){glColor4ubv(p.rgba);glVertex2f(p.x,p.y);}
        glEnd();glEndList();
        origins[i]={b.labelX,b.labelY};
    }
}
void drawIcon(const std::vector<Part>& icon,int frame,float y,float z){
    // Resolve the nearest surface before blending the icon with the moving background.
    for(int pass=0;pass<2;++pass){
        const bool paint=pass!=0;
        glColorMask(paint,paint,paint,paint);glDepthFunc(paint?GL_EQUAL:GL_LESS);
        if(paint)glEnableClientState(GL_COLOR_ARRAY);
        for(const Part& part:icon){
            if(!part.count)continue;
            const float* m=part.matrices+frame*16;
            glLoadIdentity();glTranslatef(0,y,-339.84375f+z);glMultMatrixf(m);
            glVertexPointer(3,GL_FLOAT,sizeof(Vertex),part.mesh->xyz);
            if(paint){
                for(int j=0;j<part.count;++j){
                    const auto& v=part.mesh[j];const float* n=v.normal;
                    float light=.5f+.3f*std::max(0.f,m[2]*n[0]+m[6]*n[1]+m[10]*n[2]);
                    for(int c=0;c<3;++c)shades[j][c]=GLubyte(std::min(255.f,v.rgba[c]*light));
                    shades[j][3]=GLubyte(v.rgba[3]*152/255);
                }
                glColorPointer(4,GL_UNSIGNED_BYTE,0,shades.data());
            }
            glDrawArrays(GL_TRIANGLES,0,part.count);
        }
        if(paint)glDisableClientState(GL_COLOR_ARRAY);
    }
}
}
bool initRenderer() {
    const auto module=reinterpret_cast<HMODULE>(&__ImageBase);
    auto resource=FindResourceW(module,L"DC_MENU_ART",RT_RCDATA);
    auto p=static_cast<const unsigned char*>(LockResource(LoadResource(module,resource)));
    if (!p) return false;
    auto end=p+SizeofResource(module,resource);
    auto count=[&](){unsigned n=0; if(end-p>=4){std::memcpy(&n,p,4);p+=4;} return n;};
    for(auto& item:parts){
        unsigned nodes=count();if(nodes==0||nodes>5)return false;
        for(unsigned j=0;j<nodes;++j){
            unsigned n=count();
            if(n>10000 || size_t(end-p)<sizeof(Vertex)*n+61*64)return false;
            auto vertices=reinterpret_cast<const Vertex*>(p);p+=sizeof(Vertex)*n;
            item.push_back({vertices,GLsizei(n),reinterpret_cast<const float*>(p)});
            if(shades.size()<n)shades.resize(n);
            p+=61*64;
        }
    }
    if(end-p!=4*(128*32+64*64))return false;
    logo=texture(p,128,32);clouds=texture(p+128*32*4,64,64);
    auto surface=FindResourceW(module,L"DC_MENU_SURFACE",RT_RCDATA);
    if(!surface || SizeofResource(module,surface)!=sizeof(Surface))return false;
    auto art=static_cast<const Surface*>(LockResource(LoadResource(module,surface)));
    if(!art)return false;
    surfaceArt=art;
    auto waves=FindResourceW(module,L"DC_MENU_CLOUD_MOTION",RT_RCDATA);
    if(!waves || SizeofResource(module,waves)!=sizeof(CloudMotion))return false;
    motion=static_cast<const CloudMotion*>(LockResource(LoadResource(module,waves)));
    if(!motion)return false;
    buildSurfaces(*art);
    return submenus::load();
}
void render(const Scene& scene,int width,int height,double seconds){
    glClearColor(.07f,.09f,.15f,1);glClear(GL_COLOR_BUFFER_BIT|GL_DEPTH_BUFFER_BIT);
    Viewport viewport(width,height);
    if(!viewport.h)return;
    glViewport(viewport.left,viewport.bottom,viewport.w,viewport.h);
    ortho(0,640,480,0);glDisable(GL_DEPTH_TEST);glDisable(GL_LIGHTING);
    glBegin(GL_QUAD_STRIP);
    glColor3ub(176,208,208);glVertex2i(0,0);glVertex2i(640,0);
    glColor3ub(64,96,192);glVertex2i(0,480);glVertex2i(640,480);glEnd();
    glEnable(GL_BLEND);glBlendFunc(GL_SRC_ALPHA,GL_ONE_MINUS_SRC_ALPHA);
    glEnable(GL_TEXTURE_2D);glBindTexture(GL_TEXTURE_2D,clouds);
    const unsigned tick=unsigned(std::fmod(std::max(0.,seconds)*(60000./1001.),65536.));
    cloudGrid(motion->floor,tick*125);cloudGrid(motion->sky,tick*16);
    glDisable(GL_TEXTURE_2D);
    if(scene.open){submenus::draw(scene,seconds,digits);glDisable(GL_BLEND);return;}
    glColor3ub(180,177,180);quad(0,0,640,62);
    glEnable(GL_TEXTURE_2D);glBindTexture(GL_TEXTURE_2D,logo);
    glColor3ub(180,180,180);quad(26.68f,27.14f,140.78f,34.85f);
    glColor3ub(0,0,0);
    submenus::timestamp(scene.clock(seconds),scene.language,digits,436.5454f,45.4546f,11,16);
    glDisable(GL_BLEND);
    // The captured projection has a 4000-pixel focal length and a 339.84375-unit eye distance.
    glMatrixMode(GL_PROJECTION);glLoadIdentity();glFrustum(-24,24,-18,18,300,400);
    glMatrixMode(GL_MODELVIEW);glEnable(GL_DEPTH_TEST);glEnableClientState(GL_VERTEX_ARRAY);
    glEnable(GL_BLEND);
    for(int i=0;i<4;++i){
        int frame=scene.pose(Item(i),seconds);
        displayedFrames[i]=frame;
        // Draw the farther of the two translucent BIOS layers first.
        drawIcon(parts[i],frame,.1171875f,-.0390625f);
        drawIcon(parts[i],frame,0,0);
    }
    glDepthFunc(GL_LESS);glDisableClientState(GL_VERTEX_ARRAY);glDisable(GL_DEPTH_TEST);
    ortho(0,640,480,0);
    glEnable(GL_BLEND);
    for(int i=0;i<4;++i) glCallList(buttons[i]);
    if(scene.language==1){
        glEnable(GL_TEXTURE_2D);glColor3ub(255,255,255);
        for(int i=0;i<4;++i){glBindTexture(GL_TEXTURE_2D,labels[i]);quad(origins[i][0],origins[i][1],128,32);}
        glDisable(GL_TEXTURE_2D);
    }else submenus::homeLabels(scene.language);
    glDisable(GL_BLEND);
}
int pointerTarget(const Scene& scene,int width,int height,int clientX,int clientY){
    Viewport viewport(width,height);
    int x=clientX-viewport.left,y=clientY-(height-viewport.h-viewport.bottom);
    if(x<0||y<0||x>=viewport.w||y>=viewport.h)return NoHit;
    Point p{(x+.5f)*640/viewport.w,(y+.5f)*480/viewport.h};
    if(scene.page!=Page::Home)return submenus::hitTest(scene,p.x,p.y);
    for(int i=0;i<4;++i){
        const auto& b=surfaceArt->button[i];
        if(hitsStrip(p,b.face)||hitsStrip(p,b.rim)||hitsIcon(p,i))return i;
    }
    return NoHit;
}
bool selectTarget(Scene& scene,int target,double seconds){
    if(target<0)return false;
    if(scene.page==Page::Home){
        if(scene.focus==Item(target))return false;
        scene.focus=Item(target);
        scene.selectedAt=seconds;
    }else{
        if(scene.cursor==target)return false;
        if(scene.page==Page::Cards&&target<2)scene.slot=target;
        if(scene.page==Page::Settings&&target==5)scene.setting=scene.cursor;
        scene.cursor=target;
    }
    return true;
}
void activateTarget(Scene& scene,int target,double seconds){
    if(target==NoHit)return;
    if(target==DateUp||target==DateDown){
        scene.input(target==DateUp?Input::Up:Input::Down,seconds);
    }else if(target==IconsUp||target==IconsDown){
        const int old=scene.iconTop;
        scene.iconTop=std::clamp(old+(target==IconsUp?-1:1),0,Scene::iconCount/4-4);
        if(scene.cursor<Scene::iconCount)scene.cursor+=(scene.iconTop-old)*4;
    }else {
        selectTarget(scene,target,seconds);
        scene.input(Input::Confirm,seconds);
    }
}
void releaseRenderer(){
    for(auto& item:parts)item.clear();
    for(GLuint button:buttons)glDeleteLists(button,1);
    glDeleteTextures(4,labels.data());glDeleteTextures(1,&digits);
    submenus::release();glDeleteTextures(1,&logo);glDeleteTextures(1,&clouds);
}
}
