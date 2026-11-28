#include "editor_ui.h"
#include "editor_ui_shared.h"
#include "editor_fonts.h"
#include "iltclient.h"
#include "backends/imgui_impl_dx9.h"
#include "backends/imgui_impl_win32.h"
#include <algorithm>
#include <commctrl.h>
#include <d3d9.h>

using namespace editor_ui_detail;


extern IMGUI_IMPL_API LRESULT ImGui_ImplWin32_WndProcHandler(HWND, UINT, WPARAM, LPARAM);

namespace {
void* Hook(ILTClient& client, const char* name)
{
    void* value = nullptr;
    client.GetEngineHook(const_cast<char*>(name), &value);
    return value;
}
}

void EditorUi::ConfigureAppearance(int pixels)
{
    auto& style = ImGui::GetStyle();
    style = ImGuiStyle{};
    ImGui::StyleColorsDark();
    style.FrameRounding = 3;
    style.PopupRounding = 4;
    style.WindowPadding = ImVec2(10, 8);
    style.FramePadding = ImVec2(7, 4);
    style.ItemSpacing = ImVec2(8, 5);
    const auto set = [&](ImGuiCol slot, ImU32 color) {
        style.Colors[slot] = ImGui::ColorConvertU32ToFloat4(color);
    };
    style.WindowRounding = style.ChildRounding = 3;
    style.WindowBorderSize = style.ChildBorderSize = style.FrameBorderSize = 1;
    set(ImGuiCol_Text, Body);
    set(ImGuiCol_TextDisabled, Accent);
    set(ImGuiCol_Border, Outline);
    set(ImGuiCol_WindowBg, Panel);
    set(ImGuiCol_ScrollbarBg, Window);
    for (auto slot : {ImGuiCol_ChildBg, ImGuiCol_PopupBg})
        set(slot, Panel);
    for (auto slot : {ImGuiCol_TitleBg, ImGuiCol_TitleBgActive, ImGuiCol_TitleBgCollapsed,
                      ImGuiCol_MenuBarBg, ImGuiCol_TableHeaderBg, ImGuiCol_Separator})
        set(slot, Header.top);
    style.TabBorderSize = 1;
    for (auto slot : {ImGuiCol_Tab, ImGuiCol_TabSelected})
        set(slot, IM_COL32(6, 8, 12, 255));  // same black title box as Section
    set(ImGuiCol_TabHovered, Slot.top);
    set(ImGuiCol_TabSelectedOverline, 0);
    set(ImGuiCol_FrameBg, Field);
    set(ImGuiCol_Button, Metal.bottom);
    for (auto slot : {ImGuiCol_FrameBgHovered, ImGuiCol_ButtonHovered, ImGuiCol_HeaderHovered})
        set(slot, Metal.top);
    for (auto slot : {ImGuiCol_FrameBgActive, ImGuiCol_ButtonActive, ImGuiCol_HeaderActive,
                      ImGuiCol_Header, ImGuiCol_TextSelectedBg})
        set(slot, Slot.top);
    for (auto slot : {ImGuiCol_CheckMark, ImGuiCol_NavCursor, ImGuiCol_SliderGrab, ImGuiCol_SliderGrabActive})
        set(slot, Accent);
    style.ScaleAllSizes(pixels / 16.0f);

    auto& io = ImGui::GetIO();
    io.FontDefault = nullptr;
    io.Fonts->Clear();
    ImFontConfig embedded;
    embedded.FontDataOwnedByAtlas = false;
    embedded.OversampleH = 3;
    embedded.OversampleV = 2;
    embedded.RasterizerMultiply = 0.85f;  // DX9 blending makes Inter read heavy on dark panels
    ImFontConfig symbols = embedded;
    symbols.MergeMode = true;
    symbols.GlyphMinAdvanceX = float(pixels);
    const auto add = [&](unsigned char* data, int bytes) -> ImFont* {
        auto* font = io.Fonts->AddFontFromMemoryTTF(data, bytes, float(pixels), &embedded);
        if (!font || !io.Fonts->AddFontFromMemoryTTF(editor_fonts::lucide, sizeof editor_fonts::lucide,
                                                    float(pixels), &symbols, icon::Ranges))
            return nullptr;
        return font;
    };
    io.FontDefault = add(editor_fonts::Inter_Regular, sizeof editor_fonts::Inter_Regular);
    headingFont = io.FontDefault ? add(editor_fonts::Inter_SemiBold, sizeof editor_fonts::Inter_SemiBold) : nullptr;
    const auto useDefaultFont = [&] {
        io.Fonts->Clear();
        headingFont = nullptr;
        ImFontConfig config;
        config.SizePixels = float(pixels);
        io.FontDefault = io.Fonts->AddFontDefault(&config);
    };
    if (headingFont)
    {
        if (!io.Fonts->Build()) useDefaultFont();
        return;
    }
    io.Fonts->Clear();
    io.FontDefault = nullptr;

    wchar_t windows[MAX_PATH]{};
    const auto length = GetWindowsDirectoryW(windows, MAX_PATH);
    if (length && length < MAX_PATH)
    {
        const auto path = std::wstring(windows, length) + L"\\Fonts\\segoeui.ttf";
        if (FILE* font = _wfopen(path.c_str(), L"rb"))
        {
            fseek(font, 0, SEEK_END);
            const long bytes = ftell(font);
            rewind(font);
            if (bytes > 0)
            {
                void* data = IM_ALLOC(bytes);
                if (fread(data, 1, bytes, font) == static_cast<size_t>(bytes))
                    io.FontDefault = io.Fonts->AddFontFromMemoryTTF(data, bytes, float(pixels));
                else
                    IM_FREE(data);
            }
            fclose(font);
        }
    }
    if (!io.FontDefault || !io.Fonts->Build()) useDefaultFont();
}

