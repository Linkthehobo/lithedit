#pragma once

#include <cmath>
#include <optional>

namespace move_gizmo
{
inline float Snap(float value, int step)
{
    return std::round(value / step) * step;
}

inline float WorldPerPixel(float depth, float tanHalfFov, float pixels)
{
    return 2 * depth * tanHalfFov / pixels;
}

template<class Vector>
std::optional<Vector> OnAxis(const Vector& rayOrigin, const Vector& rayDirection,
                             const Vector& centre, const Vector& axis)
{
    const auto offset = rayOrigin - centre;
    const float alignment = rayDirection.Dot(axis);
    const float denominator = 1 - alignment * alignment;
    if (denominator < 0.0001f) return {};
    const float rayDistance = (alignment * offset.Dot(axis) - offset.Dot(rayDirection)) / denominator;
    if (rayDistance < 0) return {};
    return axis * (offset.Dot(axis) + alignment * rayDistance);
}

template<class Vector>
std::optional<Vector> OnPlane(const Vector& rayOrigin, const Vector& rayDirection,
                              const Vector& centre, const Vector& normal)
{
    const float alignment = rayDirection.Dot(normal);
    if (std::abs(alignment) < 0.01f) return {};
    const auto offset = rayOrigin - centre;
    const float rayDistance = -offset.Dot(normal) / alignment;
    if (rayDistance < 0) return {};
    const auto point = offset + rayDirection * rayDistance;
    return point - normal * point.Dot(normal);
}
}
