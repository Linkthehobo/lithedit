#pragma once

#include "editor_ui_icons.h"
#include <string>

namespace editor_ui_detail {
constexpr auto Window = IM_COL32(11, 14, 20, 255);
constexpr auto Panel = IM_COL32(17, 21, 31, 255);
constexpr auto Well = IM_COL32(10, 13, 19, 255);
constexpr auto Field = IM_COL32(9, 12, 18, 255);
constexpr auto Outline = IM_COL32(50, 58, 72, 255);
constexpr auto Accent = IM_COL32(129, 161, 191, 255);
constexpr auto Value = IM_COL32(215, 233, 254, 255);
constexpr auto Body = IM_COL32(194, 203, 214, 255);  // plain text; Value stays for numbers and names
constexpr auto Heading = IM_COL32(247, 247, 247, 255);
constexpr auto Error = IM_COL32(234, 1, 1, 255);
constexpr auto Warning = IM_COL32(224, 179, 84, 255);
constexpr auto WhiteEdge = IM_COL32(241, 243, 245, 255);
constexpr ImU32 AxisColors[] = {IM_COL32(224, 64, 64, 255), IM_COL32(92, 191, 106, 255),
                                IM_COL32(90, 142, 230, 255)};
constexpr ImGuiWindowFlags FixedPanel = ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoResize
    | ImGuiWindowFlags_NoSavedSettings;

struct Surface { ImU32 top, bottom, edge; };
constexpr Surface Metal{IM_COL32(52, 57, 64, 255), IM_COL32(34, 38, 44, 255), IM_COL32(72, 79, 88, 255)};
constexpr Surface Header{IM_COL32(32, 36, 42, 255), IM_COL32(23, 26, 31, 255), Outline};
constexpr Surface Slot{IM_COL32(54, 59, 82, 255), IM_COL32(26, 30, 49, 255), IM_COL32(163, 168, 174, 255)};
constexpr Surface Selected{Slot.top, Slot.bottom, WhiteEdge};
constexpr Surface Alert{IM_COL32(106, 9, 9, 255), IM_COL32(46, 12, 12, 255), IM_COL32(236, 233, 233, 255)};

inline void Paint(ImVec2 min, ImVec2 max, Surface surface)
{
    auto* draw = ImGui::GetWindowDrawList();
    const auto top = ImGui::GetColorU32(surface.top), bottom = ImGui::GetColorU32(surface.bottom);
    draw->AddRectFilledMultiColor(min, max, top, top, bottom, bottom);
    draw->AddRect(min, max, ImGui::GetColorU32(surface.edge));
}

inline bool ThemeButton(const char* label, Surface surface = Metal)
{
    const auto min = ImGui::GetCursorScreenPos();
    const auto text = ImGui::CalcTextSize(label, nullptr, true);
    const auto padding = ImGui::GetStyle().FramePadding;
    const ImVec2 size(text.x + 2 * padding.x, ImGui::GetFrameHeight());
    Paint(min, ImVec2(min.x + size.x, min.y + size.y), surface);
    ImGui::PushStyleColor(ImGuiCol_Button, ImU32(0));
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered, IM_COL32(255, 255, 255, 20));
    ImGui::PushStyleColor(ImGuiCol_ButtonActive, IM_COL32(255, 255, 255, 35));
    ImGui::PushStyleVar(ImGuiStyleVar_FrameBorderSize, 0);
    const bool pressed = ImGui::Button(label, size);
    ImGui::PopStyleVar();
    ImGui::PopStyleColor(3);
    return pressed;
}

inline bool ThemeSelectable(const char* label, bool selected, ImGuiSelectableFlags flags = 0,
                            ImVec2 size = ImVec2(0, 0))
{
    const bool pressed = ImGui::Selectable(label, selected, flags, size);
    if (selected && ImGui::IsItemVisible())
        ImGui::GetWindowDrawList()->AddRect(ImGui::GetItemRectMin(), ImGui::GetItemRectMax(),
                                           ImGui::GetColorU32(WhiteEdge));
    return pressed;
}

inline void TileFrame(ImVec2 picture, float side, bool selected)
{
    const auto edge = selected || ImGui::IsItemFocused() ? WhiteEdge : ImGui::IsItemHovered() ? Slot.edge : Outline;
    Paint(ImGui::GetItemRectMin(), ImGui::GetItemRectMax(), {Well, Well, edge});
    Paint(picture, ImVec2(picture.x + side, picture.y + side), Slot);
}

