/* Cartridge bus devices, included by gba_mem.c. */
#include <time.h>

int gba_eeprom_mapped(const Gba *g, uint32_t addr)
{
    return g->save_type == GBA_EEPROM && (addr >> 24) == 13 &&
           (g->rom_size <= 0x1000000 || addr >= 0x0dffff00);
}

void gba_eeprom_begin(Gba *g, unsigned count)
{
    GbaEeprom *e = &g->eeprom;
    e->count = count <= sizeof e->bits ? count : 0;
    e->input = 0;
}

void gba_eeprom_end(Gba *g)
{
    GbaEeprom *e = &g->eeprom;
    unsigned count = e->input, read = e->bits[1], address = 0;
    unsigned width = count == (read ? 9u : 73u) ? 6u :
                     count == (read ? 17u : 81u) ? 14u : 0u;
    e->count = 0;
    if (!width || count == 0 || !e->bits[0] || e->bits[count - 1]) return;

    for (unsigned i = 0; i < width; ++i) address = address * 2 + e->bits[2 + i];
    e->offset = (address & (width == 6 ? 0x3fu : 0x3ffu)) * 8;
    if (width == 14) e->size = 0x2000;
    else if (!e->size) e->size = 0x200;
    e->output = read ? 68u : 0;
    if (read) return;

    for (unsigned byte = 0; byte < 8; ++byte) {
        unsigned v = 0;
        for (unsigned bit = 0; bit < 8; ++bit)
            v = v * 2 + e->bits[2 + width + byte * 8 + bit];
        g->save[e->offset + byte] = (uint8_t)v;
    }
    g->save_dirty = 1;
}

static uint16_t eeprom_read(Gba *g)
{
    GbaEeprom *e = &g->eeprom;
    unsigned bit;
    if (!e->output) return 1;
    bit = 68 - e->output--;
    if (bit < 4) return 0;
    bit -= 4;
    return (uint16_t)((g->save[e->offset + bit / 8] >> (7 - bit % 8)) & 1);
}

enum { RTC_SCK = 1, RTC_SIO = 2, RTC_CS = 4 };

static uint8_t bcd(int x) { return (uint8_t)((x / 10) * 16 + x % 10); }
static int unbcd(unsigned x) { return (int)((x >> 4) * 10 + (x & 15)); }

static int64_t rtc_now(Gba *g)
{
    return g->rtc_clock ? g->rtc_clock() : INT64_C(946728000);
}

static struct tm rtc_date(Gba *g, int64_t now)
{
    __time64_t t = now + g->rtc.offset;
    struct tm date = {0};
    _gmtime64_s(&date, &t);
    return date;
}

static void rtc_latch(Gba *g, unsigned length)
{
    GbaRtc *r = &g->rtc;
    struct tm date = rtc_date(g, rtc_now(g));
    unsigned h = (unsigned)date.tm_hour;
    unsigned start = length - 3;
    if (start) {
        r->bytes[0] = bcd((date.tm_year + 1900) % 100);
        r->bytes[1] = bcd(date.tm_mon + 1);
        r->bytes[2] = bcd(date.tm_mday);
        r->bytes[3] = bcd((date.tm_wday + (int)r->weekday_offset) % 7);
    }
    r->bytes[start] = (uint8_t)(r->control & 0x40 ? bcd((int)h) :
                                bcd((int)(h % 12)) | (h >= 12 ? 0x80 : 0));
    r->bytes[start + 1] = bcd(date.tm_min);
    r->bytes[start + 2] = bcd(date.tm_sec);
}

