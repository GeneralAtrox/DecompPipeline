-- Flycast workbench Lua capture for extract_cloud_motion.py. Boot the no-disc BIOS.
-- Each record contains generation, vertex count, then x/y/reciprocal-depth and BGRA.
local file = assert(io.open("cloud-strips.bin", "wb"))
local frame, token = 0, nil
local function word(x)
    return string.char(x % 256, math.floor(x/256) % 256,
        math.floor(x/65536) % 256, math.floor(x/16777216) % 256)
end
local function strip(e)
    if e.render_generation % 6 ~= 0 or not e.sampled_texture
        or e.sampled_texture.width ~= 64 or (e.count ~= 26 and e.count ~= 32) then return end
    local row = {word(e.render_generation), word(e.count)}
    for _, v in ipairs(e.vertices) do
        row[#row+1] = word(v.x_bits)..word(v.y_bits)..word(v.z_bits)..v.base_color
    end
    file:write(table.concat(row))
end
flycast_callbacks = {vblank=function()
    frame = frame+1
    if frame == 810 then
        token = flycast.research.subscribe({event="pvr-primitive",queue_capacity=4096}, strip)
    elseif frame == 9410 then
        flycast.research.unsubscribe(token)
        file:close()
    end
end}
flycast.emulator.startGame("")
