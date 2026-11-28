#include "editor_ui.h"
#include "editor_link.h"
#include "editor_ui_shared.h"
#include <algorithm>
#include <cmath>
#include <iomanip>
#include <limits>
#include <locale>
#include <sstream>

using namespace editor_ui_detail;

void EditorUi::ClearDetails()
{
    hasDetails = false;
    editingCentre = false;
    type.clear();
    lighting.clear();
    textures.clear();
    faceTexture.clear();
}

void EditorUi::SetDetails(const std::array<double, 3>& nextCentre, const std::array<double, 3>& nextSize)
{
    ClearDetails();
    hasDetails = true;
    centre = position = nextCentre;
    size = nextSize;
}

void EditorUi::SetActorSelection(std::optional<uint32_t> actor, std::optional<std::array<float, 3>> mixed)
{
    actorSelection = actor;
    if (mixed && mixedPivot != mixed) mixedPosition = *mixed;
    mixedPivot = mixed;
}

void EditorUi::SendSelectionEdit(EditorLink& link, const std::string& action) const
{
    if (selectedActors.empty())
    {
        link.Send(action);
        return;
    }
    std::vector<uint32_t> ids(selectedActors.begin(), selectedActors.end());
    std::sort(ids.begin(), ids.end());
    std::ostringstream command;
    command << "object-selection-edit ";
    for (size_t index = 0; index < ids.size(); ++index)
        command << (index ? "," : "") << ids[index];
    command << ' ' << action;
    link.Send(command.str());
}

static std::string JsonString(const std::string& value)
{
    constexpr char hex[] = "0123456789abcdef";
    std::string result = "\"";
    for (unsigned char c : value)
    {
        if (c == '"' || c == '\\') result += '\\';
        if (c < 32)
        {
            result += "\\u00";
            result += hex[c >> 4];
            result += hex[c & 15];
        }
        else result += static_cast<char>(c);
    }
    return result + '"';
}

void EditorUi::SendObjectField(EditorLink& link, uint32_t id, const std::string& field,
                               const std::string& json)
{
    pendingField = field;
    fieldError.clear();
    link.Send("object-set " + std::to_string(id) + " [" + JsonString(field) + "," + json + "]");
}

void EditorUi::SendNameEdit(EditorLink& link, const std::string& key, const std::string& value)
{
    if (key.front() == 'a')
        SendObjectField(link, std::stoul(key.substr(1)), "Name", JsonString(value));
    else
        link.Send("brush-rename " + key + " " + JsonString(value));
}

