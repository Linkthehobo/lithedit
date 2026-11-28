#include "camera_file.h"

#include <cmath>
#include <fstream>
#include <locale>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string_view>

namespace {
template<typename... T>
bool ReadValues(std::istringstream& line, T&... values)
{
    if (!(line >> ... >> values))
        return false;
    line >> std::ws;
    return line.eof() && (std::isfinite(values) && ...);
}
}

CameraFile ParseCameraFile(const std::filesystem::path& path, bool startPose)
{
    std::ifstream in(path);
    if (!in)
        throw std::runtime_error("could not open camera file");

    CameraFile camera;
    std::set<std::string> seen;
    std::string text;
    while (std::getline(in, text))
    {
        std::istringstream line(text);
        line.imbue(std::locale::classic());
        std::string key;
        line >> key;
        bool valid;
        if (key == "position")
            valid = ReadValues(line, camera.position.x, camera.position.y, camera.position.z);
        else if (key == "forward")
            valid = ReadValues(line, camera.forward.x, camera.forward.y, camera.forward.z);
        else if (key == "up")
            valid = ReadValues(line, camera.up.x, camera.up.y, camera.up.z);
        else if (key == "half_size")
            valid = ReadValues(line, camera.halfWidth, camera.halfHeight)
                && camera.halfWidth > 0 && camera.halfHeight > 0;
        else if (key == "screen")
            valid = ReadValues(line, camera.width, camera.height) && camera.width > 0 && camera.height > 0;
        else
            continue;
        if (!valid || !seen.insert(key).second)
            throw std::runtime_error("invalid key: " + key);
    }
    if (in.bad())
        throw std::runtime_error("could not read camera file");
    for (const char* key : {"position", "forward", "up", "half_size", "screen"})
        if (!seen.count(key) && (!startPose || (std::string_view(key) != "half_size" && std::string_view(key) != "screen")))
            throw std::runtime_error(std::string("missing key: ") + key);
    return camera;
}
