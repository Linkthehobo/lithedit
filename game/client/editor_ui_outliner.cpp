#include "editor_ui.h"
#include "editor_link.h"
#include "editor_ui_shared.h"
#include <algorithm>
#include <sstream>

using namespace editor_ui_detail;

namespace
{
std::string DecodeBrushText(const std::string& encoded)
{
    if (encoded == "-") return {};
    std::string decoded;
    for (size_t index = 0; index + 1 < encoded.size(); index += 2)
    {
        const auto digit = [](char c) { return c <= '9' ? c - '0' : c - 'a' + 10; };
        decoded += char(digit(encoded[index]) * 16 + digit(encoded[index + 1]));
    }
    return decoded;
}

std::string FoldBrushName(std::string name)
{
    const int length = MultiByteToWideChar(CP_UTF8, 0, name.c_str(), -1, nullptr, 0);
    if (length <= 1) return name;
    std::wstring wide(length, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, name.c_str(), -1, wide.data(), length);
    CharLowerBuffW(wide.data(), length - 1);
    const int bytes = WideCharToMultiByte(CP_UTF8, 0, wide.data(), length - 1, nullptr, 0, nullptr, nullptr);
    name.resize(bytes);
    WideCharToMultiByte(CP_UTF8, 0, wide.data(), length - 1, name.data(), bytes, nullptr, nullptr);
    return name;
}
}

void EditorUi::BeginBrushList()
{
    brushRows.clear();
    brushIndices.clear();
    visibleRows.clear();
    brushCount = matchCount = 0;
    scrollRow = -1;
    filterChanged = true;
}

void EditorUi::AddBrushRecord(const std::string& record)
{
    std::istringstream fields(record);
    std::string kind, id, parent, name, hint;
    if (!(fields >> kind >> id >> parent >> name >> hint)) return;
    const auto owner = brushIndices.find(parent);
    const int parentIndex = owner == brushIndices.end() ? -1 : owner->second;
    auto label = DecodeBrushText(name);
    const bool group = kind == "g";
    brushIndices[id] = static_cast<int>(brushRows.size());
    brushRows.push_back({id, label, DecodeBrushText(hint), group ? "" : FoldBrushName(label),
                         parentIndex, parentIndex < 0 ? 0 : brushRows[parentIndex].depth + 1, group});
    if (!group) ++brushCount;
}

size_t EditorUi::EndBrushList()
{
    filterChanged = revealBrush = true;
    return brushCount;
}

void EditorUi::SelectBrush(const std::string& id)
{
    selectedGroup.clear();
    if (selectedBrush == id) return;
    selectedBrush = id;
    revealBrush = true;
}

void EditorUi::SelectGroup(const std::string& ids)
{
    std::istringstream input(ids);
    for (std::string id; input >> id;) selectedGroup.insert(id);
    faceMode = false;
}

void EditorUi::FilterOutliner()
{
    const auto query = FoldBrushName(search.data());
    std::vector<bool> matches(brushRows.size(), query.empty());
    std::vector<bool> expanded(brushRows.size());
    visibleRows.clear();
    matchCount = 0;
    scrollRow = -1;
    for (int index = static_cast<int>(brushRows.size()) - 1; index >= 0; --index)
    {
        const auto& row = brushRows[index];
        if (!row.group && row.searchName.find(query) != std::string::npos)
        {
            matches[index] = true;
            ++matchCount;
        }
        if (matches[index] && row.parent >= 0) matches[row.parent] = true;
    }
    for (int index = 0; index < static_cast<int>(brushRows.size()); ++index)
    {
        const auto& row = brushRows[index];
        const bool visible = matches[index] && (row.parent < 0 || expanded[row.parent]);
        expanded[index] = visible && (row.open || !query.empty());
        if (visible)
        {
            if (!row.group && row.id == selectedBrush) scrollRow = static_cast<int>(visibleRows.size());
            visibleRows.push_back(index);
        }
    }
    filterChanged = false;
}

void EditorUi::BeginRename(const std::string& key, const std::string& name)
{
    renameBuffer.fill(0);
    std::copy_n(name.begin(), (std::min)(name.size(), renameBuffer.size() - 1), renameBuffer.begin());
    renameKey = key;
    renameFocus = true;
}

