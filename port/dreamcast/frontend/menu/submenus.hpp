#pragma once
#include "menu.hpp"

namespace dc_menu::submenus {
bool load();
void release();
void draw(const Scene&,double seconds,unsigned digits);
int hitTest(const Scene&,float x,float y);
void homeLabels(int language);
void timestamp(const std::tm&,int language,unsigned digits,float x,float y,float advance,float height);
}
