#include "client_shell.h"

namespace {
using SaveBitmap = int (__cdecl*)(const wchar_t*);
template<typename T>
T EngineExport(const char* name)
{
    return reinterpret_cast<T>(GetProcAddress(GetModuleHandleW(nullptr), name));
}

class CoplanarDepthBias
{
public:
    CoplanarDepthBias()
    {
        void* hook = nullptr;
        g_pLTClient->GetEngineHook(const_cast<char*>("d3ddevice"), &hook);
        auto* candidate = static_cast<IDirect3DDevice9*>(hook);
        if (candidate && SUCCEEDED(candidate->GetRenderState(D3DRS_DEPTHBIAS, &previous)))
        {
            const float bias = -0.000001f;
            DWORD bits;
            static_assert(sizeof(bits) == sizeof(bias));
            memcpy(&bits, &bias, sizeof(bits));
            if (SUCCEEDED(candidate->SetRenderState(D3DRS_DEPTHBIAS, bits))) device = candidate;
        }
    }

    ~CoplanarDepthBias() { Restore(); }

    void Restore()
    {
        if (device) device->SetRenderState(D3DRS_DEPTHBIAS, previous);
        device = nullptr;
    }

private:
    IDirect3DDevice9* device = nullptr;
    DWORD previous = 0;
};

void SaveShot(const std::filesystem::path& path)
{
    const auto save = EngineExport<SaveBitmap>("LitheditSaveBitmap");
    if (!save || !save(path.c_str()))
        throw std::runtime_error("could not save BMP");
}

}

void LitheditClientShell::DrawActorMarkers()
{
    if (!ui.markers || flying) return;
    const auto view = PointerView(ui.window);
    if (!view) return;
    std::vector<LT_LINEF> lines;
    std::vector<LT_LINEF> highlights;
    for (const auto& actor : editorActors)
    {
        if (!actor.position || ui.hiddenActors.count(actor.id) ||
            (actor.model && !ui.selectedActors.count(actor.id))) continue;
        const bool selected = ui.selectedActors.count(actor.id) != 0;
        const LTVector position = *actor.position + (selected ? moveDelta : LTVector(0, 0, 0));
        ImVec2 point;
        if (!view->Project(position, point)
            || point.x < 0 || point.x >= view->width || point.y < 0 || point.y >= view->height)
            continue;
        constexpr LT_VERTRGBA colors[] = {
            {91, 192, 235, 255}, {253, 200, 103, 255}, {121, 220, 171, 255}, {220, 151, 234, 255},
        };
        const auto style = std::hash<std::string>{}(actor.className);
        const float unit = 2 * view->Depth(position) * view->tanY / view->height;
        const auto right = view->rotation.Right() * unit, up = view->rotation.Up() * unit;
        const auto polygon = [&](auto& output, int sides, float radius, LT_VERTRGBA color)
        {
            for (int side = 0; side < sides; ++side)
            {
                LT_LINEF edge{};
                edge.rgba = color;
                for (int end = 0; end < 2; ++end)
                {
                    const float angle = (side + end) * (6.283185307f / sides);
                    const auto vertex = position + (right * std::sin(angle) + up * std::cos(angle)) * radius;
                    edge.verts[end].x = vertex.x;
                    edge.verts[end].y = vertex.y;
                    edge.verts[end].z = vertex.z;
                }
                output.push_back(edge);
            }
        };
        polygon(lines, 3 + int(style % 4), 5, colors[style % std::size(colors)]);
        if (selected) polygon(highlights, 12, 9, {255, 245, 174, 255});
    }
    DrawLines(lines, true);
    DrawLines(highlights, true);
}

void LitheditClientShell::ClearPreview()
{
    for (auto& item : preview)
        item.second.texture.Release(*g_pLTClient->GetTexInterface());
    preview.clear();
    previewGhost.clear();
    previewRemaining = 0;
    explicitGhost = materialPreview = false;
}

void LitheditClientShell::ClearVisibleWorld()
{
    for (auto& item : visibleWorld)
        item.second.texture.Release(*g_pLTClient->GetTexInterface());
    visibleWorld.clear();
    filteredWorld = false;
}

