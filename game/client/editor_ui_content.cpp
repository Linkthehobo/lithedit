#include "editor_ui.h"
#include "editor_link.h"
#include "editor_ui_shared.h"
#include <algorithm>

using namespace editor_ui_detail;

void EditorUi::EndPlacementList()
{
    placementReady = true;
    if (std::none_of(placementRows.begin(), placementRows.end(), [&](const auto& row) {
            return row.id == placementSelection;
        }))
        placementSelection = 0;
}

void EditorUi::RememberPlacement(uint32_t slot)
{
    recentPlacements.erase(std::remove(recentPlacements.begin(), recentPlacements.end(), slot),
                           recentPlacements.end());
    recentPlacements.insert(recentPlacements.begin(), slot);
    if (recentPlacements.size() > 8) recentPlacements.pop_back();
}

void EditorUi::DrawContent(EditorLink& link, bool busy, const std::string& ray)
{
    if (dragSlot && !ImGui::IsMouseDown(ImGuiMouseButton_Left))
    {
        if (OverViewport() && !busy) droppedSlot = dragSlot;
        dragSlot = 0;
    }
    if (!placementRequested && !busy)
    {
        link.Send("list-placement");
        placementRequested = true;
    }
    constexpr const char* categories[] = {
        "Lights & effects", "Gameplay helpers", "Props", "AI", "Sound", "Volumes", "Other"
    };
    size_t counts[std::size(categories)]{};
    size_t presets = 0;
    for (const auto& row : placementRows)
    {
        ++counts[ActorCategory(row.type)];
        if (!row.model.empty()) ++presets;
    }
    ImGui::PushStyleColor(ImGuiCol_ChildBg, Well);
    if (ImGui::BeginChild("PlaceCategories", ImVec2(ImGui::GetFontSize() * 11, 0), ImGuiChildFlags_Borders))
    {
        const auto folder = [&](int index, const char* name, size_t count) {
            ImGui::PushID(index);
            if (FolderRow(name, count, placementCategory == index)) placementCategory = index;
            ImGui::PopID();
        };
        ImGui::SetNextItemOpen(true, ImGuiCond_Once);
        if (ImGui::TreeNode((std::string(icon::Folder) + " Place###PlaceRoot").c_str()))
        {
            folder(-1, "All", placementRows.size());
            for (const int index : {1, 0, 2, 3, 4, 5, 6})
                folder(index, categories[index], counts[index]);
            folder(7, "Presets", presets);
            ImGui::TreePop();
        }
    }
    ImGui::EndChild();
    ImGui::PopStyleColor();
    ImGui::SameLine();
    if (ImGui::BeginChild("PlaceEntries"))
    {
        ImGui::SetNextItemWidth(220);
        ImGui::InputTextWithHint("##PlaceSearch", "Search class or model", placementSearch.data(),
                                 placementSearch.size(), ImGuiInputTextFlags_EscapeClearsAll);
        ImGui::SameLine();
        if (ThemeButton(placementGrid ? "List" : "Grid")) placementGrid = !placementGrid;
        ImGui::SameLine();
        const auto needle = LowerAscii(placementSearch.data());
        const auto visible = [&](const PlacementRow& row) {
            const bool categoryMatches = placementCategory == 7 ? !row.model.empty()
                : placementCategory < 0 || static_cast<size_t>(placementCategory) == ActorCategory(row.type);
            return categoryMatches && LowerAscii(row.type + " " + row.model).find(needle) != std::string::npos;
        };
        const bool canPlace = !busy && !ray.empty()
            && std::any_of(placementRows.begin(), placementRows.end(), [&](const auto& row) {
                return row.id == placementSelection;
            });
        const auto place = [&](uint32_t id) { link.Send("object-place " + std::to_string(id) + " " + ray); };
        ImGui::BeginDisabled(!canPlace);
        if (ThemeButton("+ Place")) place(placementSelection);
        ImGui::EndDisabled();

        const auto interact = [&](const PlacementRow& row, const std::string& name) {
            if (!busy && !ray.empty() && ImGui::IsItemHovered() && ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left))
            {
                placementSelection = row.id;
                place(row.id);
            }
            if (!busy && ImGui::BeginDragDropSource(ImGuiDragDropFlags_SourceNoDisableHover))
            {
                ImGui::SetDragDropPayload("LITHEDIT_PLACE", &row.id, sizeof row.id);
                ImGui::TextUnformatted(name.c_str());
                ImGui::EndDragDropSource();
                placementSelection = dragSlot = row.id;
            }
        };
        if (!recentPlacements.empty())
        {
            const float height = ImGui::GetFrameHeightWithSpacing() + ImGui::GetStyle().ScrollbarSize;
            if (ImGui::BeginChild("Recent", ImVec2(0, height), 0, ImGuiWindowFlags_HorizontalScrollbar))
            {
                ImGui::AlignTextToFramePadding();
                ImGui::TextUnformatted("Recent");
                for (const auto slot : recentPlacements)
                {
                    const auto row = std::find_if(placementRows.begin(), placementRows.end(),
                                                  [slot](const auto& entry) { return entry.id == slot; });
                    if (row == placementRows.end()) continue;
                    const auto name = row->model.empty() ? row->type
                        : row->model.substr(row->model.find_last_of("/\\") + 1);
                    ImGui::SameLine();
                    ImGui::PushID(static_cast<int>(slot));
                    if (ImGui::SmallButton(name.c_str())) placementSelection = slot;
                    interact(*row, name);
                    ImGui::PopID();
                }
            }
            ImGui::EndChild();
        }

        if (ImGui::BeginChild("PlaceTiles"))
        {
            if (!placementReady) ImGui::TextDisabled("Loading templates...");
            else if (placementRows.empty()) ImGui::TextDisabled("No placement templates");
            const float pitch = 142;
            const int columns = (std::max)(1, static_cast<int>(ImGui::GetContentRegionAvail().x / pitch));
            const float lines = ImGui::GetTextLineHeightWithSpacing() * 2;
            const ImVec2 tile(132, ThumbSide + 4 + lines);
            int index = 0;
            thumbWanted.clear();
            for (const auto& row : placementRows)
            {
                if (!visible(row)) continue;
                const auto* glyph = ActorIcon(row.type);
                const auto name = row.model.empty() ? row.type : row.model.substr(row.model.find_last_of("/\\") + 1);
                const auto label = std::string(glyph) + " " + row.type
                    + (row.model.empty() ? "" : (placementGrid ? "\n" : "  ") + name);
                if (placementGrid && index++ % columns) ImGui::SameLine();
                ImGui::PushID(static_cast<int>(row.id));
                if (ThemeSelectable(placementGrid ? "##tile" : label.c_str(), placementSelection == row.id,
                                      0, placementGrid ? tile : ImVec2(0, 0)))
                    placementSelection = row.id;
                interact(row, name);
                if (placementGrid)
                {
                    const auto corner = ImGui::GetItemRectMin();
                    auto* draw = ImGui::GetWindowDrawList();
                    const auto thumb = modelThumbs.find(row.id);
                    const ImVec2 picture(corner.x + (ImGui::GetItemRectSize().x - ThumbSide) / 2, corner.y + 3);
                    TileFrame(picture, ThumbSide, placementSelection == row.id);
                    if (thumb != modelThumbs.end() && thumb->second.image)
                        draw->AddImage(reinterpret_cast<ImTextureID>(thumb->second.image), picture,
                                       ImVec2(picture.x + ThumbSide, picture.y + ThumbSide));
                    else
                    {
                        const float size = ImGui::GetFontSize() * 2;
                        draw->AddText(ImGui::GetFont(), size, ImVec2(picture.x + (ThumbSide - size) / 2, picture.y + (ThumbSide - size) / 2),
                                      ImGui::GetColorU32(ImGuiCol_TextDisabled), glyph);
                    }
                    draw->PushClipRect(corner, ImGui::GetItemRectMax(), true);
                    ImGui::PushFont(headingFont);
                    draw->AddText(ImVec2(corner.x + 4, picture.y + ThumbSide + 2), ImGui::GetColorU32(Value),
                                  name.c_str());
                    ImGui::PopFont();
                    draw->PopClipRect();
                    // Only tiles on screen ask for a picture.
                    if (thumb == modelThumbs.end() && ImGui::IsItemVisible()) thumbWanted.push_back(row.id);
                }
                if (ImGui::IsItemHovered())
                    ImGui::SetTooltip("%s\n%s", row.model.empty() ? row.type.c_str() : row.model.c_str(),
                                      row.source.empty() ? "Current map" : row.source.c_str());
                ImGui::PopID();
            }
        }
        ImGui::EndChild();
    }
    ImGui::EndChild();
}