inline bool FolderRow(const char* name, size_t count, bool selected)
{
    const auto label = std::string(icon::Folder) + " " + name;
    const auto total = std::to_string(count);
    const auto min = ImGui::GetCursorScreenPos();
    const float width = ImGui::GetContentRegionAvail().x;
    const float right = min.x + width - ImGui::CalcTextSize(total.c_str()).x - 3;
    if (selected)
    {
        const auto spacing = ImGui::GetStyle().ItemSpacing;
        Paint(ImVec2(min.x - spacing.x * 0.5f, min.y - spacing.y * 0.5f),
              ImVec2(min.x + width + spacing.x * 0.5f,
                     min.y + ImGui::GetTextLineHeight() + spacing.y * 0.5f), Selected);
        ImGui::PushStyleColor(ImGuiCol_Header, ImU32(0));
        ImGui::PushStyleColor(ImGuiCol_HeaderHovered, IM_COL32(255, 255, 255, 20));
        ImGui::PushStyleColor(ImGuiCol_HeaderActive, IM_COL32(255, 255, 255, 35));
    }
    const bool pressed = ImGui::Selectable("##Folder", selected);
    if (selected) ImGui::PopStyleColor(3);
    auto* draw = ImGui::GetWindowDrawList();
    draw->PushClipRect(min, ImVec2(right - 4, ImGui::GetItemRectMax().y), true);
    draw->AddText(min, ImGui::GetColorU32(selected ? Heading : Accent), label.c_str());
    draw->PopClipRect();
    draw->AddText(ImVec2(right, min.y), ImGui::GetColorU32(Value), total.c_str());
    return pressed;
}

inline void AxisEdge(int axis)
{
    auto min = ImGui::GetItemRectMin();
    auto max = ImGui::GetItemRectMax();
    max.x = min.x + 3;
    ImGui::GetWindowDrawList()->AddRectFilled(min, max, ImGui::GetColorU32(AxisColors[axis]));
}

inline void UnderlineTab()
{
    const auto min = ImGui::GetItemRectMin(), max = ImGui::GetItemRectMax();
    ImGui::GetWindowDrawList()->AddLine(ImVec2(min.x, max.y - 1), ImVec2(max.x, max.y - 1), WhiteEdge, 2);
}

inline bool Section(const char* label, ImFont* font, bool tab = false)
{
    const auto min = ImGui::GetCursorScreenPos();
    const auto padding = ImGui::GetStyle().FramePadding;
    Paint(ImVec2(min.x - padding.x, min.y),
          ImVec2(min.x + ImGui::GetContentRegionAvail().x + padding.x, min.y + ImGui::GetFrameHeight()), Header);
    ImGui::PushFont(font);
    // Black title box hugging the arrow and label, separate from the header strip.
    const float labelEnd = min.x + ImGui::GetTreeNodeToLabelSpacing() + ImGui::CalcTextSize(label, nullptr, true).x + padding.x;
    ImGui::GetWindowDrawList()->AddRectFilled(ImVec2(min.x - padding.x * 0.5f, min.y + 2),
                                              ImVec2(labelEnd, min.y + ImGui::GetFrameHeight() - 2), IM_COL32(6, 8, 12, 255), 2);
    ImGui::GetWindowDrawList()->AddRect(ImVec2(min.x - padding.x * 0.5f, min.y + 2),
                                        ImVec2(labelEnd, min.y + ImGui::GetFrameHeight() - 2), Outline, 2);
    ImGui::PushStyleColor(ImGuiCol_Text, Heading);
    ImGui::PushStyleColor(ImGuiCol_Header, ImU32(0));
    ImGui::PushStyleColor(ImGuiCol_HeaderHovered, IM_COL32(255, 255, 255, 20));
    ImGui::PushStyleColor(ImGuiCol_HeaderActive, IM_COL32(255, 255, 255, 35));
    const bool open = ImGui::CollapsingHeader(label, ImGuiTreeNodeFlags_DefaultOpen);
    ImGui::PopStyleColor(4);
    if (tab && open)
    {
        const auto start = ImGui::GetItemRectMin(), end = ImGui::GetItemRectMax();
        const float width = ImGui::GetTreeNodeToLabelSpacing() + ImGui::CalcTextSize(label).x + padding.x;
        ImGui::GetWindowDrawList()->AddLine(ImVec2(start.x + padding.x, end.y - 1),
                                           ImVec2(start.x + width, end.y - 1), WhiteEdge, 2);
    }
    ImGui::PopFont();
    return open;
}

inline std::string LowerAscii(std::string value)
{
    for (auto& c : value)
        if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
    return value;
}

inline size_t ActorCategory(const std::string& type)
{
    if (type == "Light" || type == "DirLight" || type == "LightGroup" || type == "Corona") return 0;
    if (type == "GameStartPoint" || type == "Teleporter" || type == "Terminal"
        || type.find("WorldService") == 0) return 1;
    if (type == "PropType" || type == "Plant") return 2;
    if (type.find("AI") == 0) return 3;
    if (type.find("Sound") != std::string::npos) return 4;
    if (type == "VisibilityArea" || type.find("Volume") != std::string::npos) return 5;
    return 6;
}

inline const char* ActorIcon(const std::string& type)
{
    constexpr const char* types[] = {icon::Lightbulb, icon::Flag, icon::Armchair, icon::User,
                                     icon::Volume2, icon::Box, icon::Box};
    return type == "World" ? icon::Globe : types[ActorCategory(type)];
}
}
