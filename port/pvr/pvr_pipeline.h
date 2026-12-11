/* Shared setup and submission state for the PowerVR D3D11 scene. */
#ifndef PVR_PIPELINE_H
#define PVR_PIPELINE_H

#include "pvr_int.h"

extern ID3D11Buffer *g_pvr_frame_cb;
extern ID3D11DepthStencilView *g_pvr_dsv;
extern ID3D11ShaderResourceView **g_pvr_batch_srvs;

int pvr_upload_scene(PvrScene *s, int reuse, ID3D11ShaderResourceView **kept, f32 *scale);
void pvr_bind_pipeline(int gpu_blend);

#endif
