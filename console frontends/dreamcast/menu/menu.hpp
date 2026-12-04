#pragma once
#include <algorithm>
#include <array>
#include <ctime>

namespace dc_menu {
enum class Item { Play, File, Music, Settings };
enum class Input { Left, Right, Up, Down, Confirm, Back };
enum class Action { None, Open, Close };
enum class Page { Home, Play, Cards, Contents, All, Reset, Icon, Colour, Format,
                  Music, Settings, Language, Date, Sound, AutoStart, CardClock, ClockDone };

// All device and settings changes belong to this Scene. The host owns its lifetime.
struct Card { int icon = 5, colour = 0; bool transparent = false; std::tm clockAtSync{}; };
struct Scene {
    Item focus = Item::File;
    bool open = false;
    double selectedAt = 0;
    Page page = Page::Home;
    int cursor = 0, slot = 0, setting = 0, language = 1;
    bool mono = false, autoStart = false, repeat = false;
    std::array<Card,2> cards{};
    Card draftCard{};
    std::tm draftTime{};
    std::tm savedTime{};
    double clockSetAt=0;
    int iconTop=0;
    static constexpr int iconCount=124;

    std::tm clock(double now) const {
        if(savedTime.tm_mday==0){
            const auto wall=std::time(nullptr);
            const auto* local=std::localtime(&wall);
            return local?*local:std::tm{};
        }
        auto t=savedTime;
        auto elapsed=static_cast<long long>(std::max(0.,now-clockSetAt))
                    + t.tm_sec+60*(t.tm_min+60*t.tm_hour);
        t.tm_sec=int(elapsed%60);t.tm_min=int(elapsed/60%60);t.tm_hour=int(elapsed/3600%24);
        t.tm_mday+=int(elapsed/86400);
        while(t.tm_mday>days(t.tm_year+1900,t.tm_mon)){
            t.tm_mday-=days(t.tm_year+1900,t.tm_mon);
            if(++t.tm_mon==12){t.tm_mon=0;++t.tm_year;}
        }
        return t;
    }
    static int days(int year,int month) {
        constexpr int lengths[]{31,28,31,30,31,30,31,31,30,31,30,31};
        return lengths[month]+(month==1 && year%4==0 && (year%100!=0 || year%400==0));
    }
    void editDate(int field,int delta) {
        auto wrap=[delta](int value,int lo,int hi){return lo+(value-lo+delta+hi-lo+1)%(hi-lo+1);};
        switch(field){
        case 0:draftTime.tm_mon=wrap(draftTime.tm_mon,0,11);break;
        case 1:draftTime.tm_mday=wrap(draftTime.tm_mday,1,days(draftTime.tm_year+1900,draftTime.tm_mon));break;
        case 2:draftTime.tm_year=wrap(draftTime.tm_year,50,185);break;
        case 3:draftTime.tm_hour=wrap(draftTime.tm_hour,0,23);break;
        case 4:draftTime.tm_min=wrap(draftTime.tm_min,0,59);break;
        }
        draftTime.tm_mday=std::min(draftTime.tm_mday,days(draftTime.tm_year+1900,draftTime.tm_mon));
    }
    // Index of the calendar component at a displayed position (month/day/year or its local order).
    int dateField(int position) const {
        if(position>=3)return position;
        constexpr int order[][3]={{2,0,1},{0,1,2},{1,0,2}};
        return order[std::min(language,2)][position];
    }
    void go(Page next,int selection=0){page=next;cursor=selection;open=next!=Page::Home;}
    Action home(double now){go(Page::Home);selectedAt=now;return Action::Close;}
    Action input(Input key,double now) {
        const bool a=key==Input::Confirm,b=key==Input::Back;
        const int dx=(key==Input::Right)-(key==Input::Left),dy=(key==Input::Down)-(key==Input::Up);
        switch(page){
        case Page::Home:{
            if(a){
                constexpr Page roots[]{Page::Play,Page::Cards,Page::Music,Page::Settings};
                setting=0;
                const int initial=focus==Item::Music?3:focus==Item::File?slot:0;
                go(roots[int(focus)],initial);return Action::Open;
            }
            int cell=int(focus);
            if(dx)cell=(cell&2)+(dx>0);
            if(dy)cell=(cell&1)+2*(dy>0);
            if(cell!=int(focus)){focus=Item(cell);selectedAt=now;}
            break;
        }
        case Page::Play:if(a||b)return home(now);break;
        case Page::Cards:
            if(b||(a&&cursor==2))return home(now);
            if(a){slot=cursor;go(Page::Contents);}
            else if(dx)cursor=cursor==2?slot:2;
            else if(dy&&cursor!=2){cursor=1-cursor;slot=cursor;}
            break;
        case Page::Contents:
            if(b||(a&&cursor==1))go(Page::Cards,slot);
            else if(a)go(Page::All,2);
            else if(dx||dy)cursor=1-cursor;
            break;
        case Page::All:
            if(b||(a&&cursor==2))go(Page::Contents);
            else if(a&&cursor==1)go(Page::Reset,1);
            else if(dy)cursor=cursor==1?2:1; // Copy all is disabled on an empty card.
            break;
        case Page::Reset:
            if(b||(a&&cursor==1))go(Page::Contents);
            else if(a){draftCard=Card{0,0};iconTop=0;go(Page::Icon,iconCount);}
            else if(dy)cursor=1-cursor;
            break;
        case Page::Icon:case Page::Colour:{
            const bool icon=page==Page::Icon;
            const int count=icon?iconCount:32;
            if(b||(a&&cursor==count+1)){go(icon?Page::Contents:Page::Icon,icon?0:iconCount);break;}
            if(a){
                if(cursor==count){go(icon?Page::Colour:Page::Format,icon?32:1);}
                else if(icon)draftCard.icon=cursor;
                else if(cursor==34)draftCard.transparent=!draftCard.transparent;
                else draftCard.colour=cursor;
            }else if(cursor<count){
                int x=cursor%4,y=cursor/4;
                if(dx<0&&x==0)cursor=count;
                else if(!icon&&dy>0&&y==7)cursor=34;
                else cursor=4*std::clamp(y+dy,0,count/4-1)+std::clamp(x+dx,0,3);
                if(icon&&cursor<count)iconTop=std::clamp(iconTop,cursor/4-3,cursor/4);
            }else if(cursor==34&&!icon){
                if(dx<0)cursor=33;
                if(dy<0)cursor=28;
            }else if(dx>0)cursor=icon?(iconTop+3)*4:(cursor==count?28:34);
            else if(dy)cursor=cursor==count?count+1:count;
            break;
        }
        case Page::Format:
            if(b||(a&&cursor==1))go(Page::Colour,32);
            else if(a){cards[slot]=draftCard;go(Page::Contents);}
            else if(dy)cursor=1-cursor;
            break;
        case Page::Music:
            if(b||(a&&cursor==0))return home(now);
            if(a&&cursor==5)repeat=!repeat;
            if(dx)cursor=(cursor+dx+6)%6;
            break;
        case Page::Settings:
            if(b||(a&&cursor==5))return home(now);
            if(a){
                constexpr Page editor[]{Page::Language,Page::Date,Page::Sound,Page::AutoStart,Page::CardClock};
                setting=cursor;draftTime=clock(now);
                const int active[]={language,0,int(mono),int(!autoStart),1};
                go(editor[setting],active[setting]);
            }else if(dx<0&&cursor!=5){setting=cursor;cursor=5;}
            else if(dx>0&&cursor==5)cursor=setting;
            else if(dy&&cursor<5)cursor=(cursor+dy+5)%5;
            break;
        case Page::Date:
            if(b||(a&&cursor==6))go(Page::Settings,setting);
            else if(a){
                if(cursor==5){draftTime.tm_sec=0;savedTime=draftTime;clockSetAt=now;
                    go(Page::Settings,setting);}
            }else if(dx)cursor=std::clamp((cursor==6?5:cursor)+dx,0,5);
            else if(dy){if(cursor<5)editDate(dateField(cursor),-dy);else cursor=cursor==5?6:5;}
            break;
        case Page::Language:case Page::Sound:case Page::AutoStart:case Page::CardClock:{
            const int cancel=page==Page::Language?6:page==Page::CardClock?1:2;
            if(b||(a&&cursor==cancel))go(Page::Settings,setting);
            else if(a){
                if(page==Page::Language)language=cursor;
                if(page==Page::Sound)mono=cursor!=0;
                if(page==Page::AutoStart)autoStart=cursor==0;
                if(page==Page::CardClock){for(auto& card:cards)card.clockAtSync=clock(now);go(Page::ClockDone);}
                else go(Page::Settings,setting);
            }else if(dy)cursor=(cursor+dy+cancel+1)%(cancel+1);
            break;
        }
        case Page::ClockDone:if(a||b)go(Page::Settings,setting);break;
        }
        return Action::None;
    }
    int pose(Item item,double now) const {
        if(item!=focus)return 0;
        return 1+int(static_cast<unsigned long long>(std::max(0.,now-selectedAt)*(60000./1001.))%60);
    }
};
}
