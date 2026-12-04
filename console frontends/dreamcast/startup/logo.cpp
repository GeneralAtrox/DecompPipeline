// Draw the 1.01d boot using measurements from the original video scanout.
#include "logo.hpp"
#include <windows.h>
#include <gdiplus.h>
#include <algorithm>
#include <iterator>

namespace dreamcast {
namespace {
using namespace Gdiplus;
using Vertex = Point;
struct Outline { const Vertex* points; const int* counts; size_t contours; };
template<size_t N, size_t M>
constexpr Outline outline(const Vertex (&points)[N], const int (&counts)[M]) { return {points,counts,M}; }
struct Pose { short ms, top, height; };
struct Letter { Outline shape; const Pose* keys; size_t count; int top, height; };
struct Dot { short ms, x, y, opacity; };
struct Fade { short ms, value; };
#include "boot_measurements.inc"

float mix(float a, float b, float f) { return a + (b-a)*f; }
template<class T>
const T* segment(const T* keys, size_t count, double ms, float& f) {
    const T* b = std::upper_bound(keys+1, keys+count, ms, [](double t, const T& k){return t<k.ms;});
    if (b == keys+count) b = keys+count-1;
    const T* a = b-1;
    f = std::clamp(float((ms-a->ms)/(b->ms-a->ms)),0.f,1.f);
    return a;
}

void paint(Graphics& g, const Outline& shape, SolidBrush& brush, float sy=1, float offset=0) {
    auto save = g.Save();
    g.TranslateTransform(0,offset);
    g.ScaleTransform(.125f,sy*.125f);
    GraphicsPath path(FillModeAlternate);
    const Point* p = shape.points;
    for (size_t i=0;i<shape.contours;++i) {
        path.AddPolygon(p,shape.counts[i]);
        p += shape.counts[i];
    }
    g.FillPath(&brush,&path);
    g.Restore(save);
}

void wordmark(Graphics& g, double t) {
    auto save = g.Save();
    g.SetClip(RectF(0,0,640,354),CombineModeIntersect);
    SolidBrush ink(Color(0,0,0));
    for (const Letter& l : letters) {
        if (t < l.keys[0].ms) continue;
        float f;
        const Pose* k = segment(l.keys,l.count,t,f);
        float sy = mix(k[0].height,k[1].height,f)/l.height;
        paint(g,l.shape,ink,sy,mix(k[0].top,k[1].top,f)-sy*l.top);
    }
    g.Restore(save);
}

void writingSpot(Graphics& g, PointF p, Color color, float opacity) {
    GraphicsPath circle;
    circle.AddEllipse(p.X-15,p.Y-15,30.f,30.f);
    PathGradientBrush brush(&circle);
    brush.SetCenterPoint(p);
    constexpr int n = int(std::size(spotProfile));
    Color colors[n];
    float stops[n];
    for (int i=0;i<n;++i) {
        colors[i]=Color(BYTE(opacity*spotProfile[n-1-i]),color.GetR(),color.GetG(),color.GetB());
        stops[i]=float(i)/(n-1);
    }
    brush.SetInterpolationColors(colors,stops,n);
    g.FillPath(&brush,&circle);
}

void emblem(Graphics& g,double t,Color color) {
    SolidBrush ink(color);
    float f;
    const Dot* k = segment(dotTrack,std::size(dotTrack),t,f);
    PointF tip(mix(k[0].x,k[1].x,f)/8,mix(k[0].y,k[1].y,f)/8);
    if (t>=writtenMs) {
        paint(g,outline(ribbon,ribbonCounts),ink);
    } else if (t>=writeMs) {
        // Reveal the measured outline only along the route already travelled.
        auto save=g.Save();
        PointF route[std::size(dotTrack)+1];
        int count=0;
        for (const Dot& key : dotTrack) {
            if (key.ms>t) break;
            if (key.ms>=writeMs) route[count++]={key.x/8.f,key.y/8.f};
        }
        if (count) {
            route[count++]=tip;
            GraphicsPath swept;
            swept.AddLines(route,count);
            Pen width(Color(0,0,0),16.f);
            width.SetLineCap(LineCapRound,LineCapFlat,DashCapFlat);
            width.SetLineJoin(LineJoinRound);
            if (swept.Widen(&width)==Ok) {
                g.SetClip(&swept,CombineModeIntersect);
                paint(g,outline(ribbon,ribbonCounts),ink);
            }
        }
        g.Restore(save);
    }
    if (t>=dotTrack[0].ms && t<dotTrack[std::size(dotTrack)-1].ms) {
        // The BIOS spot is lighter than the ink left behind it.
        auto tint=[](BYTE v,int lift) { return BYTE(v+(255-v)*lift/255); };
        writingSpot(g,tip,Color(tint(color.GetR(),6),tint(color.GetG(),18),tint(color.GetB(),18)),
                    mix(k[0].opacity,k[1].opacity,f));
    }
}
} // namespace

unsigned startupDurationMs() { return endMs; }

unsigned startupSample(unsigned ms) {
    if (ms<unsigned(paperMs)) return 0;
    if (ms<unsigned(dotTrack[0].ms)) return paperMs;
    if (ms>=unsigned(fadeTrack[std::size(fadeTrack)-1].ms)) return fadeTrack[std::size(fadeTrack)-1].ms;
    unsigned still=dotTrack[std::size(dotTrack)-1].ms;
    return ms>=still && ms<=unsigned(fadeTrack[0].ms) ? still : ms;
}

bool drawLogo(Gdiplus::Graphics& g,int x,int y,int w,int h,unsigned ms,LogoStyle style) {
    using namespace Gdiplus;
    const double duration=(std::max)(1u,style.spiralDurationMs);
    double t=ms;
    if (ms>writeMs) {
        double into=double(ms)-writeMs;
        t=into<duration ? writeMs+into*(writtenMs-writeMs)/duration : writtenMs+into-duration;
    }
    if (w<=0 || h<=0) return t<endMs;
    auto save=g.Save();
    g.SetClip(Rect(x,y,w,h),CombineModeIntersect);
    SolidBrush black(Color(0,0,0));
    g.FillRectangle(&black,x,y,w,h);
    if (t>=paperMs) {
        float scale=(std::min)(w/640.f,h/480.f);
        g.TranslateTransform(x+(w-640*scale)/2,y+(h-480*scale)/2);
        g.ScaleTransform(scale,scale*(480.f/476));
        g.SetClip(RectF(0,0,640,476),CombineModeIntersect);
        const Color background(196,194,196);
        SolidBrush paper(background);
        g.FillRectangle(&paper,0,0,640,476);
        if (t<fadeTrack[std::size(fadeTrack)-1].ms) {
            g.SetPixelOffsetMode(PixelOffsetModeHalf);
            g.SetSmoothingMode(SmoothingModeAntiAlias);
            wordmark(g,t);
            emblem(g,t,Color(0xff000000u | (style.color & 0xffffffu)));
            if (t>fadeTrack[0].ms) {
                float f;
                auto k=segment(fadeTrack,std::size(fadeTrack),t,f);
                SolidBrush fade(Color(BYTE(mix(k[0].value,k[1].value,f)),background.GetR(),background.GetG(),background.GetB()));
                g.FillRectangle(&fade,0,0,640,476);
            }
        }
    }
    g.Restore(save);
    return t<endMs;
}
} // namespace dreamcast
