#pragma once

#include "ltbasedefs.h"
#include <chrono>

class ILTClient;

class FreeCamera
{
public:
    void Initialize(ILTClient& client);
    struct CameraPose { LTVector position; float yaw; float pitch; };

    void Update(ILTClient& client, HLOCALOBJ camera, bool editor = false, bool flying = false);
    CameraPose Pose(ILTClient& client, HLOCALOBJ camera) const;
    void SetPose(ILTClient& client, HLOCALOBJ camera, const LTVector& position, float yaw, float pitch);

private:
    std::chrono::steady_clock::time_point fpsSince = std::chrono::steady_clock::now();
    unsigned frames = 0;
    float speed = 400.0f;
    float pitch = 0;
    float yaw = 0;
};
