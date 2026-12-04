struct Vertex { float4 p : POSITION; float3 uv : TEXCOORD0; float4 colour : COLOR0; };
struct Pixel { float4 p : SV_Position; float3 uv : TEXCOORD0; float4 colour : COLOR0; };
Pixel vs_main(Vertex v) {
    Pixel o;
    o.p = float4((v.p.xy * float2(1.0/320,-1.0/240) + float2(-1,1)) * v.p.w, v.p.z * v.p.w, v.p.w);
    o.uv = v.uv;
    o.colour = v.colour;
    return o;
}
Texture2D art : register(t0);
SamplerState filtering : register(s0);
float4 ps_main(Pixel i) : SV_Target { return art.Sample(filtering,i.uv.xy/i.uv.z)*i.colour; }
