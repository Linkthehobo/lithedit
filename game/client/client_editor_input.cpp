#include "client_shell.h"

void LitheditClientShell::UpdateEditor(bool drawUi)
{
    HWND window = ui.window ? ui.window : GetForegroundWindow();
    DWORD process = 0;
    GetWindowThreadProcessId(GetForegroundWindow(), &process);
    const auto& keys = EditorKeys;
    if (process != GetCurrentProcessId())
    {
        CancelDrag();
        editorHadFocus = false;
        flying = rightHeld = false;
        ui.TakeContextClick(true);
        contextReady = contextPending = false;
        UpdateBookmarkKeys(false, false);
        return;
    }
    const bool overViewport = !drawUi || (ui.OverViewport() &&
        !ImGui::IsPopupOpen(nullptr, ImGuiPopupFlags_AnyPopup));
    const bool typing = drawUi && ui.Typing();
    const bool control = (GetAsyncKeyState(VK_CONTROL) & 0x8000) != 0;
    const bool right = (GetAsyncKeyState(VK_RBUTTON) & 0x8000) != 0;
    const bool wasDragging = Dragging();
    const bool escape = (GetAsyncKeyState(VK_ESCAPE) & 0x8000) != 0;
    flying = !wasDragging && right && (rightHeld ? flying : overViewport);
    rightHeld = right;

    const auto now = std::chrono::steady_clock::now();
    const bool busy = ui.buildingSince != std::chrono::steady_clock::time_point{};
    const auto view = PointerView(window);
    POINT pointer{};
    const bool hasPointer = GetCursorPos(&pointer) && ScreenToClient(window, &pointer);
    const ImVec2 mouse(float(pointer.x), float(pointer.y));
    const auto ray = view && hasPointer
        ? std::optional(view->PointerRay(mouse)) : std::nullopt;
    if (drawUi && overViewport && ray && !right)
    {
        auto command = ProtocolLine();
        command << ray->origin.x << ' ' << ray->origin.y << ' ' << ray->origin.z << ' '
                << ray->direction.x << ' ' << ray->direction.y << ' ' << ray->direction.z;
        ui.pasteRay = command.str();
    }
    const auto contextClick = ui.TakeContextClick(!drawUi || ui.gameView || !overViewport ||
        wasDragging || movePending || busy);
    if (contextClick && view && !right && !contextPending)
    {
        contextMouse = ImVec2(float(contextClick->x), float(contextClick->y));
        if (contextMouse.x >= 0 && contextMouse.y >= 0 &&
            contextMouse.x < view->width && contextMouse.y < view->height)
            Pick(view->PointerRay(contextMouse), *view, contextMouse, true);
    }
    UpdateBookmarkKeys(drawUi && editorHadFocus && !typing && !right &&
        !wasDragging && !movePending && !busy, control);
    int hit = -1;
    transform_gizmo::Handle handle;
    const auto pivot = SelectionPivot();
    if (drawUi && !ui.gameView && view && ray && pivot && ui.tool != Tool::Select
        && (ui.tool != Tool::Scale || HasScalableSelection()) && !busy && !movePending
        && !right && overViewport && !typing)
    {
        if (ui.tool == Tool::Move)
            hit = move_gizmo::Layout(*view, *pivot).Hit(mouse);
        else
        {
            handle = transform_gizmo::Layout(*view, *pivot, ui.tool == Tool::Rotate).Hit(mouse);
            hit = handle.part;
        }
    }

    if (wasDragging)
    {
        if (right || escape || busy || !drawUi || ui.gameView || !pivot)
            CancelDrag();
        else
        {
            if (dragTool != Tool::Move && hasPointer)
                UpdateTransform(mouse);
            else if (ray && dragTool == Tool::Move)
            {
                const auto point = move_gizmo::ProjectDrag(*ray, *pivot, dragPart);
                if (point)
                {
                    const auto delta = *point - dragStart;
                    const LTVector snapped(move_gizmo::Snap(delta.x, step),
                        move_gizmo::Snap(delta.y, step), move_gizmo::Snap(delta.z, step));
                    if (std::isfinite(snapped.MagSqr()) && snapped.MagSqr() <= 1e18f)
                        moveDelta = snapped;
                }
            }
            if (!(GetAsyncKeyState(VK_LBUTTON) & 0x8000))
                FinishDrag();
        }
    }
    hoverPart = hit;
    for (size_t index = 0; index < std::size(keys); ++index)
    {
        const bool down = (GetAsyncKeyState(keys[index]) & 0x8000) != 0;
        const bool pressed = down && !keyHeld[index] && editorHadFocus;
        keyHeld[index] = down;
        if (!pressed || wasDragging || Dragging() || movePending || contextPending)
            continue;
        if (keys[index] == editor_controls::Focus.key && control && !right && drawUi)
        {
            ui.FindBrush();
            continue;
        }
        if (typing && keys[index] != editor_controls::Pick.key) continue;
        switch (keys[index])
        {
        case editor_controls::Pick.key:
            if (!busy && !right && overViewport && ray && view
                && mouse.x >= 0 && mouse.x < view->width && mouse.y >= 0 && mouse.y < view->height)
            {
                if (hit < 0)
                    Pick(*ray, *view, mouse);
                else if (ui.tool != Tool::Move)
                {
                    dragTool = ui.tool;
                    dragHandle = handle;
                    dragMouse = mouse;
                    dragPart = hit;
                    if (dragTool == Tool::Scale)
                    {
                        const auto& size = ui.BrushSize();
                        scaleStart = brushCentre ? float(hit == 3 ? *std::max_element(size.begin(), size.end()) : size[hit]) : 1;
                        const auto smallest = brushCentre ? (hit == 3 ? *std::min_element(size.begin(), size.end()) : size[hit]) : 1;
                        if (scaleStart <= 0 || smallest <= 0)
                            CancelDrag();
                        else
                        {
                            scaleMinimum = brushCentre ? float(step * scaleStart / smallest) : 0.25f;
                            scaleSize = scaleStart;
                        }
                    }
                }
                else if (const auto point = move_gizmo::ProjectDrag(*ray, *pivot, hit))
                {
                    dragTool = Tool::Move;
                    duplicateDrag = (GetAsyncKeyState(VK_MENU) & 0x8000) != 0;
                    dragStart = *point;
                    dragPart = hit;
                }
            }
            break;
        case 'C': if (drawUi && !busy && !right && control) ui.CopySelection(link); break;
        case 'V':
            if (drawUi && !busy && !right && control && overViewport && !ui.pasteRay.empty())
                link.Send("paste-ray " + ui.pasteRay);
            break;
        case 'H':
            if (drawUi && !busy && !right && !control)
            {
                if (GetAsyncKeyState(VK_MENU) & 0x8000) link.Send("set-hidden clear");
                else ui.SetSelectionVisibility(link, GetAsyncKeyState(VK_SHIFT) & 0x8000 ? "isolate" : "hide");
            }
            break;
        case editor_controls::Delete.key: if (!busy && !right) ui.SendSelectionEdit(link, "delete"); break;
        case editor_controls::Floor.key: if (!busy && !right) ui.SendSelectionEdit(link, "snap-floor"); break;
        case editor_controls::Raise.key: if (!busy) link.Send("move +1"); break;
        case editor_controls::Lower.key: if (!busy) link.Send("move -1"); break;
        case editor_controls::Undo.key: if (!busy && control) link.Send("undo"); break;
        case editor_controls::Redo.key: if (!busy && control) link.Send("redo"); break;
        case editor_controls::Save.key:
            if (!busy && control)
            {
                ui.buildingSince = now;
                link.Send("save");
            }
            break;
        case editor_controls::Clear.key:
            if (!busy) { ui.selectedActors.clear(); link.Send("select-clear"); }
            break;
        case editor_controls::Focus.key: if (!control && !busy && !right) FocusSelection(); break;
        case editor_controls::Smaller.key: link.Send("step -"); break;
        case editor_controls::Larger.key: link.Send("step +"); break;
        case editor_controls::Screenshot.key: takeScreenshot = true; break;
        case editor_controls::Help.key: ui.help = !ui.help; break;
        case editor_controls::Move.key:
            if (!right && control && !busy) ui.SendSelectionEdit(link, "duplicate");
            if (!right && !control) ui.tool = Tool::Move;
            break;
        case editor_controls::Select.key: if (!right && !control) ui.tool = Tool::Select; break;
        case editor_controls::Rotate.key: if (!right && !control) ui.tool = Tool::Rotate; break;
        case editor_controls::Scale.key: if (!right && !control) ui.tool = Tool::Scale; break;
        case editor_controls::Game.key: if (!right && overViewport) ui.gameView = !ui.gameView; break;
        }
    }
    editorHadFocus = true;
    auto title = "LithEdit | " + (now < statusUntil ? status : selection)
        + (ui.dirty ? " *" : "") + " | step " + std::to_string(step) + " | PgUp/PgDn move  Ctrl+Z undo  Ctrl+S save  F1 help";
    if (ui.buildingSince != std::chrono::steady_clock::time_point{})
        title += " | Building... " + std::to_string(std::chrono::duration_cast<std::chrono::seconds>(
            now - ui.buildingSince).count()) + " s";
    if (title != lastTitle)
    {
        SetWindowTextA(window, title.c_str());
        lastTitle = title;
    }
}

