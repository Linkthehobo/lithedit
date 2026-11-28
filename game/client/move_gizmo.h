#pragma once

#include "move_gizmo_math.h"
#include "imgui.h"
#include <algorithm>
#include <array>

namespace move_gizmo
{
inline const std::array<LTVector, 3> Axes{{{1, 0, 0}, {0, 1, 0}, {0, 0, 1}}};
inline constexpr int Planes[][2] = {{0, 1}, {0, 2}, {1, 2}};
inline constexpr const char* Names[] = {"X", "Y", "Z", "XY", "XZ", "YZ"};

struct Ray
{
    LTVector origin, direction;
};

struct View
{
    LTVector origin;
    LTRotation rotation;
    float width, height, tanX, tanY;

    Ray PointerRay(ImVec2 point) const
    {
        return {origin, (rotation.Forward()
            + rotation.Right() * ((2 * point.x / width - 1) * tanX)
            + rotation.Up() * ((1 - 2 * point.y / height) * tanY)).GetNormalized()};
    }

    float Depth(const LTVector& point) const
    {
        return (point - origin).Dot(rotation.Forward());
    }

    bool Project(const LTVector& point, ImVec2& screen) const
    {
        const float depth = Depth(point);
        if (depth <= 0.01f) return false;
        const auto offset = point - origin;
        screen = {width * (1 + offset.Dot(rotation.Right()) / (depth * tanX)) / 2,
            height * (1 - offset.Dot(rotation.Up()) / (depth * tanY)) / 2};
        return true;
    }
};

inline std::optional<LTVector> ProjectDrag(const Ray& ray, const LTVector& centre, int part)
{
    if (part < 3) return OnAxis(ray.origin, ray.direction, centre, Axes[part]);
    const auto& plane = Planes[part - 3];
    return OnPlane(ray.origin, ray.direction, centre, Axes[3 - plane[0] - plane[1]]);
}

inline float Cross(ImVec2 a, ImVec2 b, ImVec2 p)
{
    return (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x);
}

struct Shape
{
    std::array<ImVec2, 4> points{};
    bool visible = false;
};

class Layout
{
public:
    Layout(const View& view, const LTVector& centre)
    {
        const float length = 72 * WorldPerPixel(view.Depth(centre), view.tanY, view.height);
        ImVec2 pivot;
        if (!view.Project(centre, pivot)) return;
        for (int axis = 0; axis < 3; ++axis)
        {
            auto& shape = shapes[axis];
            shape.points[0] = pivot;
            if (!view.Project(centre + Axes[axis] * length, shape.points[1])) continue;
            const auto end = shape.points[1];
            const float dx = end.x - pivot.x, dy = end.y - pivot.y;
            const float pixels = std::sqrt(dx * dx + dy * dy);
            if (pixels < 12) continue;
            const float x = dx / pixels, y = dy / pixels;
            shape.points[2] = {end.x - 11 * x + 5 * y, end.y - 11 * y - 5 * x};
            shape.points[3] = {end.x - 11 * x - 5 * y, end.y - 11 * y + 5 * x};
            shape.visible = true;
        }
        for (int plane = 0; plane < 3; ++plane)
        {
            auto& shape = shapes[plane + 3];
            const auto a = Axes[Planes[plane][0]] * length;
            const auto b = Axes[Planes[plane][1]] * length;
            const auto start = centre + (a + b) * 0.23f;
            shape.visible = view.Project(start, shape.points[0])
                && view.Project(start + a * 0.23f, shape.points[1])
                && view.Project(start + (a + b) * 0.23f, shape.points[2])
                && view.Project(start + b * 0.23f, shape.points[3])
                && std::abs(Cross(shape.points[0], shape.points[1], shape.points[2])) >= 24;
        }
    }

    int Hit(ImVec2 mouse) const
    {
        int nearest = -1;
        float distance = 7;
        for (int part = 0; part < 3; ++part)
        {
            const auto& [a, b, left, right] = shapes[part].points;
            if (!shapes[part].visible) continue;
            const float dx = b.x - a.x, dy = b.y - a.y;
            const float along = ((mouse.x - a.x) * dx + (mouse.y - a.y) * dy) / (dx * dx + dy * dy);
            if (along < 0.14f || along > 1.08f) continue;
            const float pixels = std::abs(Cross(a, b, mouse)) / std::sqrt(dx * dx + dy * dy);
            if (pixels < distance)
            {
                distance = pixels;
                nearest = part;
            }
        }
        if (nearest >= 0) return nearest;
        for (int part = 3; part < 6; ++part)
        {
            if (!shapes[part].visible) continue;
            const auto& [a, b, c, d] = shapes[part].points;
            const float sign = Cross(a, b, c) > 0 ? 1.f : -1.f;
            if (sign * Cross(a, b, mouse) >= 0 && sign * Cross(b, c, mouse) >= 0
                && sign * Cross(c, d, mouse) >= 0 && sign * Cross(d, a, mouse) >= 0)
                return part;
        }
        return -1;
    }

    void Draw(ImDrawList& draw, int highlighted) const
    {
        constexpr ImU32 colors[] = {IM_COL32(245, 70, 61, 255), IM_COL32(82, 224, 93, 255),
            IM_COL32(73, 142, 255, 255)};
        for (int part : {3, 4, 5, 0, 1, 2})
        {
            if (!shapes[part].visible) continue;
            const auto& [a, b, c, d] = shapes[part].points;
            const auto color = part == highlighted ? IM_COL32(255, 225, 45, 255)
                : colors[part < 3 ? part : 3 - Planes[part - 3][0] - Planes[part - 3][1]];
            if (part >= 3)
            {
                draw.AddQuadFilled(a, b, c, d, (color & ~IM_COL32_A_MASK) | IM_COL32(0, 0, 0, 95));
                draw.AddQuad(a, b, c, d, color);
            }
            else
            {
                draw.AddLine(a, b, color, 2.5f);
                draw.AddTriangleFilled(b, c, d, color);
                draw.AddText({b.x + 6, b.y + 3}, color, Names[part]);
            }
        }
    }

private:
    std::array<Shape, 6> shapes{};
};
}
