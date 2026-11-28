#pragma once

#include "move_gizmo.h"

namespace transform_gizmo
{
inline constexpr ImU32 Colors[] = {IM_COL32(245, 70, 61, 255), IM_COL32(82, 224, 93, 255),
    IM_COL32(73, 142, 255, 255), IM_COL32(235, 235, 235, 255)};
inline constexpr auto Highlight = IM_COL32(255, 225, 45, 255);
inline constexpr int Segments = 64;

struct Handle
{
    int part = -1;
    ImVec2 direction{};
    float pixelsPerUnit = 1;
};

class Layout
{
public:
    Layout(const move_gizmo::View& view, const LTVector& centre, bool rotate) : rings(rotate)
    {
        using move_gizmo::Axes;
        unitsPerPixel = move_gizmo::WorldPerPixel(view.Depth(centre), view.tanY, view.height);
        if (!view.Project(centre, pivot)) return;
        valid = true;
        const float radius = 72 * unitsPerPixel;
        for (int axis = 0; axis < 3; ++axis)
        {
            if (rings)
            {
                for (int i = 0; i < Segments; ++i)
                {
                    const float angle = i * (6.283185307f / Segments);
                    const auto point = centre + (Axes[(axis + 1) % 3] * std::cos(angle)
                        + Axes[(axis + 2) % 3] * std::sin(angle)) * radius;
                    visible[axis][i] = view.Project(point, points[axis][i]);
                }
            }
            else
            {
                auto& end = points[axis][0];
                visible[axis][0] = view.Project(centre + Axes[axis] * radius, end)
                    && std::hypot(end.x - pivot.x, end.y - pivot.y) >= 12;
            }
        }
    }

    Handle Hit(ImVec2 mouse) const
    {
        if (!valid) return {};
        if (!rings && std::abs(mouse.x - pivot.x) <= 8 && std::abs(mouse.y - pivot.y) <= 8)
            return {3, {0.70710678f, -0.70710678f}, 1 / unitsPerPixel};
        Handle hit;
        float nearest = 8;
        for (int axis = 0; axis < 3; ++axis)
        {
            for (int i = 0; i < (rings ? Segments : 1); ++i)
            {
                const int next = (i + 1) % Segments;
                if (!visible[axis][i] || (rings && !visible[axis][next])) continue;
                const auto a = rings ? points[axis][i] : pivot;
                const auto b = points[axis][rings ? next : 0];
                const float x = b.x - a.x, y = b.y - a.y;
                const float length = std::hypot(x, y);
                if (length < 0.1f) continue;
                const float along = ((mouse.x - a.x) * x + (mouse.y - a.y) * y) / length;
                const float t = std::clamp(along / length, rings ? 0.f : 0.15f, 1.f);
                const float distance = std::hypot(mouse.x - (a.x + x * t), mouse.y - (a.y + y * t));
                if (distance >= nearest) continue;
                nearest = distance;
                hit = {axis, {x / length, y / length},
                    rings ? length / (360.f / Segments) : length / (144 * unitsPerPixel)};
            }
        }
        return hit;
    }

    void Draw(ImDrawList& draw, int highlight) const
    {
        if (!valid) return;
        for (int axis = 0; axis < 3; ++axis)
        {
            const auto color = axis == highlight ? Highlight : Colors[axis];
            if (rings)
            {
                for (int i = 0; i < Segments; ++i)
                {
                    const int next = (i + 1) % Segments;
                    if (visible[axis][i] && visible[axis][next])
                        draw.AddLine(points[axis][i], points[axis][next], color, 2.5f);
                }
            }
            else if (visible[axis][0])
            {
                const auto end = points[axis][0];
                draw.AddLine(pivot, end, color, 2.5f);
                DrawBox(draw, end, color);
                draw.AddText({end.x + 7, end.y + 3}, color, move_gizmo::Names[axis]);
            }
        }
        if (!rings) DrawBox(draw, pivot, highlight == 3 ? Highlight : Colors[3]);
    }

private:
    static void DrawBox(ImDrawList& draw, ImVec2 point, ImU32 color)
    {
        draw.AddRectFilled({point.x - 5, point.y - 5}, {point.x + 5, point.y + 5}, color);
    }

    bool rings, valid = false;
    float unitsPerPixel = 0;
    ImVec2 pivot{};
    ImVec2 points[3][Segments]{};
    bool visible[3][Segments]{};
};
}