LTRESULT LitheditClientShell::RenderEditorCamera()
{
    if (!filteredWorld) return g_pLTClient->RenderCamera(camera, g_pLTClient->GetFrameTime());
    g_pLTClient->RunConsoleString("DrawWorld 0");
    g_pLTClient->RunConsoleString("DrawWorldModels 0");
    const auto result = g_pLTClient->RenderCamera(camera, g_pLTClient->GetFrameTime());
    g_pLTClient->RunConsoleString("DrawWorld 1");
    g_pLTClient->RunConsoleString("DrawWorldModels 1");
    if (result != LT_OK) return result;
    auto* draw = g_pLTClient->GetDrawPrim();
    if (draw->BeginDrawPrim() != LT_OK) return result;
    draw->SetCamera(camera);
    draw->SetTransformType(DRAWPRIM_TRANSFORM_WORLD);
    draw->SetCullMode(DRAWPRIM_CULL_NONE);
    draw->SetFogEnable(false);
    draw->SetZBufferMode(DRAWPRIM_ZRW);
    draw->SetAlphaBlendMode(DRAWPRIM_NOBLEND);
    for (auto& item : visibleWorld)
    {
        auto& batch = item.second;
        draw->SetTexture(batch.texture.handle);
        draw->SetColorOp(batch.texture.handle ? DRAWPRIM_MODULATE : DRAWPRIM_NOCOLOROP);
        draw->DrawPrim(batch.triangles.data(), static_cast<uint32>(batch.triangles.size()));
    }
    draw->SetTexture(nullptr);
    draw->EndDrawPrim();
    return result;
}

void LitheditClientShell::DrawPreview()
{
    const bool moving = moveDelta.MagSqr() > 0 || TransformChanged();
    if (previewRemaining || previewGhost.empty()
        || (!explicitGhost && !materialPreview && !TransformChanged() && (previewDelta + moveDelta).MagSqr() == 0)) return;
    auto* draw = g_pLTClient->GetDrawPrim();
    if (draw->BeginDrawPrim() != LT_OK) return;
    draw->SetCamera(camera);
    draw->SetTransformType(DRAWPRIM_TRANSFORM_WORLD);
    draw->SetCullMode(DRAWPRIM_CULL_NONE);
    draw->SetFogEnable(false);
    draw->SetZBufferMode(DRAWPRIM_ZRO);
    draw->SetAlphaBlendMode(DRAWPRIM_BLEND_MOD_SRCALPHA);
    draw->SetColorOp(DRAWPRIM_NOCOLOROP);
    draw->SetTexture(nullptr);
    // Bias the coplanar ghost toward the camera while retaining scene occlusion.
    CoplanarDepthBias depthBias;
    const bool displaced = explicitGhost || moving || previewDelta.MagSqr() > 0;
    const bool copying = (Dragging() && duplicateDrag) || (movePending && pendingDuplicate);
    if (displaced && !ui.gameView && !copying)
        draw->DrawPrim(previewGhost.data(), static_cast<uint32>(previewGhost.size()));
    const bool biasMaterial = materialPreview && !displaced;
    if (!biasMaterial) depthBias.Restore();
    draw->SetZBufferMode(DRAWPRIM_ZRW);
    draw->SetAlphaBlendMode(DRAWPRIM_NOBLEND);
    for (auto& item : preview)
    {
        auto& batch = item.second;
        draw->SetTexture(batch.texture.handle);
        draw->SetColorOp(batch.texture.handle ? DRAWPRIM_MODULATE : DRAWPRIM_NOCOLOROP);
        if (moving)
        {
            auto triangles = batch.triangles;
            for (size_t i = 0; i < triangles.size(); ++i)
            {
                for (auto& vertex : triangles[i].verts)
                {
                    const LTVector original(vertex.x, vertex.y, vertex.z);
                    TransformVertex(vertex);
                    if (dragTool == Tool::Scale && TransformChanged())
                    {
                        const auto delta = LTVector(vertex.x, vertex.y, vertex.z) - original;
                        vertex.u += delta.Dot(batch.uvAxes[i][0]);
                        vertex.v += delta.Dot(batch.uvAxes[i][1]);
                    }
                }
            }
            draw->DrawPrim(triangles.data(), static_cast<uint32>(triangles.size()));
        }
        else
            draw->DrawPrim(batch.triangles.data(), static_cast<uint32>(batch.triangles.size()));
    }
    depthBias.Restore();
    draw->SetTexture(nullptr);
    draw->EndDrawPrim();
}

void LitheditClientShell::DrawSurfaces()
{
    if (!ui.surfaces || ui.gameView || surfaceTriangles.empty()) return;
    auto* draw = g_pLTClient->GetDrawPrim();
    if (draw->BeginDrawPrim() != LT_OK) return;
    draw->SetCamera(camera);
    draw->SetTransformType(DRAWPRIM_TRANSFORM_WORLD);
    draw->SetCullMode(DRAWPRIM_CULL_NONE);
    draw->SetFogEnable(false);
    draw->SetZBufferMode(DRAWPRIM_ZRO);
    draw->SetAlphaBlendMode(DRAWPRIM_BLEND_MOD_SRCALPHA);
    draw->SetColorOp(DRAWPRIM_NOCOLOROP);
    draw->SetTexture(nullptr);
    {
        CoplanarDepthBias depthBias;
        draw->DrawPrim(surfaceTriangles.data(), static_cast<uint32>(surfaceTriangles.size()));
    }
    draw->EndDrawPrim();
}