bool EditorUi::DrawInlineName(EditorLink& link, const std::string& key)
{
    if (renameKey != key) return false;
    const bool focus = renameFocus;
    if (focus)
    {
        ImGui::SetKeyboardFocusHere();
        renameFocus = false;
    }
    ImGui::SetNextItemWidth(-FLT_MIN);
    ImGui::PushStyleVar(ImGuiStyleVar_FramePadding, ImVec2(2, 0));
    if (ImGui::InputText("##Rename", renameBuffer.data(), renameBuffer.size(),
        ImGuiInputTextFlags_EnterReturnsTrue | ImGuiInputTextFlags_AutoSelectAll))
    {
        SendNameEdit(link, key, renameBuffer.data());
        renameKey.clear();
    }
    else if (ImGui::IsItemDeactivated() || ImGui::IsKeyPressed(ImGuiKey_Escape, false))
        renameKey.clear();
    ImGui::PopStyleVar();
    return true;
}

void EditorUi::CopySelection(EditorLink& link) const
{
    std::string brushes, actors;
    const auto append = [](std::string& list, const std::string& id) {
        if (!list.empty()) list += ',';
        list += id;
    };
    if (selectedGroup.empty() && HasBrushSelection()) append(brushes, selectedBrush);
    for (const auto& id : selectedGroup) append(brushes, id);
    for (const auto id : selectedActors) append(actors, std::to_string(id));
    link.Send("clipboard-copy " + (brushes.empty() ? "-" : brushes) + ' ' + (actors.empty() ? "-" : actors));
}

void EditorUi::SetSelectionVisibility(EditorLink& link, const char* action) const
{
    if (!HasBrushSelection() && selectedActors.empty()) return;
    std::string command = std::string("set-hidden ") + action;
    if (selectedGroup.empty() && HasBrushSelection()) command += ' ' + selectedBrush;
    for (const auto& id : selectedGroup) command += ' ' + id;
    for (const auto id : selectedActors) command += ' ' + std::to_string(id);
    link.Send(command);
}

