# Nativised translator C (tools/nativiser.py, game.json "native"; native_files.cmake from gen_port), included by
# CMakeLists.txt before the translator libraries: the wrappers whose function builds from its judged nativised copy leave
# PORT_TX for PORT_TX_NATIVE (natc). Without "native" the file lists nothing and the build is as before.
# - A translated build without native_files.cmake stops: gen_port always writes it, so its absence is a gen folder made
#   before the nativiser, which would otherwise never become a configure input.
# - Each copy the build compiles (out/native/ADDR.c, frozen by nativiser.select) is a configure input listed with the
#   sha256 the judge judged; any other text stops the build here, so a later `apply` cannot reach a pending build.
# - PORT_TX_ALL keeps the translated build on (tx_rt.c, glue, linking) when every wrapper went to natc.
# tests/test_nativiser.py runs this file in script mode (cmake -P) to check its refusals.
set(PORT_TX_ALL ${PORT_TX})
set(PORT_TX_NATIVE "")
set(PORT_NATIVE_COPIES "")
set(PORT_NATIVE_O2 OFF)
set(PORT_NATIVE_OPT /O1)
if(PORT_TX)
  if(NOT EXISTS "${PORT_GEN}/native_files.cmake")
    message(FATAL_ERROR "native: ${PORT_GEN}/native_files.cmake is missing: run gen_port.py again (build.py does)")
  endif()
  if(NOT CMAKE_SCRIPT_MODE_FILE)
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${PORT_GEN}/native_files.cmake")
  endif()
  include("${PORT_GEN}/native_files.cmake")
  list(LENGTH PORT_NATIVE_COPIES PORT_NATIVE_N)
  if(PORT_NATIVE_N GREATER 0)
    math(EXPR PORT_NATIVE_LAST "${PORT_NATIVE_N} - 1")
    foreach(PORT_NATIVE_I RANGE 0 ${PORT_NATIVE_LAST} 2)
      math(EXPR PORT_NATIVE_J "${PORT_NATIVE_I} + 1")
      list(GET PORT_NATIVE_COPIES ${PORT_NATIVE_I} PORT_NATIVE_F)
      list(GET PORT_NATIVE_COPIES ${PORT_NATIVE_J} PORT_NATIVE_WANT)
      if(NOT CMAKE_SCRIPT_MODE_FILE)
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${PORT_NATIVE_F}")
      endif()
      if(NOT EXISTS "${PORT_NATIVE_F}")
        message(FATAL_ERROR "native: ${PORT_NATIVE_F} is missing: run gen_port.py again")
      endif()
      file(SHA256 "${PORT_NATIVE_F}" PORT_NATIVE_GOT)
      if(NOT PORT_NATIVE_GOT STREQUAL PORT_NATIVE_WANT)
        message(FATAL_ERROR "native: ${PORT_NATIVE_F} is not the judged copy (sha256 ${PORT_NATIVE_GOT}, judged "
                            "${PORT_NATIVE_WANT}): run gen_port.py again, and nativiser apply/judge/record if it changed")
      endif()
    endforeach()
  endif()
  if(PORT_TX_NATIVE)
    list(REMOVE_ITEM PORT_TX ${PORT_TX_NATIVE})
  endif()
endif()