std::optional<move_gizmo::View> LitheditClientShell::PointerView(HWND window) const
{
    RECT area{};
    if (!GetClientRect(window, &area) || area.right <= 0 || area.bottom <= 0)
        return {};
    const auto current = freeCamera.Pose(*g_pLTClient, camera);
    return move_gizmo::View{current.position, LTRotation(current.pitch, current.yaw, 0),
        float(area.right), float(area.bottom), std::tan(fovX / 2), std::tan(fovY / 2)};
}

void LitheditClientShell::Pick(const move_gizmo::Ray& pointer, const move_gizmo::View& view, ImVec2 mouse, bool contextClick)
{
    auto ray = ProtocolLine();
    const bool toggle = (GetAsyncKeyState(VK_CONTROL) & 0x8000) != 0;
    const EditorActor* picked = nullptr;
    float closest = 64;
    float closestModel = std::numeric_limits<float>::infinity();
    if (!ui.gameView && ui.markers && !ui.faceMode)
    {
        for (const auto& actor : editorActors)
        {
            ImVec2 point;
            if (!actor.position || ui.hiddenActors.count(actor.id) || ui.lockedActors.count(actor.id)) continue;
            if (actor.model)
            {
                const auto angles = actor.rotation.value_or(LTVector(0, 0, 0));
                LTRotation rotation;
                g_pLTClient->Common()->SetupEuler(rotation, angles.x, angles.y, angles.z);
                const LTVector axes[] = {rotation.Right(), rotation.Up(), rotation.Forward()};
                const auto origin = pointer.origin - *actor.position;
                float enter = 0, exit = closestModel;
                for (int axis = 0; axis < 3 && enter <= exit; ++axis)
                {
                    const float extent = std::abs(actor.bounds[axis] * actor.scale[axis]);
                    const float start = origin.Dot(axes[axis]);
                    const float direction = pointer.direction.Dot(axes[axis]);
                    if (std::abs(direction) < 1e-6f)
                    {
                        if (std::abs(start) > extent) exit = -1;
                        continue;
                    }
                    const float a = (-extent - start) / direction;
                    const float b = (extent - start) / direction;
                    enter = std::max(enter, std::min(a, b));
                    exit = std::min(exit, std::max(a, b));
                }
                if (enter <= exit && enter < closestModel)
                {
                    closestModel = enter;
                    picked = &actor;
                }
                continue;
            }
            if (std::isfinite(closestModel) || !view.Project(*actor.position, point)) continue;
            const float dx = point.x - mouse.x, dy = point.y - mouse.y;
            const float distance = dx * dx + dy * dy;
            if (distance > closest || (distance == closest &&
                (!picked || ui.selectedActors.count(picked->id) || !ui.selectedActors.count(actor.id))))
                continue;
            closest = distance;
            picked = &actor;
        }
    }
    if (picked)
    {
        const auto point = std::isfinite(closestModel)
            ? pointer.origin + pointer.direction * closestModel : *picked->position;
        auto hit = ProtocolLine();
        hit << "object-pick " << picked->id << ' ' << point.x << ' ' << point.y << ' ' << point.z;
        link.Send(hit.str());
    }
    if (contextClick)
    {
        ray << pointer.origin.x << ' ' << pointer.origin.y << ' ' << pointer.origin.z
            << ' ' << pointer.direction.x << ' ' << pointer.direction.y << ' ' << pointer.direction.z;
        contextRay = ray.str();
        contextTarget.clear();
        if (picked)
        {
            if (!ui.selectedActors.count(picked->id))
            {
                ui.selectedActors = {picked->id};
                link.Send("select-clear");
                contextPending = true;
            }
            contextTarget = "object " + std::to_string(picked->id);
            contextReady = !contextPending;
        }
        else
        {
            link.Send("context-ray " + contextRay);
            contextPending = true;
        }
        return;
    }
    if (!toggle) ui.selectedActors.clear();
    if (picked)
    {
        if (!toggle) link.Send("select-clear");
        if (!ui.selectedActors.erase(picked->id)) ui.selectedActors.insert(picked->id);
        return;
    }
    if (toggle) ui.faceMode = false;
    ray << (ui.faceMode ? (toggle ? "toggle-face-ray " : "face-ray ") : (toggle ? "toggle-ray " : "ray ")) << pointer.origin.x << ' ' << pointer.origin.y << ' ' << pointer.origin.z
        << ' ' << pointer.direction.x << ' ' << pointer.direction.y << ' ' << pointer.direction.z;
    link.Send(ray.str());
}

