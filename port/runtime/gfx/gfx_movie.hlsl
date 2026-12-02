// A movie frame (runtime/gfx/gfx_movie.c) over the picture: its Y, Cb and Cr planes sampled bilinearly (chroma at
// half size, sited between the luma samples as MPEG-1's are) and turned into RGB by ITU-R BT.601's studio-range
// matrix. ps_movie_rgba draws a picture already in RGB (a movie the game decodes itself, converted as the renderer
// converts its textures: port_movie_show_yuv422). Drawn with pvr_full_vs's full-screen triangle into a viewport the size of the movie's rectangle.
Texture2D<float> plane_y : register(t0);
Texture2D<float> plane_cb : register(t1);
Texture2D<float> plane_cr : register(t2);
SamplerState linear_clamp : register(s0);

cbuffer Rect : register(b0)
{
    float4 rect; // x, y, width, height of the viewport, in pixels
};

float4 ps_movie(float4 pos : SV_Position) : SV_Target
{
    float2 uv = (pos.xy - rect.xy) / rect.zw;
    float y = plane_y.Sample(linear_clamp, uv) * 255.0 - 16.0;
    float cb = plane_cb.Sample(linear_clamp, uv) * 255.0 - 128.0;
    float cr = plane_cr.Sample(linear_clamp, uv) * 255.0 - 128.0;
    float3 rgb = float3(1.164 * y + 1.596 * cr, 1.164 * y - 0.392 * cb - 0.813 * cr, 1.164 * y + 2.017 * cb);
    return float4(saturate(rgb / 255.0), 1.0);
}

Texture2D<float4> picture : register(t3);

float4 ps_movie_rgba(float4 pos : SV_Position) : SV_Target
{
    return float4(picture.Sample(linear_clamp, (pos.xy - rect.xy) / rect.zw).rgb, 1.0);
}

// A movie the game decodes itself, converted here (gfx_movie_game.c): its YUV422 bytes, one texel a pair of pixels
// (U, Y0, V, Y1), into the RGBA picture ps_movie_rgba lays, drawn into a viewport at 0,0 the picture's own size.
// pvr_twiddle.c yuv()'s sums (BT.601 in 16.16 fixed point) in whole numbers: the same bytes as pvr_yuv422_rgba.
Texture2D<uint4> pairs : register(t4);

float4 ps_movie_yuv422(float4 pos : SV_Position) : SV_Target
{
    int2 at = int2(pos.xy);
    uint4 p = pairs.Load(int3(at.x >> 1, at.y, 0));
    int c = (int)((at.x & 1) != 0 ? p.a : p.g) << 16;
    int u = (int)p.r - 128;
    int v = (int)p.b - 128;
    int3 sum = int3(c + 91881 * v + 32768, c - 22554 * u - 46802 * v + 32768, c + 116130 * u + 32768);
    int3 rgb = clamp(sum >> 16, 0, 255);
    return float4(float3(rgb) / 255.0, 1.0);
}
