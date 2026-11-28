#include "free_camera.h"
#include "iltclient.h"
#include "iltcursor.h"
#include <windows.h>
#include <algorithm>
#include <cmath>
#include <cstdio>

namespace {
bool Down(int key)
{
    return (GetAsyncKeyState(key) & 0x8000) != 0;
}
}

void FreeCamera::Initialize(ILTClient& client)
{
    fpsSince = std::chrono::steady_clock::now();
    char device[128] = {};
    if (client.GetDeviceName(DEVICETYPE_MOUSE, device, sizeof(device)) != LT_OK
        || client.EnableDevice(device) != LT_OK)
    {
        fprintf(stderr, "lithedit: could not enable mouse input\n");
        return;
    }
    client.RunConsoleString("AddAction LitheditMouseX -1");
    client.RunConsoleString("AddAction LitheditMouseY -2");
    client.RunConsoleString("AddAction LitheditMouseWheel -3");
    const bool x = client.AddBinding(device, "##x-axis", "LitheditMouseX", 0, 0);
    const bool y = client.AddBinding(device, "##y-axis", "LitheditMouseY", 0, 0);
    const bool wheel = client.AddBinding(device, "##z-axis", "LitheditMouseWheel", 0, 0);
    fprintf(stderr, "lithedit: mouse axes bound x=%d y=%d wheel=%d\n", x, y, wheel);
    if (!client.GetConsoleVar("lithedit_mouse_sensitivity"))
        client.RunConsoleString("lithedit_mouse_sensitivity 0.003");
}

void FreeCamera::Update(ILTClient& client, HLOCALOBJ camera, bool editor, bool flying)
{
    HWND window = GetForegroundWindow();
    DWORD foregroundProcess = 0;
    GetWindowThreadProcessId(window, &foregroundProcess);
    if (foregroundProcess != GetCurrentProcessId())
        return;

    float axes[3] = {};
    client.GetAxisOffsets(axes);
    if (editor)
    {
        client.Cursor()->SetCursorMode(flying ? CM_None : CM_Hardware);
        if (!flying)
            return;
    }
    const auto sensitivityVar = client.GetConsoleVar("lithedit_mouse_sensitivity");
    const float sensitivity = sensitivityVar ? client.GetVarValueFloat(sensitivityVar) : 0.003f;
    yaw = std::remainder(yaw + axes[0] * sensitivity, 6.2831853f);
    pitch = std::clamp(pitch + axes[1] * sensitivity, -1.55f, 1.55f);
    speed = std::clamp(speed * std::pow(1.25f, axes[2] / 120.0f), 25.0f, 6400.0f);
    const auto trace = client.GetConsoleVar("lithedit_trace_camera");
    if (trace && client.GetVarValueFloat(trace) != 0 && (axes[0] || axes[1] || axes[2]))
        fprintf(stderr, "lithedit: mouse %.0f %.0f wheel=%.0f yaw=%.4f pitch=%.4f speed=%.0f\n",
            axes[0], axes[1], axes[2], yaw, pitch, speed);

    if (frames++ == 0) fpsSince = std::chrono::steady_clock::now();
    const auto now = std::chrono::steady_clock::now();
    const float elapsed = std::chrono::duration<float>(now - fpsSince).count();
    if (elapsed >= 1.0f)
    {
        char title[96];
        snprintf(title, sizeof(title), "LithEdit | %.1f FPS | Speed %.0f", frames / elapsed, speed);
        if (!editor) SetWindowTextA(window, title);
        fprintf(stderr, "lithedit: %.1f FPS\n", frames / elapsed);
        frames = 0;
        fpsSince = now;
    }

    const LTRotation rotation(pitch, yaw, 0);
    LTVector movement = rotation.Forward() * float(Down('W') - Down('S'))
        + rotation.Right() * float(Down('D') - Down('A'))
        + LTVector(0, float(Down('E') - Down('Q')), 0);
    LTVector position;
    client.GetObjectPos(camera, &position);
    if (movement.MagSqr() > 0)
    {
        movement.Normalize();
        const float moveSpeed = Down(VK_SHIFT) ? speed * 4.0f : speed;
        position += movement * (moveSpeed * std::min(client.GetFrameTime(), 0.1f));
    }
    client.SetObjectPosAndRotation(camera, &position, &rotation);
}

FreeCamera::CameraPose FreeCamera::Pose(ILTClient& client, HLOCALOBJ camera) const
{
    LTVector position;
    client.GetObjectPos(camera, &position);
    return {position, yaw, pitch};
}

void FreeCamera::SetPose(ILTClient& client, HLOCALOBJ camera, const LTVector& position,
    float newYaw, float newPitch)
{
    yaw = newYaw;
    pitch = newPitch;
    const LTRotation rotation(pitch, yaw, 0);
    client.SetObjectPosAndRotation(camera, &position, &rotation);
}