void EditorUi::DrawActorFields(EditorLink& link)
{
    constexpr double Degrees = 180.0 / 3.141592653589793;
    const auto draw = [&](ActorField& field)
    {
        ImGui::PushID(field.name.c_str());
        bool changed = false;
        bool commit = false;
        std::string payload;
        ImGui::SetNextItemWidth(-FLT_MIN);
        if (field.kind == "string")
        {
            std::vector<char> buffer((std::max)(size_t(4096), field.value.size() + 1024));
            std::copy(field.value.begin(), field.value.end(), buffer.begin());
            const auto name = LowerAscii(field.name);
            const char* hint = (name.find("model") != std::string::npos || name == "filename") ? "Model path"
                : (name.find("skin") != std::string::npos || name.find("texture") != std::string::npos)
                    ? "Texture path" : "";
            changed = ImGui::InputTextWithHint("##value", hint, buffer.data(), buffer.size(),
                ImGuiInputTextFlags_EnterReturnsTrue);
            if (changed) field.value = buffer.data();
            payload = JsonString(field.value);
            commit = changed;
        }
        else if (field.kind == "bool")
        {
            bool value = field.value == "true" || field.value == "1.0" || field.value == "1";
            commit = ImGui::Checkbox("##value", &value);
            payload = value ? "true" : "false";
            if (commit) field.value = payload;
        }
        else
        {
            auto input = field.value;
            for (char& c : input) if (c == '[' || c == ']' || c == ',') c = ' ';
            std::istringstream parsed(input);
            parsed.imbue(std::locale::classic());
            std::ostringstream result;
            result.imbue(std::locale::classic());
            result << std::setprecision(std::numeric_limits<double>::max_digits10);
            if (field.kind == "vector" || field.kind == "rotation" || field.kind == "color")
            {
                double values[3];
                if (parsed >> values[0] >> values[1] >> values[2])
                {
                    if (field.kind == "color")
                    {
                        float rgb[] = {float(values[0] / 255), float(values[1] / 255), float(values[2] / 255)};
                        changed = ImGui::ColorEdit3("##value", rgb);
                        if (changed) for (int i = 0; i < 3; ++i) values[i] = rgb[i] * 255;
                    }
                    else if (field.name == "Pos" || field.name == "Rotation" || field.name == "Scale")
                    {
                        const double multiplier = field.kind == "rotation" ? Degrees : 1;
                        for (int i = 0; i < 3; ++i)
                        {
                            values[i] *= multiplier;
                            ImGui::PushID(i);
                            ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(AxisColors[i]), "%c", "XYZ"[i]);
                            ImGui::SameLine();
                            ImGui::SetNextItemWidth(-FLT_MIN);
                            changed |= ImGui::DragScalar("##axis", ImGuiDataType_Double, &values[i],
                                                         field.name == "Pos" ? 0.25f : 0.1f);
                            AxisEdge(i);
                            values[i] /= multiplier;
                            commit |= ImGui::IsItemDeactivatedAfterEdit();
                            ImGui::PopID();
                        }
                    }
                    else
                    {
                        const double multiplier = field.kind == "rotation" ? Degrees : 1;
                        for (double& value : values) value *= multiplier;
                        changed = ImGui::DragScalarN("##value", ImGuiDataType_Double, values, 3, 0.1f);
                        for (double& value : values) value /= multiplier;
                    }
                    result << '[' << values[0] << ',' << values[1] << ',' << values[2] << ']';
                }
            }
            else if (field.kind == "real" || field.kind == "longint" || field.kind == "long")
            {
                double value;
                if (parsed >> value)
                {
                    const bool integral = field.kind != "real";
                    changed = ImGui::DragScalar("##value", ImGuiDataType_Double, &value,
                        integral ? 1.f : 0.1f, nullptr, nullptr, integral ? "%.0f" : "%.4f");
                    result << (integral ? std::round(value) : value);
                }
            }
            payload = result.str();
            if (payload.empty()) ImGui::TextWrapped("%s", field.value.c_str());
            else
            {
                commit |= ImGui::IsItemDeactivatedAfterEdit();
                if (changed) field.value = payload;
            }
        }
        if (commit && !payload.empty())
        {
            if (field.name == "Name")
                SendNameEdit(link, "a" + std::to_string(detailsId), field.value);
            else
                SendObjectField(link, detailsId, field.name, payload);
        }
        if (pendingField == field.name && !fieldError.empty())
            ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(Error), "%s", fieldError.c_str());
        ImGui::PopID();
    };
    for (auto& field : actorFields)
        if (field.name == "Name") draw(field);
    ImGui::TextWrapped("Stands on  %s%s%s", actorSurface == "-" ? "No surface below" : actorSurface.c_str(),
        actorTexture.empty() ? "" : "  ", actorTexture.c_str());
    if (Section("TRANSFORM", headingFont))
    {
        for (auto& field : actorFields)
            if (field.name == "Pos" || field.name == "Rotation" || field.name == "Scale")
            {
                ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(Accent), "%s", field.name == "Pos" ? "Position"
                    : field.name == "Rotation" ? "Rotation (degrees, X/Yaw/Z)" : "Scale");
                draw(field);
            }
    }
    if (Section("PROPERTIES", headingFont) && ImGui::BeginTable("ObjectProperties", 2, ImGuiTableFlags_RowBg | ImGuiTableFlags_Resizable))
    {
        for (auto& field : actorFields)
        {
            if (field.name == "Name" || field.name == "Pos" || field.name == "Rotation" || field.name == "Scale") continue;
            ImGui::TableNextRow();
            ImGui::TableNextColumn();
            ImGui::PushStyleColor(ImGuiCol_Text, Accent);
            ImGui::TextWrapped("%s", field.name.c_str());
            ImGui::PopStyleColor();
            ImGui::TableNextColumn();
            draw(field);
        }
        ImGui::EndTable();
    }
}

