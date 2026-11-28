#include "iltphysics.h"
#include <cmath>
#include <cstdlib>
#include <cstdint>
#include <windows.h>
#include <vector>

namespace {
struct WalkStep
{
    LTVector start, target, horizontal, end;
    CollisionInfo support{};
    bool supported = false;
};

void WriteVector(FILE* output, const LTVector& point)
{
    std::fprintf(output, "[%.9g,%.9g,%.9g]", point.x, point.y, point.z);
}

void WriteContact(FILE* output, const CollisionInfo& contact, bool present)
{
    if (!present)
    {
        std::fputs("null", output);
        return;
    }
    std::fputs("{\"normal\":", output);
    WriteVector(output, contact.m_Plane.m_Normal);
    std::fprintf(output, ",\"face\":[%u,%u]}",
        contact.m_hPoly.m_nWorldIndex, contact.m_hPoly.m_nPolyIndex);
}

// Identical input seeds drive the same heading on each eight-step segment.
bool WalkProbe(HOBJECT box, LTVector dims, const LTVector& start,
               const LTVector& settings, LTVector& hit, unsigned& unsupported,
               std::vector<WalkStep>* trace)
{
    auto seed = static_cast<std::uint32_t>(settings.x);
    const auto steps = static_cast<unsigned>(settings.y);
    const float stride = settings.z;
    g_pLTServer->TeleportObject(box, &start);
    g_pLTServer->Physics()->SetObjectDims(box, &dims, 0);
    g_pLTServer->Common()->SetObjectFlags(box, OFT_Flags, FLAG_SOLID, FLAG_SOLID | FLAG_NOSLIDING);
    const float diagonal = 0.70710678f;
    const LTVector headings[] = {{1, 0, 0}, {diagonal, 0, diagonal}, {0, 0, 1},
        {-diagonal, 0, diagonal}, {-1, 0, 0}, {-diagonal, 0, -diagonal},
        {0, 0, -1}, {diagonal, 0, -diagonal}};
    LTVector delta;
    hit = start;
    bool moved = true;
    for (unsigned step = 0; step < steps; ++step)
    {
        if (step % 8 == 0)
        {
            seed = seed * 1664525u + 1013904223u;
            delta = headings[seed >> 29] * stride;
        }
        WalkStep sample;
        sample.start = hit;
        LTVector target = hit + delta;
        sample.target = target;
        moved = g_pLTServer->MoveObject(box, &target) == LT_OK
            && g_pLTServer->GetObjectPos(box, &hit) == LT_OK;
        if (!moved)
            break;
        sample.horizontal = hit;
        target = hit - LTVector(0, 8, 0);
        moved = g_pLTServer->MoveObject(box, &target) == LT_OK
            && g_pLTServer->GetObjectPos(box, &hit) == LT_OK;
        if (!moved)
            break;
        sample.end = hit;
        sample.supported = g_pLTServer->Physics()->GetStandingOn(box, &sample.support) == LT_OK
            && sample.support.m_hObject && sample.support.m_Plane.m_Normal.y > 0;
        if (!sample.supported)
            ++unsupported;
        if (trace)
            trace->push_back(sample);
    }
    g_pLTServer->Common()->SetObjectFlags(box, OFT_Flags, 0, FLAG_SOLID | FLAG_NOSLIDING);
    return moved && std::isfinite(hit.x) && std::isfinite(hit.y) && std::isfinite(hit.z);
}

void RunCollisionProbe()
{
    const char* inputPath = std::getenv("LITHEDIT_PROBE_INPUT");
    const char* outputPath = std::getenv("LITHEDIT_PROBE_OUTPUT");
    if (!inputPath || !outputPath)
        return;
    using BoxIsClear = bool (*)(const LTVector*, const LTVector*);
    auto boxIsClear = reinterpret_cast<BoxIsClear>(
        GetProcAddress(GetModuleHandleA("Server.dll"), "LithEditBoxIsClear"));
    if (!boxIsClear)
        return;
    FILE* input = std::fopen(inputPath, "r");
    if (!input)
        return;
    FILE* output = std::fopen(outputPath, "w");
    if (!output)
    {
        std::fclose(input);
        return;
    }

    ObjectCreateStruct create;
    create.Clear();
    auto* object = g_pLTServer->CreateObject(g_pLTServer->GetClass("BaseClass"), &create);
    HOBJECT box = object ? g_pLTServer->ObjectToHandle(object) : nullptr;
    LTVector dims(16, 36, 16);
    bool first = true;
    char mode;
    LTVector start, end;
    std::fputs("[\n", output);
    while (std::fscanf(input, " %c %f %f %f %f %f %f", &mode,
        &start.x, &start.y, &start.z, &end.x, &end.y, &end.z) == 7)
    {
        if (!first)
            std::fputs(",\n", output);
        first = false;
        LTVector hit;
        bool found = false;
        if (mode == 'r')
        {
            IntersectQuery query{};
            IntersectInfo info{};
            query.m_From = start;
            query.m_To = end;
            query.m_Flags = INTERSECT_OBJECTS | IGNORE_NONSOLID;
            found = g_pLTServer->IntersectSegment(&query, &info);
            if (found)
                hit = info.m_Point;
        }
        else if (mode == 'v')
        {
            found = boxIsClear(&start, &dims);
            hit = start;
        }
        else if ((mode == 'w' || mode == 't') && box && boxIsClear(&start, &dims)
                 && end.x >= 0 && end.x < 16777216 && end.y >= 1 && end.y <= 1024
                 && end.z > 0 && end.z <= 32)
        {
            unsigned unsupported = 0;
            std::vector<WalkStep> trace;
            if (WalkProbe(box, dims, start, end, hit, unsupported, mode == 't' ? &trace : nullptr))
            {
                std::fprintf(output, "{\"position\":[%.9g,%.9g,%.9g],\"unsupported_steps\":%u",
                    hit.x, hit.y, hit.z, unsupported);
                if (mode == 't')
                {
                    std::fputs(",\"steps\":[", output);
                    for (std::size_t i = 0; i < trace.size(); ++i)
                    {
                        const auto& sample = trace[i];
                        std::fputs(i ? ",{\"start\":" : "{\"start\":", output);
                        WriteVector(output, sample.start);
                        std::fputs(",\"target\":", output);
                        WriteVector(output, sample.target);
                        std::fputs(",\"horizontal\":", output);
                        WriteVector(output, sample.horizontal);
                        std::fputs(",\"end\":", output);
                        WriteVector(output, sample.end);
                        std::fputs(",\"support\":", output);
                        WriteContact(output, sample.support, sample.supported);
                        std::fputc('}', output);
                    }
                    std::fputc(']', output);
                }
                std::fputc('}', output);
                continue;
            }
        }
        else if (mode == 'f' && box && boxIsClear(&start, &dims))
        {
            g_pLTServer->TeleportObject(box, &start);
            g_pLTServer->Physics()->SetObjectDims(box, &dims, 0);
            g_pLTServer->Common()->SetObjectFlags(box, OFT_Flags, FLAG_SOLID | FLAG_NOSLIDING, FLAG_SOLID | FLAG_NOSLIDING);
            CollisionInfo support{};
            const bool moved = g_pLTServer->MoveObject(box, &end) == LT_OK
                && g_pLTServer->GetObjectPos(box, &hit) == LT_OK;
            const bool supported = g_pLTServer->Physics()->GetStandingOn(box, &support) == LT_OK
                && support.m_hObject;
            g_pLTServer->Common()->SetObjectFlags(box, OFT_Flags, 0, FLAG_SOLID | FLAG_NOSLIDING);
            found = moved && std::abs(hit.x - start.x) <= 0.01f
                && std::abs(hit.z - start.z) <= 0.01f && hit.y < start.y - 0.01f
                && supported && support.m_Plane.m_Normal.y > 0;
            if (moved && std::isfinite(hit.x) && std::isfinite(hit.y) && std::isfinite(hit.z))
            {
                const LTVector normal = supported ? support.m_Plane.m_Normal : LTVector(0, 0, 0);
                std::fprintf(output, "{\"bottom\":[%.9g,%.9g,%.9g],\"landed\":%s,"
                    "\"support_normal\":[%.9g,%.9g,%.9g],\"support_face\":[%u,%u]}",
                    hit.x, hit.y - dims.y, hit.z, found ? "true" : "false",
                    normal.x, normal.y,
                    normal.z, support.m_hPoly.m_nWorldIndex, support.m_hPoly.m_nPolyIndex);
                continue;
            }
        }
        if (found)
            std::fprintf(output, "[%.9g, %.9g, %.9g]", hit.x, hit.y, hit.z);
        else
            std::fputs("null", output);
    }
    std::fputs("\n]\n", output);
    if (box)
        g_pLTServer->RemoveObject(box);
    std::fclose(output);
    std::fclose(input);
}
}
