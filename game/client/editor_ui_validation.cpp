#include "editor_ui.h"
#include "editor_link.h"
#include "editor_ui_shared.h"
#include <algorithm>

using namespace editor_ui_detail;

void EditorUi::DrawValidation(EditorLink& link, bool busy)
{
    const size_t errors = std::count_if(validationRows.begin(), validationRows.end(),
        [](const auto& row) { return row.error; });
    const size_t warnings = std::count_if(validationRows.begin(), validationRows.end(),
        [](const auto& row) { return !row.error && !row.info; });
    const char* labels[] = {"All", "Errors", "Warnings"};
    const size_t counts[] = {validationRows.size(), errors, warnings};
    for (int i = 0; i < 3; ++i)
    {
        const auto label = std::string(labels[i]) + " (" + std::to_string(counts[i]) + ")";
        if (ImGui::RadioButton(label.c_str(), validationFilter == i)) validationFilter = i;
        ImGui::SameLine();
    }
    ImGui::BeginDisabled(busy || validating);
    if (ThemeButton((std::string(icon::RefreshCw) + " Refresh").c_str())) link.Send("validate");
    ImGui::EndDisabled();
    if (validating)
    {
        ImGui::SameLine();
        ImGui::TextUnformatted("Validating...");
    }
    if (!ImGui::BeginTable("Findings", 3, ImGuiTableFlags_RowBg | ImGuiTableFlags_ScrollY |
                          ImGuiTableFlags_Resizable | ImGuiTableFlags_BordersInnerV))
        return;
    ImGui::TableSetupColumn("Object", ImGuiTableColumnFlags_WidthStretch, 1.0f);
    ImGui::TableSetupColumn("Message", ImGuiTableColumnFlags_WidthStretch, 3.0f);
    ImGui::TableSetupColumn("Check", ImGuiTableColumnFlags_WidthStretch, 1.0f);
    ImGui::TableSetupScrollFreeze(0, 1);
    ImGui::TableHeadersRow();
    auto focus = [&](const ValidationRef& ref)
    {
        if (!busy)
        {
            selectedActors.clear();
            if (ref.id) link.Send("focus-finding " + std::to_string(ref.id));
            else if (!ref.position.empty()) link.Send("focus-position " + ref.position);
        }
    };
    for (size_t i = 0; i < validationRows.size(); ++i)
    {
        const auto& row = validationRows[i];
        if ((validationFilter == 1 && !row.error) || (validationFilter == 2 && (row.error || row.info))) continue;
        ImGui::PushID(static_cast<int>(i));
        ImGui::TableNextRow();
        ImGui::TableNextColumn();
        const bool group = row.refs.size() > 1;
        bool expanded = false;
        if (group)
            expanded = ImGui::TreeNode((std::to_string(row.refs.size()) + " objects").c_str());
        else if (row.refs.empty())
            ImGui::TextUnformatted("World");
        else if (ImGui::Selectable(row.refs.front().name.c_str(), false, ImGuiSelectableFlags_SpanAllColumns))
            focus(row.refs.front());
        ImGui::TableNextColumn();
        ImGui::PushStyleColor(ImGuiCol_Text, row.error ? Error : row.info ? Accent : Warning);
        ImGui::TextWrapped("%s", row.message.c_str());
        ImGui::PopStyleColor();
        ImGui::TableNextColumn();
        ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(Accent), "%s", row.check.c_str());
        if (expanded)
        {
            for (const auto& ref : row.refs)
            {
                ImGui::TableNextRow();
                ImGui::TableNextColumn();
                ImGui::PushID(static_cast<int>(ref.id));
                if (ImGui::Selectable(ref.name.c_str(), false, ImGuiSelectableFlags_SpanAllColumns)) focus(ref);
                ImGui::PopID();
            }
            ImGui::TreePop();
        }
        ImGui::PopID();
    }
    ImGui::EndTable();
}