void EditorUi::DrawDetails(EditorLink& link, const std::string& selection, bool busy)
{
    if (selectedFaceCount)
        ImGui::Text("%d faces selected", selectedFaceCount);
    const auto card = [&](const std::string& name, const std::string& kind, const std::string& id,
                          const char* glyph, IDirect3DTexture9* thumbnail) {
        const float side = ImGui::GetFrameHeight() * 2;
        const float textHeight = 3 * ImGui::GetTextLineHeightWithSpacing() + 4;
        if (ImGui::BeginChild("SelectionCard", ImVec2(0, (std::max)(side, textHeight) + 2 * ImGui::GetStyle().WindowPadding.y),
                              ImGuiChildFlags_Borders, ImGuiWindowFlags_NoScrollbar))
        {
            const auto min = ImGui::GetCursorScreenPos();
            const ImVec2 max(min.x + side, min.y + side);
            Paint(min, max, Slot);
            auto* draw = ImGui::GetWindowDrawList();
            if (thumbnail)
                draw->AddImage(reinterpret_cast<ImTextureID>(thumbnail), min, max);
            else
            {
                const float size = ImGui::GetFontSize() * 2;
                draw->AddText(ImGui::GetFont(), size, ImVec2(min.x + (side - size) / 2, min.y + (side - size) / 2),
                              ImGui::GetColorU32(Value), glyph);
            }
            ImGui::Dummy(ImVec2(side, side));
            ImGui::SameLine();
            ImGui::BeginGroup();
            ImGui::PushFont(headingFont);
            ImGui::TextUnformatted(name.c_str());
            const auto badge = [](const std::string& text, Surface surface) {
                const auto min = ImGui::GetCursorScreenPos();
                const auto size = ImGui::CalcTextSize(text.c_str());
                Paint(min, ImVec2(min.x + size.x + 8, min.y + size.y + 2), surface);
                ImGui::GetWindowDrawList()->AddText(ImVec2(min.x + 4, min.y + 1), Heading, text.c_str());
                ImGui::Dummy(ImVec2(size.x + 8, size.y + 2));
            };
            badge(kind, Slot);
            ImGui::SameLine();
            ImGui::TextDisabled("#%s", id.c_str());
            if (dirty)
            {
                badge("UNSAVED", Alert);
            }
            ImGui::PopFont();
            ImGui::EndGroup();
        }
        ImGui::EndChild();
    };
    if (actorSelection)
    {
        const auto row = std::find_if(actorRows.begin(), actorRows.end(), [&](const auto& entry) {
            return entry.id == *actorSelection;
        });
        if (row == actorRows.end()) return;
        IDirect3DTexture9* image = nullptr;
        if (!row->model.empty())
        {
            const auto model = LowerAscii(row->model);
            for (const auto& entry : placementRows)
            {
                if (LowerAscii(entry.model) != model) continue;
                const auto thumb = modelThumbs.find(entry.id);
                if (thumb != modelThumbs.end() && thumb->second.image)
                {
                    image = thumb->second.image;
                    break;
                }
            }
        }
        card(row->name.empty() ? row->type : row->name, row->type, std::to_string(row->id),
             ActorIcon(row->type), image);
        ImGui::BeginDisabled(busy);
        if (detailsId == row->id) DrawActorFields(link);
        else ImGui::TextDisabled("Loading properties...");
        ImGui::EndDisabled();
        return;
    }
    if (mixedPivot)
    {
        ImGui::Text("%zu %s selected", selectedActors.size(), selectedActors.size() == 1 ? "object" : "objects");
        if (!Section("TRANSFORM", headingFont)) return;
        ImGui::BeginDisabled(busy);
        ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(Accent), "Position");
        bool apply = false;
        for (int axis = 0; axis < 3; ++axis)
        {
            ImGui::PushID(axis);
            ImGui::SetNextItemWidth(-FLT_MIN);
            apply |= ImGui::InputFloat("##mixed", &mixedPosition[axis], 0, 0, "%.4f",
                                       ImGuiInputTextFlags_EnterReturnsTrue);
            AxisEdge(axis);
            ImGui::PopID();
        }
        if (apply)
        {
            std::ostringstream command;
            command.imbue(std::locale::classic());
            command << std::setprecision(std::numeric_limits<float>::max_digits10) << "translate";
            for (size_t axis = 0; axis < 3; ++axis) command << ' ' << mixedPosition[axis] - (*mixedPivot)[axis];
            SendSelectionEdit(link, command.str());
            mixedPosition = *mixedPivot;
        }
        ImGui::EndDisabled();
        ImGui::TextDisabled("Rotate and scale with the viewport gizmos.");
        return;
    }
    if (!hasDetails)
    {
        ImGui::TextDisabled("Select a brush or object in the viewport.");
        return;
    }

    if (selectedGroup.empty())
    {
        if (const auto row = brushIndices.find(selectedBrush); row != brushIndices.end())
        {
            std::array<char, 4096> name{};
            const auto& label = brushRows[row->second].name;
            card(label, "BRUSH", selectedBrush, icon::BrickWall, nullptr);
            std::copy_n(label.begin(), (std::min)(label.size(), name.size() - 1), name.begin());
            ImGui::BeginDisabled(busy);
            if (ImGui::InputText("Name", name.data(), name.size(), ImGuiInputTextFlags_EnterReturnsTrue))
                SendNameEdit(link, selectedBrush, name.data());
            ImGui::EndDisabled();
        }
    }
    else ImGui::TextWrapped("%s", selection.c_str());
    ImGui::Spacing();
    if (Section("CENTRE", headingFont))
    {
        const bool enter = editingCentre && (ImGui::IsKeyPressed(ImGuiKey_Enter)
            || ImGui::IsKeyPressed(ImGuiKey_KeypadEnter));
        ImGui::BeginDisabled(busy);
        editingCentre = false;
        constexpr const char* axes[] = {"X", "Y", "Z"};
        for (int axis = 0; axis < 3; ++axis)
        {
            ImGui::SetNextItemWidth(-32);
            ImGui::PushID(axis);
            ImGui::InputDouble("##position", &position[axis], 0, 0, "%.6f");
            AxisEdge(axis);
            editingCentre |= ImGui::IsItemActive();
            ImGui::PopID();
            ImGui::SameLine();
            ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(AxisColors[axis]), "%s", axes[axis]);
        }
        ImGui::BeginDisabled(position == centre);
        if (ThemeButton("Apply position") || (enter && !busy && position != centre))
        {
            std::ostringstream command;
            command.imbue(std::locale::classic());
            command << std::setprecision(std::numeric_limits<double>::max_digits10)
                << "set-centre " << position[0] << ' ' << position[1] << ' ' << position[2];
            link.Send(command.str());
        }
        ImGui::EndDisabled();
        ImGui::EndDisabled();

    }
    else editingCentre = false;

    if (Section("BRUSH", headingFont))
    {
        ImGui::Text("Size  %.6g / %.6g / %.6g", size[0], size[1], size[2]);
        ImGui::Text("Type  %s", type.empty() ? "-" : type.c_str());
        ImGui::Text("Lighting  %s", lighting.empty() ? "-" : lighting.c_str());
    }
    if (Section("TEXTURES", headingFont))
    {
        if (textures.empty()) ImGui::TextDisabled("None");
        for (const auto& texture : textures)
            ImGui::TextWrapped("%s", texture.c_str());
    }
    if (selectedGroup.empty() && Section("TEXTURE ALIGN", headingFont))
    {
        ImGui::BeginDisabled(busy || (faceMode && faceTexture.empty()));
        ImGui::SetNextItemWidth(82);
        ImGui::InputDouble("Shift step", &textureShiftStep, 0, 0, "%.6g");
        const auto action = [&](const char* glyph, const char* label, const char* name, double value = 0,
                                bool takesValue = false) {
            if (!ThemeButton((std::string(glyph) + " " + label).c_str())) return;
            std::ostringstream command;
            command.imbue(std::locale::classic());
            command << "texture-align " << (faceMode ? "face " : "brush ") << name;
            if (takesValue)
                command << ' ' << std::setprecision(std::numeric_limits<double>::max_digits10) << value;
            link.Send(command.str());
        };
        const double step = std::isfinite(textureShiftStep) ? std::clamp(textureShiftStep, 0.0, 1e9) : 8.0;
        action(icon::Move, "-U", "shift_u", -step, true);
        ImGui::SameLine();
        action(icon::Move, "+U", "shift_u", step, true);
        ImGui::SameLine();
        action(icon::Move, "-V", "shift_v", -step, true);
        ImGui::SameLine();
        action(icon::Move, "+V", "shift_v", step, true);
        action(icon::RotateCw, "-15", "rotate", -15, true);
        ImGui::SameLine();
        action(icon::RotateCw, "+15", "rotate", 15, true);
        ImGui::SameLine();
        action(icon::RotateCw, "-90", "rotate", -90, true);
        ImGui::SameLine();
        action(icon::RotateCw, "+90", "rotate", 90, true);
        action(icon::Scaling, "x2", "scale", 2, true);
        ImGui::SameLine();
        action(icon::Scaling, "/2", "scale", 0.5, true);
        action(icon::Move, "Flip U", "flip_u");
        ImGui::SameLine();
        action(icon::Move, "Flip V", "flip_v");
        action(icon::Scaling, "Fit", "fit");
        ImGui::SameLine();
        action(icon::Undo2, "Reset", "reset");
        ImGui::EndDisabled();
    }
}
