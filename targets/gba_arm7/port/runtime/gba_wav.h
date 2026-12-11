/* PCM16 stereo capture from the GBA mixer, included by gba_main.c. */
static FILE *gba_wav_file;
static uint32_t gba_wav_bytes;

static int gba_wav_header(void)
{
    uint8_t header[44] = {0};
    memcpy(header, "RIFF", 4);
    gba_put32(header + 4, 36 + gba_wav_bytes);
    memcpy(header + 8, "WAVEfmt ", 8);
    gba_put32(header + 16, 16);
    gba_put16(header + 20, 1);
    gba_put16(header + 22, 2);
    gba_put32(header + 24, GBA_AUDIO_RATE);
    gba_put32(header + 28, GBA_AUDIO_RATE * 4);
    gba_put16(header + 32, 4);
    gba_put16(header + 34, 16);
    memcpy(header + 36, "data", 4);
    gba_put32(header + 40, gba_wav_bytes);
    return !fseek(gba_wav_file, 0, SEEK_SET) &&
           fwrite(header, 1, sizeof header, gba_wav_file) == sizeof header;
}

static int gba_wav_open(const char *path)
{
    gba_wav_file = port_fopen(path, "wb");
    return gba_wav_file && gba_wav_header();
}

static int gba_wav_append(const int16_t samples[][2], unsigned count)
{
    if (!gba_wav_file) return 1;
    if (count > (UINT32_MAX - 36 - gba_wav_bytes) / 4) return 0;
    size_t written = fwrite(samples, sizeof samples[0], count, gba_wav_file);
    gba_wav_bytes += (uint32_t)written * 4;
    return written == count;
}

static int gba_wav_close(void)
{
    if (!gba_wav_file) return 1;
    int ok = gba_wav_header();
    return fclose(gba_wav_file) == 0 && ok;
}
