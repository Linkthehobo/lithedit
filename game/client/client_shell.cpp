#include "client_shell.h"

SETUP_CLIENTSHELL();

namespace {
using SetFailure = void (__cdecl*)();

template<typename T>
T EngineExport(const char* name)
{
    return reinterpret_cast<T>(GetProcAddress(GetModuleHandleW(nullptr), name));
}

void MarkFailure(const char* message)
{
    fprintf(stderr, "lithedit: %s\n", message);
    EngineExport<SetFailure>("LitheditSetFailure")();
}

LTRotation CameraRotation(LTVector forward, const LTVector& up)
{
    // LithTech's Cross returns the argument crossed with the receiver.
    LTVector right = forward.Cross(up);
    if (!(forward.MagSqr() > 0) || !(right.MagSqr() > 0)
        || !std::isfinite(forward.MagSqr()) || !std::isfinite(right.MagSqr()))
        throw std::runtime_error("invalid camera basis");
    forward.Normalize();
    right.Normalize();
    LTVector alignedUp = right.Cross(forward);
    LTMatrix matrix;
    matrix.Identity();
    matrix.SetBasisVectors(&right, &alignedUp, &forward);
    LTRotation rotation;
    quat_ConvertFromMatrix(rotation.m_Quat, matrix.m);
    return rotation;
}
}

LTRESULT LitheditClientShell::OnEngineInitialized(RMode* mode, LTGUID*)
{
    HCONSOLEVAR nullRender = g_pLTClient->GetConsoleVar("NullRender");
    headless = nullRender && g_pLTClient->GetVarValueFloat(nullRender) != 0.0f;
    const auto editorVar = g_pLTClient->GetConsoleVar("lithedit_editor");
    editor = editorVar && g_pLTClient->GetVarValueFloat(editorVar) == 1.0f;
    if (editor) InstallViewerCrashFilter();
    if (headless && !editor)
        return LT_OK;

    try
    {
        std::filesystem::path cameraPath, startPath;
        int argc = 0;
        std::unique_ptr<wchar_t*, decltype(&LocalFree)> argv(
            CommandLineToArgvW(GetCommandLineW(), &argc), LocalFree);
        if (!argv)
            throw std::runtime_error("could not read command line");
        for (int i = 1; i < argc; ++i)
        {
            const std::wstring_view arg = argv.get()[i];
            if (arg == L"-camfile" || arg == L"-shot" || arg == L"-startcam")
            {
                if (++i == argc || !*argv.get()[i] || argv.get()[i][0] == L'-')
                    throw std::runtime_error("expected path after -camfile, -shot or -startcam");
                (arg == L"-camfile" ? cameraPath : arg == L"-startcam" ? startPath : shotPath) = argv.get()[i];
            }
        }
        if (editor)
        {
            g_pLTClient->RunConsoleString("CursorCenter 0");
            link.Start();
        }
        if (!startPath.empty())
        {
            if (!shotPath.empty())
                throw std::runtime_error("-startcam is for free camera mode");
            freeStart = true;
            pose = ParseCameraFile(startPath, true);
            const auto forward = CameraRotation(pose.forward, pose.up).Forward();
            startYaw = std::atan2(forward.x, forward.z);
            startPitch = std::atan2(-forward.y, std::hypot(forward.x, forward.z));
        }
        if (cameraPath.empty() != shotPath.empty())
            throw std::runtime_error("-camfile and -shot must be used together");
        if (!shotPath.empty())
        {
            pose = ParseCameraFile(cameraPath);
            shotRotation = CameraRotation(pose.forward, pose.up);
            fovX = 2.0f * std::atan(pose.halfWidth);
            fovY = 2.0f * std::atan(pose.halfHeight);
            mode->m_Width = pose.width;
            mode->m_Height = pose.height;
            g_pLTClient->RunConsoleString("Windowed 1");
        }
        editorPipe = editor && GetFileType(GetStdHandle(STD_INPUT_HANDLE)) == FILE_TYPE_PIPE;
        if (editorPipe) RequestEditorCatalogs();
        if (headless)
            return LT_OK;
        if (g_pLTClient->SetRenderMode(mode) != LT_OK)
            throw std::runtime_error("could not set render mode");
        RMode actual = {};
        if (g_pLTClient->GetRenderMode(&actual) != LT_OK)
            throw std::runtime_error("could not query render mode");
        if (!shotPath.empty() && (actual.m_Width != mode->m_Width || actual.m_Height != mode->m_Height))
            throw std::runtime_error("renderer did not accept requested screen resolution");
        if (shotPath.empty())
        {
            fovY = 2.0f * std::atan(std::tan(fovX / 2) * actual.m_Height / actual.m_Width);
            freeCamera.Initialize(*g_pLTClient);
            if (editor)
            {
                ui.Initialize(*g_pLTClient);
                link.Send("ui-state");
            }
        }
        return LT_OK;
    }
    catch (const std::exception& error)
    {
        // Defer shutdown until Update so initialization errors do not open a modal dialog.
        MarkFailure(error.what());
        initFailed = true;
        return LT_OK;
    }
}

