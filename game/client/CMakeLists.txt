lithedit_module(lithedit_client CShell
    client_shell.cpp client_editor_protocol.cpp client_world_reload.cpp client_editor_input.cpp client_editor_context.cpp client_preview.cpp client_placement_ghost.cpp client_model_thumbnails.cpp
    viewer_crash.cpp camera_file.cpp free_camera.cpp editor_link.cpp
    editor_ui.cpp editor_ui_renderer.cpp editor_ui_details.cpp editor_ui_outliner.cpp editor_ui_assets.cpp editor_ui_content.cpp editor_ui_validation.cpp
    "${LITHEDIT_SDK}/ltmodule.cpp" "${LITHEDIT_SDK}/ltquatbase.cpp")
target_link_libraries(lithedit_client PRIVATE ltmem shell32 dbghelp)
target_compile_features(lithedit_client PRIVATE cxx_std_17)

set(imgui third_party/imgui)
target_sources(lithedit_client PRIVATE
    "${imgui}/imgui.cpp" "${imgui}/imgui_draw.cpp" "${imgui}/imgui_tables.cpp" "${imgui}/imgui_widgets.cpp"
    "${imgui}/backends/imgui_impl_dx9.cpp" "${imgui}/backends/imgui_impl_win32.cpp")
target_include_directories(lithedit_client PRIVATE "${imgui}")
target_link_libraries(lithedit_client PRIVATE d3d9 comctl32 "${LITHEDIT_D3DX_LIBRARY}")

set(editor_font_dir "${CMAKE_CURRENT_SOURCE_DIR}/fonts")
set(editor_font_header "${CMAKE_CURRENT_BINARY_DIR}/editor_fonts.h")
add_custom_command(OUTPUT "${editor_font_header}"
    COMMAND "${CMAKE_COMMAND}" "-DFONT_DIR=${editor_font_dir}" "-DOUTPUT=${editor_font_header}"
        -P "${CMAKE_CURRENT_SOURCE_DIR}/embed_editor_fonts.cmake"
    DEPENDS embed_editor_fonts.cmake
        "${editor_font_dir}/Inter-Regular.ttf" "${editor_font_dir}/Inter-SemiBold.ttf"
        "${editor_font_dir}/lucide.ttf"
    VERBATIM)
target_sources(lithedit_client PRIVATE "${editor_font_header}")
target_include_directories(lithedit_client PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