void EditorUi::DrawOutliner(EditorLink& link, bool busy)
{
    if (focusSearch)
    {
        ImGui::SetKeyboardFocusHere();
        focusSearch = false;
    }
    ImGui::SetNextItemWidth(-1);
    const bool queryChanged = ImGui::InputTextWithHint("##BrushSearch", "Search name, class, or model", search.data(),
                                                      search.size(), ImGuiInputTextFlags_EscapeClearsAll);
    if (queryChanged) filterChanged = true;
    if (revealBrush)
    {
        if (const auto found = brushIndices.find(selectedBrush); found != brushIndices.end())
            for (int parent = brushRows[found->second].parent; parent >= 0; parent = brushRows[parent].parent)
                brushRows[parent].open = true;
        filterChanged = true;
    }
    if (filterChanged) FilterOutliner();
    ImGui::TextDisabled("%zu of %zu brushes", matchCount, brushCount);
    const auto query = FoldBrushName(search.data());
    std::array<std::vector<const ActorRow*>, 7> categories;
    std::vector<std::string> range;
    for (int index : visibleRows)
        if (!brushRows[index].group) range.push_back(brushRows[index].id);
    for (const auto& actor : actorRows)
    {
        if (FoldBrushName(actor.name + " " + actor.type + " " + actor.model + " " + actor.subtype).find(query) == std::string::npos)
            continue;
        categories[ActorCategory(actor.type)].push_back(&actor);
    }
    for (size_t i = 0; i < categories.size(); ++i)
        if (actorGroups[i] || !query.empty())
            for (const auto* actor : categories[i])
                if (!lockedActors.count(actor->id) && !hiddenActors.count(actor->id)) range.push_back("a" + std::to_string(actor->id));

    const auto target = SelectionClassTarget();
    if (busy || (!renameKey.empty() && target != (renameKey.front() == 'a'
        ? "object " + renameKey.substr(1) : "brush " + renameKey)))
        renameKey.clear();
    const bool rename = !busy && !Typing() && ImGui::IsWindowFocused(ImGuiFocusedFlags_RootAndChildWindows)
        && ImGui::IsKeyPressed(ImGuiKey_F2, false);
    bool drawingRename = false;
    const auto select = [&](const std::string& key, bool actor)
    {
        const auto& keys = ImGui::GetIO();
        if (keys.KeyShift)
        {
            auto first = std::find(range.begin(), range.end(), rangeAnchor);
            auto last = std::find(range.begin(), range.end(), key);
            if (last == range.end()) return;
            if (first == range.end()) first = last;
            if (first > last) std::swap(first, last);
            selectedActors.clear();
            std::string command = "select-group";
            for (auto item = first; item <= last; ++item)
            {
                if (item->front() == 'a') selectedActors.insert(std::stoul(item->substr(1)));
                else command += ' ' + *item;
            }
            link.Send(command);
            return;
        }
        rangeAnchor = key;
        if (!keys.KeyCtrl) selectedActors.clear();
        if (actor)
        {
            const auto id = std::stoul(key.substr(1));
            if (!keys.KeyCtrl) link.Send("select-clear");
            if (!selectedActors.erase(id)) selectedActors.insert(id);
        }
        else
            link.Send(std::string(keys.KeyCtrl ? "toggle-brush " : "select-brush ") + key);
    };
    const float height = ImGui::GetFrameHeightWithSpacing();
    if ((revealBrush || queryChanged) && scrollRow >= 0)
        ImGui::SetNextWindowScroll(ImVec2(-1, (std::max)(0.0f, (scrollRow - 3) * height)));
    revealBrush = false;
    if (ImGui::BeginChild("OutlinerRows", ImVec2(0, -height), ImGuiChildFlags_Borders))
    {
        ImGui::SeparatorText("Brushes");
        ImGuiListClipper clipper;
        clipper.Begin(static_cast<int>(visibleRows.size()), height);
        ImGui::BeginDisabled(busy);
        while (clipper.Step())
            for (int index = clipper.DisplayStart; index < clipper.DisplayEnd; ++index)
            {
                auto& row = brushRows[visibleRows[index]];
                ImGui::PushID(visibleRows[index]);
                ImGui::SetCursorPosX(ImGui::GetCursorPosX() + row.depth * ImGui::GetTreeNodeToLabelSpacing());
                const bool visible = !hiddenActors.count(std::stoul(row.id));
                if (ThemeButton((std::string(visible ? icon::Eye : icon::EyeOff) + "###Eye").c_str(),
                                visible ? Selected : Metal))
                    link.Send(std::string(visible ? "set-hidden hide " : "set-hidden show ") + row.id);
                ImGui::SetItemTooltip("Toggle viewport visibility");
                ImGui::SameLine();
                const bool single = !row.group && target == "brush " + row.id;
                if (single && rename) BeginRename(row.id, row.name);
                if (DrawInlineName(link, row.id))
                {
                    drawingRename = true;
                    ImGui::PopID();
                    continue;
                }
                auto start = ImGui::GetCursorScreenPos();
                start.y += ImGui::GetStyle().FramePadding.y;
                if (ThemeSelectable("##Row", !row.group && (row.id == selectedBrush || selectedGroup.count(row.id)),
                                    ImGuiSelectableFlags_AllowDoubleClick, ImVec2(0, ImGui::GetFrameHeight())))
                {
                    if (row.group)
                    {
                        row.open = !row.open;
                        filterChanged = true;
                    }
                    else if (single && ImGui::IsMouseDoubleClicked(0) &&
                        ImGui::GetMousePos().x <= start.x + ImGui::CalcTextSize(row.name.c_str()).x + ImGui::GetFontSize() * 2)
                        BeginRename(row.id, row.name);
                    else select(row.id, false);
                }
                auto* draw = ImGui::GetWindowDrawList();
                const std::string prefix = row.group
                    ? std::string(row.open || search[0] ? "- " : "+ ") + icon::Folder + " "
                    : std::string(icon::BrickWall) + " ";
                const std::string label = prefix + row.name;
                draw->AddText(start, ImGui::GetColorU32(ImGuiCol_Text), label.c_str());
                if (!row.group)
                {
                    const auto brushType = row.hint.empty() ? std::string("Brush") : "Brush / " + row.hint;
                    draw->AddText(ImVec2(start.x + ImGui::CalcTextSize(label.c_str()).x + 8, start.y),
                                  ImGui::GetColorU32(Accent), brushType.c_str());
                }
                ImGui::PopID();
            }
        ImGui::SeparatorText("Objects");
        constexpr const char* groups[] = {"Lights", "Gameplay", "Props", "AI", "Sound", "Volumes", "Other"};
        for (size_t i = 0; i < categories.size(); ++i)
        {
            if (categories[i].empty()) continue;
            const bool open = actorGroups[i] || !query.empty();
            if (ImGui::Selectable((std::string(open ? "-  " : "+  ") + groups[i]).c_str()))
                actorGroups[i] = !actorGroups[i];
            if (!open || !ImGui::BeginTable(groups[i], 4, ImGuiTableFlags_RowBg | ImGuiTableFlags_SizingStretchProp))
                continue;
            ImGui::TableSetupColumn("NAME", ImGuiTableColumnFlags_WidthStretch, 1.4f);
            ImGui::TableSetupColumn(icon::Eye, ImGuiTableColumnFlags_WidthFixed, ImGui::GetFrameHeight());
            ImGui::TableSetupColumn(icon::Lock, ImGuiTableColumnFlags_WidthFixed, ImGui::GetFrameHeight());
            ImGui::TableSetupColumn("TYPE", ImGuiTableColumnFlags_WidthStretch, 1);
            ImGui::TableHeadersRow();
            ImGuiListClipper actors;
            actors.Begin(static_cast<int>(categories[i].size()));
            while (actors.Step())
                for (int index = actors.DisplayStart; index < actors.DisplayEnd; ++index)
                {
                    const auto& actor = *categories[i][index];
                    ImGui::PushID(static_cast<int>(actor.id));
                    ImGui::TableNextRow();
                    ImGui::TableNextColumn();
                    const auto label = std::string(ActorIcon(actor.type)) + " " + (actor.name.empty() ? actor.type : actor.name) + "###name";
                    ImGui::BeginDisabled(lockedActors.count(actor.id) != 0 || hiddenActors.count(actor.id) != 0);
                    const auto id = std::to_string(actor.id);
                    const auto key = "a" + id;
                    const bool single = target == "object " + id && !lockedActors.count(actor.id);
                    if (single && rename) BeginRename(key, actor.name);
                    const bool editing = DrawInlineName(link, key);
                    drawingRename |= editing;
                    const bool selected = selectedActors.count(actor.id) != 0;
                    if (selected) ImGui::TableSetBgColor(ImGuiTableBgTarget_RowBg0, Slot.bottom);
                    ImGui::PushFont(headingFont);
                    const bool clicked = !editing && ThemeSelectable(label.c_str(), selected, ImGuiSelectableFlags_AllowDoubleClick);
                    ImGui::PopFont();
                    if (clicked)
                    {
                        if (single && ImGui::IsMouseDoubleClicked(0) &&
                            ImGui::GetMousePos().x <= ImGui::GetItemRectMin().x + ImGui::CalcTextSize(label.c_str(), nullptr, true).x)
                            BeginRename(key, actor.name);
                        else if (!single || ImGui::GetIO().KeyCtrl || ImGui::GetIO().KeyShift)
                            select(key, true);
                    }
                    ImGui::EndDisabled();
                    ImGui::TableNextColumn();
                    bool visible = !hiddenActors.count(actor.id);
                    if (ThemeButton((std::string(visible ? icon::Eye : icon::EyeOff) + "###Eye").c_str(),
                                    visible ? Selected : Metal))
                        link.Send(std::string(visible ? "set-hidden hide " : "set-hidden show ") + id);
                    ImGui::SetItemTooltip("Show object in viewport");
                    ImGui::TableNextColumn();
                    bool locked = lockedActors.count(actor.id) != 0;
                    if (ThemeButton((std::string(locked ? icon::Lock : icon::LockOpen) + "###Lock").c_str(),
                                    locked ? Selected : Metal))
                    {
                        if (!locked)
                        {
                            lockedActors.insert(actor.id);
                            selectedActors.erase(actor.id);
                        }
                        else lockedActors.erase(actor.id);
                    }
                    ImGui::SetItemTooltip("Prevent selection");
                    ImGui::TableNextColumn();
                    const auto& summary = actor.subtype.empty() ? actor.type : actor.subtype;
                    ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(Accent), "%s", summary.c_str());
                    if (!actor.model.empty()) ImGui::SetItemTooltip("%s", actor.model.c_str());
                    ImGui::PopID();
                }
            ImGui::EndTable();
        }
        ImGui::EndDisabled();
    }
    ImGui::EndChild();
    if (!drawingRename && !renameFocus) renameKey.clear();
    ImGui::Text("%zu actors \xC2\xB7 %zu selected", actorRows.size(), selectedActors.size());
}
