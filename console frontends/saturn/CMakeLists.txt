cmake_minimum_required(VERSION 3.21)
project(SaturnCDPlayer LANGUAGES C)
add_executable(SaturnCDPlayer WIN32 tools/desktop.c tools/desktop_audio.c pal.c pal_draw.c pal_hd.c startup/pal_audio.c menu/pal_ship.c startup/pal_intro.c startup/startup.c canvas.c menu/flight.c
    menu/lcd.c menu/labels.c menu/editors.c menu/menu.c menu/overlay.c menu/player.c menu/player_dsp.c menu/settings.c sound.c ../../port/saturn/sat_disc.c ../../port/saturn/sat_backup_store.c)
target_include_directories(SaturnCDPlayer PRIVATE . menu ../../port/saturn ../../port/base)
target_compile_definitions(SaturnCDPlayer PRIVATE SATURN_STANDALONE PORT_SATURN_FRONTEND UNICODE _UNICODE _CRT_SECURE_NO_WARNINGS)
target_compile_options(SaturnCDPlayer PRIVATE /W4 /WX /utf-8 /Gy)
set_property(TARGET SaturnCDPlayer PROPERTY MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
target_link_libraries(SaturnCDPlayer PRIVATE gdi32 comdlg32 shell32 winmm xinput9_1_0)

set(SATURN_PAL_BIOS "" CACHE FILEPATH "PAL MPR-17933 ROM used to prepare artwork at build time")
set(SATURN_PAL_MESH "" CACHE FILEPATH "Decoded PAL startup mesh and motion parameters")
set(SATURN_PANEL_SOUNDS "" CACHE FILEPATH "Optional pre-exported PAL globe and navigation cues")
set(SATURN_PAL_CORE "" CACHE FILEPATH "Beetle Saturn core for offline PAL startup model initialization")
set(SATURN_HD_LOGO "${CMAKE_CURRENT_SOURCE_DIR}/startup/assets/SaturnLogoHD.png" CACHE FILEPATH "Optional transparent 1320x1024 Blender logo render")
set(SATURN_HD_METAL "${CMAKE_CURRENT_SOURCE_DIR}/startup/assets/SaturnMetalHD.png" CACHE FILEPATH "Optional 1280x448 brushed metal tile for the HD logo")
set(SATURN_HD_SEGA_LOGO "${CMAKE_CURRENT_SOURCE_DIR}/menu/assets/SegaWordmarkFitted.png" CACHE FILEPATH "Optional fitted or full-size SEGA wordmark")
set(SATURN_HD_HUD_HEADER "${CMAKE_CURRENT_SOURCE_DIR}/menu/assets/SaturnHeaderHD.png" CACHE FILEPATH "Blender-rendered PAL header layer")
set(SATURN_HD_HUD_HULL "${CMAKE_CURRENT_SOURCE_DIR}/menu/assets/SaturnHullHD.png" CACHE FILEPATH "Blender-rendered PAL hull layer")
set(SATURN_HD_ORBS "${CMAKE_CURRENT_SOURCE_DIR}/menu/assets/SaturnOrbsHD.png" CACHE FILEPATH "Rendered orb and raised symbol atlas")
if(SATURN_PAL_BIOS)
    enable_language(RC)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    set(asset_pack "${CMAKE_CURRENT_BINARY_DIR}/SaturnPAL.dat")
    set(asset_resource "${CMAKE_CURRENT_BINARY_DIR}/SaturnPAL.rc")
    set(mesh "${SATURN_PAL_MESH}")
    if(NOT mesh AND SATURN_PAL_CORE)
        set(mesh "${CMAKE_CURRENT_BINARY_DIR}/SaturnPAL.mesh")
        add_custom_command(OUTPUT "${mesh}"
            COMMAND Python3::Interpreter "${CMAKE_CURRENT_SOURCE_DIR}/capture/prepare_pal_scene.py"
                    "${SATURN_PAL_BIOS}" --core "${SATURN_PAL_CORE}" "${mesh}"
            DEPENDS capture/prepare_pal_scene.py capture/prepare_pal.py "${SATURN_PAL_BIOS}" "${SATURN_PAL_CORE}" VERBATIM)
    endif()
    if(NOT mesh)
        message(FATAL_ERROR "Supply SATURN_PAL_CORE or SATURN_PAL_MESH to prepare the animated PAL startup.")
    endif()
    if(SATURN_HD_LOGO)
        set(logo_args --hd-logo "${SATURN_HD_LOGO}")
    endif()
    if(SATURN_PANEL_SOUNDS)
        list(APPEND logo_args --panel-sounds "${SATURN_PANEL_SOUNDS}")
    endif()
    if(SATURN_HD_METAL)
        list(APPEND logo_args --hd-metal "${SATURN_HD_METAL}")
    endif()
    if(SATURN_HD_SEGA_LOGO)
        list(APPEND logo_args --hd-sega "${SATURN_HD_SEGA_LOGO}")
    endif()
    if(SATURN_HD_HUD_HEADER)
        list(APPEND logo_args --hd-hud-header "${SATURN_HD_HUD_HEADER}")
    endif()
    if(SATURN_HD_HUD_HULL)
        list(APPEND logo_args --hd-hud-hull "${SATURN_HD_HUD_HULL}")
    endif()
    if(SATURN_HD_ORBS AND EXISTS "${SATURN_HD_ORBS}")
        list(APPEND logo_args --hd-orbs "${SATURN_HD_ORBS}")
    endif()
    add_custom_command(OUTPUT "${asset_resource}" "${asset_pack}"
        COMMAND Python3::Interpreter "${CMAKE_CURRENT_SOURCE_DIR}/capture/prepare_pal.py"
                "${SATURN_PAL_BIOS}" "${asset_pack}" --rc "${asset_resource}" --mesh "${mesh}" ${logo_args}
        DEPENDS capture/prepare_pal.py "${SATURN_PANEL_SOUNDS}" "${SATURN_PAL_BIOS}" ${mesh} ${SATURN_HD_LOGO} ${SATURN_HD_METAL} ${SATURN_HD_SEGA_LOGO} ${SATURN_HD_HUD_HEADER} ${SATURN_HD_HUD_HULL} ${SATURN_HD_ORBS} VERBATIM)
    target_sources(SaturnCDPlayer PRIVATE "${asset_resource}")
else()
    get_filename_component(sega_name "${SATURN_HD_SEGA_LOGO}" NAME)
    if(NOT sega_name STREQUAL "SegaWordmarkFitted.png")
        set(sega_name "SegaWordmarkHD.png")
    endif()
    foreach(pair IN ITEMS
            "${SATURN_HD_LOGO}|SaturnLogoHD.png"
            "${SATURN_HD_METAL}|SaturnMetalHD.png"
            "${SATURN_HD_ORBS}|SaturnOrbsHD.png"
            "${SATURN_HD_SEGA_LOGO}|${sega_name}"
            "${SATURN_HD_HUD_HEADER}|SaturnHeaderHD.png"
            "${SATURN_HD_HUD_HULL}|SaturnHullHD.png")
        string(REPLACE "|" ";" fields "${pair}")
        list(GET fields 0 source)
        list(GET fields 1 filename)
        if(source AND EXISTS "${source}")
            add_custom_command(TARGET SaturnCDPlayer POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E copy_if_different "${source}" "$<TARGET_FILE_DIR:SaturnCDPlayer>/${filename}"
                VERBATIM)
        endif()
    endforeach()
endif()
