#pragma once
#include "menu.hpp"
namespace dc_menu {
// Initialise and render with the same current desktop OpenGL compatibility context.
bool initRenderer();
enum PointerCommand { NoHit=-1, DateUp=-2, DateDown=-3, IconsUp=-4, IconsDown=-5 };
// Nonnegative targets use the same selection indices as the controller.
int pointerTarget(const Scene&,int width,int height,int clientX,int clientY);
bool selectTarget(Scene&,int target,double seconds);
void activateTarget(Scene&,int target,double seconds);
void render(const Scene& scene, int width, int height, double seconds);
void releaseRenderer();
}