void LitheditClientShell::Update()
{
    try
    {
        if (initFailed)
        {
            g_pLTClient->Shutdown();
            return;
        }
        if (!started)
            StartWorld();
        if (reloading && std::chrono::steady_clock::now() >= reloadDeadline)
            FailReload("timed out waiting for world and player");
        if (!loaded)
            return;
        if ((headless && !editor) || (quitAfterLoad && shotPath.empty()))
        {
            if (std::chrono::steady_clock::now() >= quitAt)
                g_pLTClient->Shutdown();
            return;
        }
        if (!camera)
        {
            if (shotPath.empty() && !g_pLTClient->GetClientObject()
                && (reloading || std::chrono::steady_clock::now() < quitAt))
                return;
            if (reloading)
            {
                try
                {
                    CreateCamera();
                    freeCamera.SetPose(*g_pLTClient, camera, reloadPose.position,
                        reloadPose.yaw, reloadPose.pitch);
                }
                catch (const std::exception& error)
                {
                    FailReload(error.what());
                }
                reloading = false;
                link.Send("reload-ready");
                if (editorPipe) RequestEditorCatalogs();
            }
            else
                CreateCamera();
        }
        if (editor)
            for (const auto& message : link.Drain())
            {
                ReceiveEditor(message);
                if (reloading) return;
            }
        const bool drawUi = editor && !headless && !lostFocus && ui.BeginFrame(*g_pLTClient);
        if (editor && !headless)
            UpdateEditor(drawUi);
        if (!headless && shotPath.empty())
            freeCamera.Update(*g_pLTClient, camera, editor, flying);
        if (drawUi)
        {
            auto centreRay = ProtocolLine();
            if (const auto view = PointerView(ui.window))
            {
                const ImVec2 centre = ImGui::GetIO().DisplaySize;
                const auto ray = view->PointerRay(ImVec2(centre.x / 2, centre.y / 2));
                centreRay << ray.origin.x << ' ' << ray.origin.y << ' ' << ray.origin.z
                    << ' ' << ray.direction.x << ' ' << ray.direction.y << ' ' << ray.direction.z;
            }
            const auto id = !brushCentre && ui.selectedActors.size() == 1 ? *ui.selectedActors.begin() : 0;
            if (id != requestedDetails)
            {
                requestedDetails = id;
                ui.detailsId = 0;
                ui.pendingField.clear();
                ui.fieldError.clear();
                if (id) link.Send("object-details " + std::to_string(id));
            }
            std::optional<std::array<float, 3>> mixed;
            if (ui.selectedActors.size() > 1 || (brushCentre && !ui.selectedActors.empty()))
                if (const auto pivot = SelectionPivot()) mixed = {pivot->x, pivot->y, pivot->z};
            ui.SetActorSelection(id ? std::optional(id) : std::nullopt, mixed);
            ui.Draw(link, step, selection, MoveStatus(), Dragging() || movePending, centreRay.str(), request.m_WorldName);
            if (!ui.gameView) { DrawGizmo(); DrawViewportContext(); }
            // While a Content Browser tile is dragged, the ghost and the drop follow the mouse.
            auto mouseRay = ProtocolLine();
            POINT pointer{};
            if (const auto view = PointerView(ui.window);
                view && (ui.dragSlot || ui.droppedSlot) && GetCursorPos(&pointer) && ScreenToClient(ui.window, &pointer))
            {
                const auto ray = view->PointerRay(ImVec2(float(pointer.x), float(pointer.y)));
                mouseRay << ray.origin.x << ' ' << ray.origin.y << ' ' << ray.origin.z
                    << ' ' << ray.direction.x << ' ' << ray.direction.y << ' ' << ray.direction.z;
            }
            if (ui.droppedSlot && !mouseRay.str().empty())
                link.Send("object-place " + std::to_string(ui.droppedSlot) + " " + mouseRay.str());
            ui.droppedSlot = 0;
            if (!headless) UpdatePlacementPreview(ui.dragSlot && !mouseRay.str().empty() ? mouseRay.str() : centreRay.str());
            if (!headless) RequestThumbnails();
            ui.EndFrame();
        }
        if (ui.exit)
        {
            g_pLTClient->Shutdown();
            return;
        }
        if (editor && !headless) UpdateActorModels();
        if (!headless) RenderFrame();
    }
    catch (const std::exception& error)
    {
        MarkFailure(error.what());
        g_pLTClient->Shutdown();
    }
}