std::optional<LTVector> LitheditClientShell::SelectionPivot() const
{
    if (ui.selectedActors.empty()) return brushCentre;
    auto total = brushCentre.value_or(LTVector(0, 0, 0));
    int count = brushCentre ? 1 : 0;
    for (const auto& actor : editorActors)
        if (actor.position && ui.selectedActors.count(actor.id))
        {
            total += *actor.position;
            ++count;
        }
    if (!count) return std::nullopt;
    return total / float(count);
}

bool LitheditClientShell::HasScalableSelection() const
{
    return brushCentre || std::any_of(editorActors.begin(), editorActors.end(), [&](const auto& actor) {
        return actor.scalable && ui.selectedActors.count(actor.id);
    });
}

void LitheditClientShell::UpdateTransform(ImVec2 mouse)
{
    const float projected = ((mouse.x - dragMouse.x) * dragHandle.direction.x
        + (mouse.y - dragMouse.y) * dragHandle.direction.y) / dragHandle.pixelsPerUnit;
    if (!std::isfinite(projected) || std::abs(projected) > 1e8f) return;
    if (dragTool == Tool::Rotate)
        rotateDegrees = std::fmod(move_gizmo::Snap(projected, float(ui.rotationSnap)), 360.f);
    else
    {
        const float increment = ui.scaleSnap > 0 ? scaleStart * ui.scaleSnap / 100
            : brushCentre ? float(step) : 0.25f;
        const float change = move_gizmo::Snap(projected * (brushCentre ? 1.f : 0.01f), increment);
        const float minimum = std::ceil((scaleMinimum - scaleStart) / increment) * increment;
        scaleSize = change == 0 ? scaleStart : scaleStart + std::max(change, minimum);
    }
}

