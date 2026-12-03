#pragma once
#include "menu.hpp"
#include "canvas.hpp"

namespace dc_menu::submenus {
bool load(Canvas&);
void release();
void draw(Canvas&,const Scene&,double seconds,unsigned digits);
int hitTest(const Scene&,float x,float y);
void homeLabels(Canvas&,int language);
void timestamp(Canvas&,const std::tm&,int language,unsigned digits,float x,float y,float advance,float height,Colour tint);
}
