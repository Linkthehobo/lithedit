#include "../game/client/move_gizmo_math.h"

#include <cassert>

namespace
{
struct Vec
{
    float x, y, z;

    Vec operator+(Vec b) const { return {x + b.x, y + b.y, z + b.z}; }
    Vec operator-(Vec b) const { return {x - b.x, y - b.y, z - b.z}; }
    Vec operator*(float scale) const { return {x * scale, y * scale, z * scale}; }
    float Dot(Vec b) const { return x * b.x + y * b.y + z * b.z; }
};

bool Near(float a, float b) { return std::abs(a - b) < 0.0001f; }
}

int main()
{
    using namespace move_gizmo;
    const Vec x{1, 0, 0}, y{0, 1, 0}, z{0, 0, 1}, centre{10, 20, 30};
    const auto axis = OnAxis(Vec{16, 22, 34}, Vec{0, -0.6f, -0.8f}, centre, x);
    assert(axis && Near(axis->x, 6) && axis->y == 0 && axis->z == 0);
    const auto angled = OnAxis(Vec{13, 20, 34}, Vec{0.6f, 0, -0.8f}, centre, x);
    assert(angled && Near(angled->x, 6));
    assert(!OnAxis(Vec{16, 22, 34}, x, centre, x));
    assert(!OnAxis(Vec{16, 22, 34}, y, centre, x));

    const auto plane = OnPlane(Vec{16, 22, 34}, Vec{0, 0, -1}, centre, z);
    assert(plane && plane->x == 6 && plane->y == 2 && plane->z == 0);
    assert(!OnPlane(Vec{16, 22, 34}, x, centre, z));
    assert(!OnPlane(Vec{16, 22, 34}, z, centre, z));

    assert(Snap(7.99f, 16) == 0 && Snap(-7.99f, 16) == 0);
    assert(Snap(8, 16) == 16 && Snap(-8, 16) == -16);
    assert(Snap(48, 32) == 64 && Snap(-48, 32) == -64);
    assert(Near(WorldPerPixel(500, 0.75f, 1000), 0.75f));
    assert(Near(WorldPerPixel(1000, 0.75f, 1000) / 2, WorldPerPixel(500, 0.75f, 1000)));
}