bool LitheditClientShell::TransformChanged() const
{
    return rotateDegrees != 0 || (dragTool == Tool::Scale && scaleSize != scaleStart);
}

void LitheditClientShell::ResetDragPreview()
{
    ClearActorCopies();
    suppressActorCopies = false;
    moveDelta.Init();
    rotateDegrees = 0;
    scaleSize = scaleStart;
}

void LitheditClientShell::CancelDrag()
{
    dragPart = hoverPart = -1;
    duplicateDrag = false;
    if (!movePending) ResetDragPreview();
}

void LitheditClientShell::FinishDrag()
{
    if (moveDelta.MagSqr() > 0 || TransformChanged())
    {
        auto command = ProtocolLine();
        if (dragTool == Tool::Rotate)
            command << "rotate " << move_gizmo::Names[dragPart] << ' ' << rotateDegrees;
        else if (dragTool == Tool::Scale)
        {
            command << "scale " << (dragPart == 3 ? "uniform" : move_gizmo::Names[dragPart])
                << ' ' << std::setprecision(12) << scaleSize;
            if (!ui.selectedActors.empty()) command << ' ' << scaleSize / scaleStart;
        }
        else
        {
            // Alt pressed mid-drag also copies, so the key order doesn't matter.
            duplicateDrag = duplicateDrag || (GetAsyncKeyState(VK_MENU) & 0x8000) != 0;
            command << (duplicateDrag ? "duplicate " : "translate ") << moveDelta.x << ' ' << moveDelta.y << ' ' << moveDelta.z;
            if (ui.surfaceSnapping && !ui.selectedActors.empty()) command << " surface-snap";
        }
        pendingPart = dragPart;
        ui.SendSelectionEdit(link, command.str());
        movePending = true;
        actorDragPending = !ui.selectedActors.empty();
        pendingDuplicate = duplicateDrag;
    }
    CancelDrag();
}

