#include "client_shell.h"
#include <windowsx.h>

namespace
{
constexpr char FlyKeys[] = {'W', 'A', 'S', 'D', 'Q', 'E'};

bool Down(int key)
{
    return (GetAsyncKeyState(key) & 0x8000) != 0;
}
}

void EditorUi::TrackContextClick(UINT message, WPARAM wp, LPARAM lp)
{
    if (message == WM_RBUTTONDOWN || message == WM_RBUTTONDBLCLK)
    {
        rightPress = {GET_X_LPARAM(lp), GET_Y_LPARAM(lp)};
        contextPress = !contextBlocked && !ImGui::GetIO().WantCaptureMouse;
        rightClick.reset();
        for (int key : FlyKeys)
            if (Down(key)) contextPress = false;
    }
    if (!contextPress) return;
    if (message == WM_MOUSEMOVE || message == WM_RBUTTONUP)
    {
        const double dx = double(GET_X_LPARAM(lp)) - rightPress.x;
        const double dy = double(GET_Y_LPARAM(lp)) - rightPress.y;
        if (dx * dx + dy * dy >= 16) contextPress = false;
    }
    if (message == WM_KEYDOWN || message == WM_SYSKEYDOWN)
        for (int key : FlyKeys)
            if (wp == WPARAM(key)) contextPress = false;
    if (message == WM_MOUSEWHEEL || message == WM_LBUTTONDOWN ||
        message == WM_CANCELMODE || message == WM_KILLFOCUS)
        contextPress = false;
    if (message == WM_RBUTTONUP)
    {
        if (contextPress) rightClick = POINT{GET_X_LPARAM(lp), GET_Y_LPARAM(lp)};
        contextPress = false;
    }
}

std::optional<POINT> EditorUi::TakeContextClick(bool blocked)
{
    contextBlocked = blocked;
    for (int key : FlyKeys)
        if (Down(key) && Down(VK_RBUTTON)) contextPress = false;
    if (blocked) contextPress = false;
    const auto click = blocked ? std::nullopt : rightClick;
    rightClick.reset();
    return click;
}

void LitheditClientShell::UpdateBookmarkKeys(bool enabled, bool control)
{
    const bool otherModifier = Down(VK_SHIFT) || Down(VK_MENU) || Down(VK_LWIN) || Down(VK_RWIN);
    for (int slot = 0; slot < 10; ++slot)
    {
        const bool down = Down('0' + slot);
        if (down && !bookmarkKeys[slot] && enabled && !otherModifier)
        {
            auto command = ProtocolLine();
            if (control)
            {
                const auto pose = freeCamera.Pose(*g_pLTClient, camera);
                command << "bookmark-set " << slot << ' ' << pose.position.x
                    << ' ' << pose.position.y << ' ' << pose.position.z
                    << ' ' << pose.yaw << ' ' << pose.pitch;
            }
            else command << "bookmark-jump " << slot;
            link.Send(command.str());
        }
        bookmarkKeys[slot] = down;
    }
}

void LitheditClientShell::FocusSelection()
{
    if (ui.selectedActors.empty()) link.Send("focus");
    else if (const auto pivot = SelectionPivot())
    {
        const auto pose = freeCamera.Pose(*g_pLTClient, camera);
        const auto direction = LTRotation(pose.pitch, pose.yaw, 0).Forward();
        const float distance = 32 / std::sin(std::min(fovX, fovY) / 2) + 16;
        freeCamera.SetPose(*g_pLTClient, camera, *pivot - direction * distance, pose.yaw, pose.pitch);
    }
}

const EditorUi::PlacementRow* EditorUi::ContextPlacement() const
{
    for (const auto& row : placementRows)
        if (row.id == placementSelection) return &row;
    return nullptr;
}

std::string EditorUi::SelectionClassTarget() const
{
    if (selectedActors.size() == 1 && !HasBrushSelection())
        return "object " + std::to_string(*selectedActors.begin());
    if (selectedActors.empty() && HasBrushSelection() && selectedGroup.empty())
        return "brush " + selectedBrush;
    return {};
}

void LitheditClientShell::DrawViewportContext()
{
    constexpr const char* popup = "Viewport context";
    if (contextReady)
    {
        contextReady = false;
        ImGui::OpenPopup(popup);
        ImGui::SetNextWindowPos(contextMouse, ImGuiCond_Appearing);
    }
    if (!ImGui::BeginPopup(popup)) return;
    const bool idle = !Dragging() && !movePending &&
        ui.buildingSince == std::chrono::steady_clock::time_point{};
    const bool selected = ui.HasBrushSelection() || !ui.selectedActors.empty();
    if (ImGui::MenuItem("Focus", "F", false, idle && SelectionPivot().has_value()))
        FocusSelection();
    for (const auto& item : {editor_controls::Duplicate, editor_controls::Delete, editor_controls::Floor})
    {
        const char* command = item.key == editor_controls::Duplicate.key ? "duplicate"
            : item.key == editor_controls::Delete.key ? "delete" : "snap-floor";
        if (ImGui::MenuItem(item.action, item.shortcut, false, idle && selected))
            ui.SendSelectionEdit(link, command);
    }
    const auto target = contextTarget.empty() ? ui.SelectionClassTarget() : contextTarget;
    if (ImGui::MenuItem("Select All of Same Class", nullptr, false, idle && !target.empty()))
        link.Send("select-same-class " + target);
    ImGui::Separator();
    if (ImGui::MenuItem("Hide Selected", "H", false, idle && (ui.HasBrushSelection() || !ui.selectedActors.empty())))
        ui.SetSelectionVisibility(link, "hide");
    if (ImGui::MenuItem("Show All", "Alt+H", false, idle && !ui.hiddenActors.empty()))
        link.Send("set-hidden clear");
    if (const auto* entry = ui.ContextPlacement())
    {
        ImGui::Separator();
        const auto label = "Place " + (entry->model.empty() ? entry->type : entry->model.substr(entry->model.find_last_of("/\\") + 1)) + " Here";
        if (ImGui::MenuItem(label.c_str(), nullptr, false, idle))
            link.Send("object-place " + std::to_string(entry->id) + " " + contextRay);
    }
    ImGui::EndPopup();
}

bool LitheditClientShell::ReceiveContextReply(const std::string& command, std::istringstream& line)
{
    if (command == "context-clear-actors")
        ui.selectedActors.clear();
    else if (command == "context-ready")
    {
        if (!contextPending) return true;
        uint32 id;
        if (line >> id) contextTarget = "brush " + std::to_string(id);
        contextPending = false;
        contextReady = true;
    }
    else if (command == "selection-objects")
    {
        ui.selectedActors.clear();
        for (uint32 id; line >> id;)
            if (!ui.lockedActors.count(id)) ui.selectedActors.insert(id);
    }
    else if (command == "editor-notice")
    {
        std::string notice;
        std::getline(line >> std::ws, notice);
        ObjectStatus(notice);
    }
    else if (command == "bookmark-pose")
    {
        FreeCamera::CameraPose pose{};
        if (line >> pose.position.x >> pose.position.y >> pose.position.z >> pose.yaw >> pose.pitch)
            freeCamera.SetPose(*g_pLTClient, camera, pose.position, pose.yaw, pose.pitch);
    }
    else return false;
    return true;
}