void LitheditClientShell::CaptureView(std::istringstream& line)
{
    std::string relative;
    try
    {
        constexpr std::string_view prefix = "build/agent-views/";
        if (!(line >> relative) || relative.compare(0, prefix.size(), prefix) != 0 ||
            relative.size() <= prefix.size() + 4 || relative.size() > prefix.size() + 124 ||
            relative.compare(relative.size() - 4, 4, ".bmp") != 0)
            throw std::runtime_error("invalid capture path");
        const auto name = relative.substr(prefix.size(), relative.size() - prefix.size() - 4);
        if (name.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")
            != std::string::npos)
            throw std::runtime_error("invalid capture filename");
        const auto equals = [&](const char* value) { return _stricmp(name.c_str(), value) == 0; };
        if (equals("CON") || equals("PRN") || equals("AUX") || equals("NUL") ||
            (name.size() == 4 && name[3] >= '0' && name[3] <= '9' &&
             (_strnicmp(name.c_str(), "COM", 3) == 0 || _strnicmp(name.c_str(), "LPT", 3) == 0)))
            throw std::runtime_error("reserved capture filename");
        const DWORD length = GetEnvironmentVariableW(L"LITHEDIT_CAPTURE_ROOT", nullptr, 0);
        if (!length)
            throw std::runtime_error("missing capture root");
        std::wstring root(length, L'\0');
        if (GetEnvironmentVariableW(L"LITHEDIT_CAPTURE_ROOT", root.data(), length) != length - 1)
            throw std::runtime_error("could not read capture root");
        root.resize(length - 1);
        const auto base = std::filesystem::path(root);
        const auto path = base / relative;
        if (!base.is_absolute() || !camera || headless || !ui.Device())
            throw std::runtime_error("viewer capture is unavailable");
        for (const auto& directory : {base, base / L"build", path.parent_path()})
        {
            const auto flags = GetFileAttributesW(directory.c_str());
            if (flags == INVALID_FILE_ATTRIBUTES || !(flags & FILE_ATTRIBUTE_DIRECTORY)
                || (flags & FILE_ATTRIBUTE_REPARSE_POINT))
                throw std::runtime_error("invalid capture directory");
        }
        if (GetFileAttributesW(path.c_str()) != INVALID_FILE_ATTRIBUTES ||
            GetLastError() != ERROR_FILE_NOT_FOUND)
            throw std::runtime_error("capture path already exists or is inaccessible");

        line >> std::ws;
        if (line.eof())
            CaptureFrame(path);
        else
        {
            LTVector eye, target;
            if (!(line >> eye.x >> eye.y >> eye.z >> target.x >> target.y >> target.z))
                throw std::runtime_error("invalid capture camera");
            line >> std::ws;
            if (!line.eof())
                throw std::runtime_error("unexpected capture arguments");
            for (float value : {eye.x, eye.y, eye.z, target.x, target.y, target.z})
                if (!std::isfinite(value) || std::abs(value) > 1e7f)
                    throw std::runtime_error("capture camera is out of bounds");
            const LTVector forward = target - eye;
            const auto rotation = CameraRotation(forward, std::hypot(forward.x, forward.z) > 0
                ? LTVector(0, 1, 0) : LTVector(0, 0, 1));
            LTVector oldPosition;
            LTRotation oldRotation;
            if (g_pLTClient->GetObjectPos(camera, &oldPosition) != LT_OK ||
                g_pLTClient->GetObjectRotation(camera, &oldRotation) != LT_OK)
                throw std::runtime_error("could not read viewer camera");
            g_pLTClient->SetObjectPos(camera, &eye);
            g_pLTClient->SetObjectRotation(camera, &rotation);
            try
            {
                CaptureFrame(path);
            }
            catch (...)
            {
                g_pLTClient->SetObjectPos(camera, &oldPosition);
                g_pLTClient->SetObjectRotation(camera, &oldRotation);
                throw;
            }
            g_pLTClient->SetObjectPos(camera, &oldPosition);
            g_pLTClient->SetObjectRotation(camera, &oldRotation);
        }
        link.Send("capture-done " + relative);
    }
    catch (const std::exception& error)
    {
        link.Send("capture-failed " + relative + " " + error.what());
    }
}