std::string LitheditClientShell::MoveStatus() const
{
    if (!Dragging())
    {
        if (ui.gameView || movePending || ui.statusError || std::chrono::steady_clock::now() < statusUntil)
            return status;
        if (!brushCentre && ui.selectedActors.empty())
            return "Click a brush or object to select it. Ctrl+click adds.";
        if (ui.tool == Tool::Move)
            return "Drag an arrow or square to move";
        if (ui.tool == Tool::Rotate)
            return "Drag a ring to rotate (" + std::to_string(ui.rotationSnap) + "\xC2\xB0 snap)";
        if (ui.tool == Tool::Scale && HasScalableSelection())
            return "Drag a box to scale. Centre box = uniform.";
        return {};
    }
    auto line = ProtocolLine();
    if (dragTool == Tool::Rotate)
    {
        line << "Rotate " << move_gizmo::Names[dragPart] << ' ' << std::showpos
            << rotateDegrees + 0.f << "\xC2\xB0";
        return line.str();
    }
    if (dragTool == Tool::Scale)
    {
        line << "Scale " << (dragPart == 3 ? "Uniform" : move_gizmo::Names[dragPart])
            << ' ' << scaleStart << " -> " << scaleSize;
        return line.str();
    }
    line << "Move " << move_gizmo::Names[dragPart] << ' ' << std::showpos;
    const float values[] = {moveDelta.x, moveDelta.y, moveDelta.z};
    if (dragPart < 3)
        line << values[dragPart] + 0.f;
    else
    {
        const auto& plane = move_gizmo::Planes[dragPart - 3];
        line << values[plane[0]] + 0.f << " / " << values[plane[1]] + 0.f;
    }
    return line.str();
}

void LitheditClientShell::DrawGizmo()
{
    const auto pivot = SelectionPivot();
    if (!pivot || ui.tool == Tool::Select || flying || (ui.tool == Tool::Scale && !HasScalableSelection())) return;
    if (const auto view = PointerView(ui.window))
    {
        auto& draw = *ImGui::GetBackgroundDrawList();
        const int highlighted = Dragging() ? dragPart : hoverPart;
        if (ui.tool == Tool::Move)
            move_gizmo::Layout(*view, *pivot + moveDelta).Draw(draw, highlighted);
        else
            transform_gizmo::Layout(*view, *pivot, ui.tool == Tool::Rotate).Draw(draw, highlighted);
    }
}
