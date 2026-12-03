#include "renderer.hpp"
#include "submenus.hpp"
#include <windows.h>
#include "canvas.hpp"
#include <array>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <vector>

extern "C" IMAGE_DOS_HEADER __ImageBase;
namespace dc_menu {
namespace {
struct Vertex { float xyz[3], normal[3]; unsigned char rgba[4]; };
static_assert(sizeof(Vertex)==28);
struct Part { const Vertex* mesh; int count; const float* matrices; };
std::vector<DrawVertex> projected;
std::array<std::vector<Part>,4> parts;
unsigned logo, clouds, digits;
std::array<unsigned,4> labels{};


struct CloudPoint { float base[4], cosine[4], sine[4]; };
struct CloudMotion { CloudPoint floor[13][13], sky[16][16]; };
const CloudMotion* motion;
struct FacePoint { float x,y; unsigned char rgba[4]; };
struct ButtonArt {
    FacePoint face[18],rim[38];
    float labelX,labelY;
    unsigned char lettering[32*128*2];
};
struct Surface { ButtonArt button[4]; unsigned char digits[64*64]; };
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

template <size_t N> void cloudGrid(Canvas &gpu, const CloudPoint (&grid)[N][N], unsigned phase) {
    const double angle = (phase & 65535) * (6.283185307179586 / 65536);
    const float c = float(std::cos(angle)), s = float(std::sin(angle));
    struct Vertex2D {
        float x, y, q;
        unsigned char alpha;
    } vertices[N][N];
    for (size_t x = 0; x < N; ++x)
        for (size_t y = 0; y < N; ++y) {
            const auto &p = grid[x][y];
            auto channel = [&](int i) { return p.base[i] + p.cosine[i] * c + p.sine[i] * s; };
            const float q = 1 / channel(2);
            vertices[x][y] = {channel(0) * q, channel(1) * q, q,
                              unsigned char(std::clamp(channel(3), 0.f, 255.f))};
        }
    auto vertex = [&](size_t x, size_t y) {
        const auto &p = vertices[x][y];
        return DrawVertex{
            p.x, p.y, 0, 1, x * p.q / (N - 1), y * p.q / (N - 1), p.q, rgba(255, 255, 255, p.alpha)};
    };
    for (size_t x = 0; x + 1 < N; ++x)
        for (size_t y = 0; y + 1 < N; ++y) {
            auto a = vertex(x, y), b = vertex(x + 1, y), c = vertex(x, y + 1), d = vertex(x + 1, y + 1);
            gpu.triangle(a, b, c, clouds);
            gpu.triangle(b, c, d, clouds);
        }
}
void buildSurfaces(Canvas &gpu, const Surface &s) {
    std::array<Colour, 4096> pixels;
    for (size_t i = 0; i < pixels.size(); ++i)
        pixels[i] = rgba(255, 255, 255, s.digits[i]);
    digits = gpu.texture(pixels.data(), 64, 64);
    for (unsigned i = 0; i < 4; ++i) {
        auto ink = s.button[i].lettering;
        for (size_t k = 0; k < pixels.size(); ++k)
            pixels[k] = rgba(ink[k * 2], ink[k * 2], ink[k * 2], ink[k * 2 + 1]);
        labels[i] = gpu.texture(pixels.data(), 128, 32);
    }
}
template <size_t N> void drawStrip(Canvas &gpu, const FacePoint (&points)[N]) {
    auto vertex = [](const FacePoint &p) {
        return DrawVertex{p.x, p.y, 0, 1, 0, 0, 1, rgba(p.rgba[0], p.rgba[1], p.rgba[2], p.rgba[3])};
    };
    for (size_t i = 2; i < N; ++i)
        gpu.triangle(vertex(points[i - 2]), vertex(points[i - 1]), vertex(points[i]));
}
void drawIcon(Canvas &gpu, const std::vector<Part> &icon, int frame, float yOffset, float zOffset) {
    projected.clear();
    for (const Part &part : icon) {
        const float *m = part.matrices + frame * 16;
        for (int i = 0; i < part.count; ++i) {
            const Vertex &v = part.mesh[i];
            auto axis = [&](int k) {
                return m[k] * v.xyz[0] + m[k + 4] * v.xyz[1] + m[k + 8] * v.xyz[2] + m[k + 12];
            };
            const float w = 339.84375f - zOffset - axis(2);
            const float light =
                .5f + .3f * std::max(0.f, m[2] * v.normal[0] + m[6] * v.normal[1] + m[10] * v.normal[2]);
            auto channel = [&](int c) { return unsigned(std::min(255.f, v.rgba[c] * light)); };
            auto tint = rgba(channel(0), channel(1), channel(2), v.rgba[3] * 152 / 255);
            projected.push_back({320 + 4000 * axis(0) / w, 240 - 4000 * (axis(1) + yOffset) / w, 4 - 1200 / w,
                                 w, 0, 0, 1, tint});
        }
    }
    for (auto pass : {Pass::Depth, Pass::Icon})
        for (size_t i = 0; i + 2 < projected.size(); i += 3)
            gpu.triangle(projected[i], projected[i + 1], projected[i + 2], 0, pass);
}
} // namespace
bool initRenderer(Canvas &gpu) {
    const auto module = reinterpret_cast<HMODULE>(&__ImageBase);
    auto resource = FindResourceW(module, L"DC_MENU_ART", RT_RCDATA);
    auto p = static_cast<const unsigned char *>(LockResource(LoadResource(module, resource)));
    if (!p)
        return false;
    auto end = p + SizeofResource(module, resource);
    auto count = [&]() {
        unsigned n = 0;
        if (end - p >= 4) {
            std::memcpy(&n, p, 4);
            p += 4;
        }
        return n;
    };
    for (auto &item : parts) {
        unsigned nodes = count();
        if (nodes == 0 || nodes > 5)
            return false;
        for (unsigned j = 0; j < nodes; ++j) {
            unsigned n = count();
            if (n % 3 != 0 || n > 10000 || size_t(end - p) < sizeof(Vertex) * n + 61 * 64)
                return false;
            auto vertices = reinterpret_cast<const Vertex *>(p);
            p += sizeof(Vertex) * n;
            item.push_back({vertices, int(n), reinterpret_cast<const float *>(p)});
            p += 61 * 64;
        }
    }
    if (end - p != 4 * (128 * 32 + 64 * 64))
        return false;
    logo = gpu.texture(p, 128, 32, true);
    clouds = gpu.texture(p + 128 * 32 * 4, 64, 64, true);
    auto surface = FindResourceW(module, L"DC_MENU_SURFACE", RT_RCDATA);
    if (!surface || SizeofResource(module, surface) != sizeof(Surface))
        return false;
    auto art = static_cast<const Surface *>(LockResource(LoadResource(module, surface)));
    if (!art)
        return false;
    surfaceArt = art;
    auto waves = FindResourceW(module, L"DC_MENU_CLOUD_MOTION", RT_RCDATA);
    if (!waves || SizeofResource(module, waves) != sizeof(CloudMotion))
        return false;
    motion = static_cast<const CloudMotion *>(LockResource(LoadResource(module, waves)));
    if (!motion)
        return false;
    buildSurfaces(gpu, *art);
    return submenus::load(gpu);
}
void render(Canvas &gpu, const Scene &scene, double seconds) {
    DrawVertex a{0, 0}, b{640, 0}, c{0, 480}, d{640, 480};
    a.colour = b.colour = rgba(176, 208, 208);
    c.colour = d.colour = rgba(64, 96, 192);
    gpu.triangle(a, b, c);
    gpu.triangle(b, c, d);
    const unsigned tick = unsigned(std::fmod(std::max(0., seconds) * (60000. / 1001.), 65536.));
    cloudGrid(gpu, motion->floor, tick * 125);
    cloudGrid(gpu, motion->sky, tick * 16);
    if (scene.open) {
        submenus::draw(gpu, scene, seconds, digits);
        gpu.finish();
        return;
    }
    gpu.quad(0, 0, 640, 62, rgba(180, 177, 180));
    gpu.quad(26.68f, 27.14f, 140.78f, 34.85f, rgba(180, 180, 180), logo);
    submenus::timestamp(gpu, scene.clock(seconds), scene.language, digits, 436.5454f, 45.4546f, 11, 16,
                        rgba(0, 0, 0));
    for (int i = 0; i < 4; ++i) {
        displayedFrames[i] = scene.pose(Item(i), seconds);
        drawIcon(gpu, parts[i], displayedFrames[i], .1171875f, -.0390625f);
        drawIcon(gpu, parts[i], displayedFrames[i], 0, 0);
    }
    for (const auto &button : surfaceArt->button) {
        drawStrip(gpu, button.face);
        drawStrip(gpu, button.rim);
    }
    if (scene.language == 1) {
        for (int i = 0; i < 4; ++i) {
            const auto &b = surfaceArt->button[i];
            gpu.quad(b.labelX, b.labelY, 128, 32, white, labels[i]);
        }
    } else
        submenus::homeLabels(gpu, scene.language);
    gpu.finish();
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
    std::vector<DrawVertex>().swap(projected);
    submenus::release();
}
}