void LitheditClientShell::OnEngineTerm()
{
    if (reloadTimer) KillTimer(nullptr, reloadTimer);
    reloadOwner = nullptr;
    ClearActorCopies();
    ClearPreview();
    ClearVisibleWorld();
    ui.Shutdown();
    if (editor) RemoveViewerCrashFilter();
}

void LitheditClientShell::OnEvent(uint32 event, uint32)
{
    if (event == LTEVENT_LOSTFOCUS)
    {
        lostFocus = true;
        CancelDrag();
        ui.SuspendRenderer();
    }
    else if (event == LTEVENT_GAINEDFOCUS)
        lostFocus = false;
}

void LitheditClientShell::OnMessage(ILTMessage_Read* message)
{
    const uint8 type = message->Readuint8();
    if (type == ObjectPlacementMessage && editor)
    {
        if (message->Readuint8())
        {
            ObjectStatus("GameStartPoint spawned live");
            fprintf(stderr, "lithedit: placement-spawned %u\n", message->Readuint32());
        }
        return;
    }
    if (type == ObjectTransformMessage && editor)
    {
        const auto id = message->Readuint32();
        const bool applied = message->Readuint8() != 0;
        const LTVector position = message->ReadLTVector();
        ObjectStatus(applied ? "Object transform applied live" : "Object transform applies on save");
        if (applied)
            fprintf(stderr, "lithedit: object-live-applied %u %.9g %.9g %.9g\n",
                id, position.x, position.y, position.z);
        return;
    }
    if (headless || !shotPath.empty() || type != MarkerMessage)
        return;
    const uint8 count = message->Readuint8();
    constexpr uint8 corners[][2] = {
        {0,1}, {0,2}, {0,4}, {1,3}, {1,5}, {2,3},
        {2,6}, {3,7}, {4,5}, {4,6}, {5,7}, {6,7}
    };
    constexpr LT_VERTRGBA colors[] = {
        {0,220,255,255}, {255,200,0,255}, {255,64,224,255},
        {32,255,128,255}, {48,80,255,255}, {255,255,255,255}
    };
    for (uint8 index = 0; index < count; ++index)
    {
        const LTVector pos = message->ReadLTVector();
        const uint8 kind = message->Readuint8();
        if (kind >= std::size(MarkerClasses))
            continue;
        const auto color = colors[kind < 5 ? kind : 5];
        for (const auto& edge : corners)
        {
            LT_LINEF line;
            line.rgba = color;
            for (uint8 end = 0; end < 2; ++end)
            {
                const uint8 corner = edge[end];
                line.verts[end].x = pos.x + ((corner & 1) ? 16.0f : -16.0f);
                line.verts[end].y = pos.y + ((corner & 2) ? 40.0f : 8.0f);
                line.verts[end].z = pos.z + ((corner & 4) ? 16.0f : -16.0f);
            }
            markerLines.push_back(line);
        }
    }
    fprintf(stderr, "lithedit: gameplay markers received=%zu\n", markerLines.size() / std::size(corners));
}

void LitheditClientShell::OnKeyUp(int key)
{
    if (!editor && key == VK_F12 && shotPath.empty())
        takeScreenshot = true;
}

void LitheditClientShell::CreateCamera()
{
    ObjectCreateStruct object;
    object.Clear();
    object.m_ObjectType = OT_CAMERA;
    if (!shotPath.empty())
    {
        object.m_Pos = pose.position;
        object.m_Rotation = shotRotation;
    }
    else if (freeStart)
        object.m_Pos = pose.position;
    else if (auto player = g_pLTClient->GetClientObject())
        g_pLTClient->GetObjectPos(player, &object.m_Pos);

    camera = g_pLTClient->CreateObject(&object);
    if (!camera)
        throw std::runtime_error("could not create camera");
    g_pLTClient->SetCameraFOV(camera, fovX, fovY);
    if (freeStart)
        freeCamera.SetPose(*g_pLTClient, camera, pose.position, startYaw, startPitch);
    if (shotPath.empty())
        fprintf(stderr, "lithedit: free camera started at %.9g %.9g %.9g\n",
            object.m_Pos.x, object.m_Pos.y, object.m_Pos.z);
    if (!shotPath.empty())
    {
        auto forward = shotRotation.Forward();
        auto up = shotRotation.Up();
        fprintf(stderr, "lithedit: camera pos=%.9g %.9g %.9g fwd=%.9g %.9g %.9g up=%.9g %.9g %.9g fov=%.9g %.9g\n",
            pose.position.x, pose.position.y, pose.position.z, forward.x, forward.y, forward.z,
            up.x, up.y, up.z, fovX, fovY);
    }
}

define_interface(LitheditClientShell, IClientShell);