static void rtc_set_date(Gba *g)
{
    GbaRtc *r = &g->rtc;
    unsigned start = r->length - 3, h = r->bytes[start];
    int64_t now = rtc_now(g);
    struct tm date = rtc_date(g, now);
    if (start) {
        date.tm_year = 100 + unbcd(r->bytes[0]);
        date.tm_mon = unbcd(r->bytes[1]) - 1;
        date.tm_mday = unbcd(r->bytes[2]);
    }
    date.tm_hour = unbcd(h & 0x3f) + (!(r->control & 0x40) && (h & 0x80) ? 12 : 0);
    date.tm_min = unbcd(r->bytes[start + 1]);
    date.tm_sec = unbcd(r->bytes[start + 2]);
    int64_t stamp = _mkgmtime64(&date);
    if (stamp >= 0) {
        r->offset = stamp - now;
        if (start) r->weekday_offset = (unsigned)(unbcd(r->bytes[3]) + 7 - date.tm_wday) % 7;
    }
}

static void rtc_decode(Gba *g)
{
    GbaRtc *r = &g->rtc;
    unsigned cmd = r->command;
    if ((cmd & 0xf0) != 0x60) {
        cmd = 0;
        for (unsigned i = 0; i < 8; ++i) cmd = cmd * 2 + ((r->command >> i) & 1);
    }
    r->command = cmd;
    if ((cmd & 0xf0) != 0x60) return;
    switch ((cmd >> 1) & 7) {
    case 0:
        r->control = 0;
        r->offset = INT64_C(946684800) - rtc_now(g);
        r->weekday_offset = 1; /* Reset sets weekday zero, independently of the date. */
        break;
    case 3: gba_raise_irq(g, 1u << 13); break;
    case 4:
        r->length = 1;
        if (cmd & 1) {
            r->bytes[0] = (uint8_t)r->control;
            r->control &= 0x7f;
        }
        break;
    case 2: case 6:
        r->length = (cmd & 8) ? 3u : 7u;
        if (cmd & 1) rtc_latch(g, r->length);
        break;
    default:
        if (cmd & 1) {
            r->length = 1;
            r->bytes[0] = 0xff;
        }
        break;
    }
}

static unsigned rtc_read(const GbaRtc *r, uint32_t addr)
{
    switch (addr) {
    case 0x080000c4: return (r->data & r->direction) | (r->sio & ~r->direction);
    case 0x080000c6: return r->direction;
    default: return r->readable;
    }
}

static void rtc_pins(Gba *g, unsigned old, unsigned pins)
{
    GbaRtc *r = &g->rtc;
    if (!(pins & RTC_CS) || !(old & RTC_CS)) {
        r->command = r->bit = r->length = 0;
        r->sio = RTC_SIO;
        memset(r->bytes, 0, sizeof r->bytes);
        return;
    }
    if (!((old ^ pins) & RTC_SCK)) return;
    if (r->bit < 8) {
        if ((pins & RTC_SCK) && (r->direction & RTC_SIO)) {
            r->command |= ((old & RTC_SIO) >> 1) << r->bit;
            if (++r->bit == 8) rtc_decode(g);
        }
        return;
    }

    unsigned bit = r->bit - 8;
    if (r->command & 1) {
        if (!(pins & RTC_SCK)) {
            r->sio = bit < r->length * 8 && !(r->bytes[bit / 8] & (1u << (bit % 8))) ?
                     0 : RTC_SIO;
            if (bit < r->length * 8) ++r->bit;
        }
    } else if ((pins & RTC_SCK) && (r->direction & RTC_SIO) && bit < r->length * 8) {
        r->bytes[bit / 8] |= (uint8_t)(((pins & old & RTC_SIO) >> 1) << (bit % 8));
        if (++r->bit == 8 + r->length * 8) {
            if (r->length == 1) r->control = r->bytes[0] & 0x6a;
            else rtc_set_date(g);
        }
    }
}

static void rtc_write(Gba *g, uint32_t addr, unsigned value)
{
    GbaRtc *r = &g->rtc;
    unsigned old = r->data & r->direction;
    switch (addr) {
    case 0x080000c4: r->data = value & 15; break;
    case 0x080000c6: r->direction = value & 15; break;
    default: r->readable = value & 1; return;
    }
    rtc_pins(g, old, r->data & r->direction);
}
