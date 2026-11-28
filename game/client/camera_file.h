#pragma once

#include "ltbasedefs.h"
#include <filesystem>

struct CameraFile
{
    LTVector position;
    LTVector forward;
    LTVector up;
    float halfWidth = 0;
    float halfHeight = 0;
    int width = 0;
    int height = 0;
};

CameraFile ParseCameraFile(const std::filesystem::path& path, bool startPose = false);