template<class Vertex>
void LitheditClientShell::TransformVertex(Vertex& vertex) const
{
    const LTVector original(vertex.x, vertex.y, vertex.z);
    auto point = original + moveDelta;
    if (brushCentre && TransformChanged())
    {
        const int part = Dragging() ? dragPart : pendingPart;
        auto relative = original - *brushCentre;
        if (dragTool == Tool::Scale)
        {
            const float factor = scaleSize / scaleStart;
            if (part == 3) relative *= factor;
            else
            {
                const auto& axis = move_gizmo::Axes[part];
                relative += axis * (axis.Dot(relative) * (factor - 1));
            }
        }
        else
        {
            const auto& axis = move_gizmo::Axes[part];
            const float angle = rotateDegrees * (3.141592654f / 180);
            const float cosine = std::cos(angle);
            relative = relative * cosine + axis.Cross(relative) * std::sin(angle)
                + axis * (axis.Dot(relative) * (1 - cosine));
        }
        point = *brushCentre + relative;
    }
    vertex.x = point.x;
    vertex.y = point.y;
    vertex.z = point.z;
}

void LitheditClientShell::DrawLines(std::vector<LT_LINEF>& lines, bool selectionLines)
{
    if (lines.empty())
        return;
    auto* draw = g_pLTClient->GetDrawPrim();
    if (draw->BeginDrawPrim() != LT_OK)
        return;
    draw->SetCamera(camera);
    draw->SetTransformType(DRAWPRIM_TRANSFORM_WORLD);
    draw->SetZBufferMode(selectionLines ? DRAWPRIM_NOZ : DRAWPRIM_ZRO);
    draw->SetColorOp(DRAWPRIM_NOCOLOROP);
    draw->SetTexture(nullptr);
    draw->DrawPrim(lines.data(), static_cast<uint32>(lines.size()));
    draw->EndDrawPrim();
}

void LitheditClientShell::CaptureFrame(const std::filesystem::path& path)
{
    UpdateActorModels();
    g_pLTClient->ClearScreen(nullptr, CLEARSCREEN_SCREEN | CLEARSCREEN_RENDER, nullptr);
    if (g_pLTClient->Start3D() != LT_OK)
        throw std::runtime_error("could not start viewer capture frame");
    const auto rendered = RenderEditorCamera();
    if (rendered == LT_OK)
    {
        DrawPreview();
        DrawSurfaces();
    }
    g_pLTClient->End3D(0);
    if (rendered != LT_OK)
        throw std::runtime_error("could not render viewer capture frame");
    SaveShot(path);
}

void LitheditClientShell::RenderFrame()
{
    RenderThumbnail();  // Before the full clear, which wipes its scratch corner.
    g_pLTClient->ClearScreen(nullptr, CLEARSCREEN_SCREEN | CLEARSCREEN_RENDER, nullptr);
    if (g_pLTClient->Start3D() != LT_OK)
        return;
    const LTRESULT rendered = RenderEditorCamera();
    if (rendered == LT_OK)
    {
        DrawPreview();
        DrawSurfaces();
        if (!ui.gameView && ui.markers)
        {
            if (editor) DrawActorMarkers();
            else DrawLines(markerLines, false);
        }
        if (!ui.gameView && ui.outlines)
        {
            if (moveDelta.MagSqr() > 0 || TransformChanged())
            {
                auto moved = outline;
                for (auto& edge : moved)
                    for (auto& vertex : edge.verts) TransformVertex(vertex);
                DrawLines(moved, true);
            }
            else DrawLines(outline, true);
        }
        ui.Render();
    }
    g_pLTClient->End3D(0);
    if (rendered == LT_OK)
    {
        if (!shotPath.empty() && ++frames == 4)
        {
            SaveShot(shotPath);
            g_pLTClient->Shutdown();
            return;
        }
        if (takeScreenshot)
        {
            takeScreenshot = false;
            try
            {
                std::filesystem::create_directories(L"shots");
                const auto ticks = std::chrono::system_clock::now().time_since_epoch().count();
                SaveShot(std::filesystem::path(L"shots") / (std::to_wstring(ticks) + L".bmp"));
            }
            catch (const std::exception& error)
            {
                fprintf(stderr, "lithedit: F12 screenshot failed: %s\n", error.what());
            }
        }
    }
    g_pLTClient->FlipScreen(0);
}
