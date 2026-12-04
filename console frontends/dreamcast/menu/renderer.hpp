#pragma once
#include "menu.hpp"
namespace dc_menu {
class Canvas;
bool initRenderer(Canvas&);
enum PointerCommand { NoHit=-1, DateUp=-2, DateDown=-3, IconsUp=-4, IconsDown=-5 };
// Nonnegative targets use the same selection indices as the controller.
int pointerTarget(const Scene&,int width,int height,int clientX,int clientY);
bool selectTarget(Scene&,int target,double seconds);
void activateTarget(Scene&,int target,double seconds);
void render(Canvas&,const Scene& scene,double seconds);
void releaseRenderer();
}
