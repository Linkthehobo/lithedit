#include "client_shell.h"

void LitheditClientShell::OnEnterWorld()
{
    if (loaded)
        return;
    loaded = true;
    g_pLTClient->CPrint("lithedit: world loaded %s", request.m_WorldName);
    fprintf(stderr, "lithedit: world loaded %s\n", request.m_WorldName);
    quitAt = std::chrono::steady_clock::now() + std::chrono::seconds(1);
}

void LitheditClientShell::StartWorld()
{
    started = true;
    HCONSOLEVAR runWorld = g_pLTClient->GetConsoleVar("runworld");
    const char* name = runWorld ? g_pLTClient->GetVarValueString(runWorld) : nullptr;
    if (!name || !*name || strlen(name) >= sizeof(request.m_WorldName))
        throw std::runtime_error("expected +runworld worlds\\<name>");

    strcpy_s(request.m_WorldName, name);
    HCONSOLEVAR quit = g_pLTClient->GetConsoleVar("lithedit_quit_after_load");
    quitAfterLoad = quit && g_pLTClient->GetVarValueFloat(quit) == 1.0f;
    request.m_Type = STARTGAME_NORMAL;
    LTRESULT result = g_pLTClient->StartGame(&request);
    if (result != LT_OK)
        throw std::runtime_error("StartGame failed for " + std::string(name)
            + " (LTRESULT " + std::to_string(result) + ")");
}

[[noreturn]] void LitheditClientShell::Relaunch(const FreeCamera::CameraPose& current)
{
    auto reply = ProtocolLine();
    reply << "camera " << current.position.x << ' ' << current.position.y << ' '
        << current.position.z << ' ' << current.yaw << ' ' << current.pitch;
    link.Send(reply.str());
    ui.Shutdown();
    ExitProcess(3);
}

[[noreturn]] void LitheditClientShell::FailReload(const std::string& reason)
{
    link.Send("reload-failed " + reason);
    Relaunch(reloadPose);
}

void LitheditClientShell::ReloadWorld(const std::string& world)
{
    ClearActorModels();
    ClearPlacementGhost();
    if (thumbCamera) g_pLTClient->RemoveObject(thumbCamera);
    thumbCamera = nullptr;
    reloadPose = freeCamera.Pose(*g_pLTClient, camera);
    const std::string prefix = "worlds\\";
    if (world.compare(0, prefix.size(), prefix) != 0
        || world.size() >= sizeof(request.m_WorldName) || world.size() < prefix.size() + 5
        || world.compare(world.size() - 4, 4, ".dat") != 0
        || world.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-",
            prefix.size()) != world.size() - 4)
        FailReload("invalid DAT name");
    ClearPreview();
    g_pLTClient->RemoveObject(camera);
    camera = nullptr;
    markerLines.clear();
    loaded = false;
    reloading = true;
    reloadDeadline = std::chrono::steady_clock::now() + std::chrono::seconds(15);
    strcpy_s(request.m_WorldName, world.c_str());
    // StartGame must run between engine updates so the old shell tears down first.
    reloadOwner = this;
    reloadTimer = SetTimer(nullptr, 0, USER_TIMER_MINIMUM, StartReload);
    if (!reloadTimer)
        FailReload("could not schedule world load");
}

void CALLBACK LitheditClientShell::StartReload(HWND, UINT, UINT_PTR timer, DWORD)
{
    KillTimer(nullptr, timer);
    auto* editor = reloadOwner;
    if (!editor || editor->reloadTimer != timer) return;
    editor->reloadTimer = 0;
    const LTRESULT result = g_pLTClient->StartGame(&editor->request);
    if (result != LT_OK)
        editor->FailReload("StartGame failed for " + std::string(editor->request.m_WorldName)
            + " (LTRESULT " + std::to_string(result) + ")");
}
