set(LITHEDIT_SDK "${CMAKE_SOURCE_DIR}/sdk/inc")

function(lithedit_module target output)
    add_library(${target} MODULE ${ARGN})
    target_include_directories(${target} PRIVATE
        "${LITHEDIT_SDK}"
        "${CMAKE_SOURCE_DIR}/libs/stdlith"
        "${CMAKE_SOURCE_DIR}/libs/ltmem")
    target_compile_definitions(${target} PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX)
    set_target_properties(${target} PROPERTIES
        OUTPUT_NAME ${output}
        LIBRARY_OUTPUT_DIRECTORY_RELWITHDEBINFO "${CMAKE_BINARY_DIR}/RelWithDebInfo/game_modules")
endfunction()

add_subdirectory(client)
add_subdirectory(server)

# Jupiter requires both resource modules even when the viewer uses no string resources.
lithedit_module(lithedit_cres CRes empty_resource.cpp)
lithedit_module(lithedit_sres SRes empty_resource.cpp)

# Let the offline viewer draw at native pixels on mixed-DPI monitors.
target_sources(EXE_Lithtech PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/lithedit_dpi.manifest")