EditorUi::~EditorUi()
{
    Shutdown();
}

void EditorUi::Initialize(ILTClient& client)
{
    textureClient = &client;
    window = static_cast<HWND>(Hook(client, "hwnd"));
    if (!window)
        return;
    IMGUI_CHECKVERSION();
    context = ImGui::CreateContext();
    ImGui::GetIO().IniFilename = nullptr;
    // LithTech controls the hardware cursor during right-button flight.
    ImGui::GetIO().ConfigFlags |= ImGuiConfigFlags_NoMouseCursorChange;
    if (!ImGui_ImplWin32_Init(window))
    {
        ImGui::DestroyContext(context);
        context = nullptr;
    }
    else if (!SetWindowSubclass(window, WindowProc, 1, reinterpret_cast<DWORD_PTR>(this)))
        Shutdown();
}

LRESULT CALLBACK EditorUi::WindowProc(HWND hwnd, UINT message, WPARAM wp, LPARAM lp,
                                    UINT_PTR id, DWORD_PTR state)
{
    auto& ui = *reinterpret_cast<EditorUi*>(state);
    ImGui::SetCurrentContext(ui.context);
    ui.TrackContextClick(message, wp, lp);
    ImGui_ImplWin32_WndProcHandler(hwnd, message, wp, lp);
    if (message == WM_NCDESTROY)
    {
        RemoveWindowSubclass(hwnd, WindowProc, id);
        ui.window = nullptr;
    }
    return DefSubclassProc(hwnd, message, wp, lp);
}

void EditorUi::ClearModelThumbnails()
{
    for (auto& item : modelThumbs)
        if (item.second.image) item.second.image->Release();
    modelThumbs.clear();
    thumbWanted.clear();
}

void EditorUi::SuspendRenderer()
{
    ClearThumbnails();
    ClearModelThumbnails();
    textureDevice = nullptr;
    if (renderer)
    {
        ImGui::SetCurrentContext(context);
        ImGui_ImplDX9_Shutdown();
        renderer = false;
    }
}

void EditorUi::Shutdown()
{
    if (!context)
        return;
    if (window)
        RemoveWindowSubclass(window, WindowProc, 1);
    ImGui::SetCurrentContext(context);
    SuspendRenderer();
    ImGui_ImplWin32_Shutdown();
    ImGui::DestroyContext(context);
    context = nullptr;
}

bool EditorUi::BeginFrame(ILTClient& client)
{
    if (!context || !window)
        return false;
    ImGui::SetCurrentContext(context);
    if (!renderer)
    {
        auto* device = static_cast<IDirect3DDevice9*>(Hook(client, "d3ddevice"));
        if (!device || !ImGui_ImplDX9_Init(device))
            return false;
        textureDevice = device;
        renderer = true;
    }
    ImGui_ImplWin32_NewFrame();
    const auto width = ImGui::GetIO().DisplaySize.x;
    const auto dpi = ImGui_ImplWin32_GetDpiScaleForHwnd(window);
    const int pixels = int(std::clamp((std::max)(16.0f * dpi, width / 113.0f), 16.0f, 28.0f) + 0.5f);
    if (pixels != fontPixels)
    {
        ImGui_ImplDX9_InvalidateDeviceObjects();
        ConfigureAppearance(pixels);
        fontPixels = pixels;
    }
    ImGui_ImplDX9_NewFrame();
    ImGui::NewFrame();
    return true;
}

void EditorUi::EndFrame()
{
    ImGui::Render();
}

void EditorUi::Render()
{
    if (renderer)
        ImGui_ImplDX9_RenderDrawData(ImGui::GetDrawData());
}

bool EditorUi::OverViewport() const
{
    if (!ImGui::IsMousePosValid())
        return false;
    return !ImGui::IsWindowHovered(ImGuiHoveredFlags_AnyWindow
        | ImGuiHoveredFlags_AllowWhenBlockedByActiveItem | ImGuiHoveredFlags_AllowWhenBlockedByPopup);
}

bool EditorUi::Typing() const
{
    return ImGui::GetIO().WantTextInput || !renameKey.empty();
}
