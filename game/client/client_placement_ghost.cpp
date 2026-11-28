#include "client_shell.h"

#include <chrono>
#include <cstring>
#include <sstream>

// Content Browser live preview: one translucent model at the placement point.
// The session computes the point and model; nothing here edits the map.

void LitheditClientShell::ReadModelSkins(std::istringstream& line, std::vector<std::string>& skins, std::vector<std::string>& styles)
{
    std::string token;
    while (line >> token && token != "|")
        if (skins.size() < MAX_MODEL_TEXTURES) skins.push_back(DecodeObjectToken(token).value_or(""));
    while (styles.size() < MAX_MODEL_RENDERSTYLES && line >> token)
        styles.push_back(DecodeObjectToken(token).value_or(""));
}

HLOCALOBJ LitheditClientShell::CreatePreviewModel(const std::string& file, const std::vector<std::string>& skins,
                             const std::vector<std::string>& styles, const LTVector& position,
                             const LTRotation& rotation, const LTVector& scale, uint32 flags)
{
    ObjectCreateStruct create;
    create.m_ObjectType = OT_MODEL;
    create.m_Flags = flags;
    create.m_Pos = position;
    create.m_Rotation = rotation;
    create.m_Scale = scale;
    if (file.empty() || file.size() >= sizeof create.m_Filename) return nullptr;
    strcpy_s(create.m_Filename, file.c_str());
    for (size_t i = 0; i < skins.size() && i < MAX_MODEL_TEXTURES; ++i)
        if (skins[i].size() < sizeof create.m_SkinNames[i]) strcpy_s(create.m_SkinNames[i], skins[i].c_str());
    for (size_t i = 0; i < styles.size() && i < MAX_MODEL_RENDERSTYLES; ++i)
        if (styles[i].size() < sizeof create.m_RenderStyleNames[i])
            strcpy_s(create.m_RenderStyleNames[i], styles[i].c_str());
    auto model = g_pLTClient->CreateObject(&create);
    // Reject the engine's default.ltb fallback, as the viewport models do.
    char actual[MAX_CS_FILENAME_LEN + 1]{};
    if (model && (g_pLTClient->GetModelLT()->GetModelDBFilename(model, actual, sizeof actual) != LT_OK
                  || _stricmp(actual, create.m_Filename) != 0))
    {
        g_pLTClient->RemoveObject(model);
        model = nullptr;
    }
    return model;
}

void LitheditClientShell::ClearPlacementGhost()
{
    if (placementGhost) g_pLTClient->RemoveObject(placementGhost);
    placementGhost = nullptr;
    ghostKey.clear();
    lastPreviewRequest.clear();
}

void LitheditClientShell::UpdatePlacementPreview(const std::string& ray)
{
    const bool wanted = !ui.seasonPending && ui.PreviewSelection() && !ui.gameView && !ray.empty()
        && ui.buildingSince == std::chrono::steady_clock::time_point{};
    if (!wanted)
    {
        if (placementGhost || !lastPreviewRequest.empty()) ClearPlacementGhost();
        return;
    }
    const auto now = std::chrono::steady_clock::now();
    // A lost reply must not stop previews for good.
    if (previewInFlight && now - previewSentAt < std::chrono::seconds(2)) return;
    if (Dragging() || movePending || now - previewSentAt < std::chrono::milliseconds(100)) return;
    const auto request = std::to_string(ui.PreviewSelection()) + " " + ray;
    if (request == lastPreviewRequest) return;
    link.Send("placement-preview " + request);
    lastPreviewRequest = request;
    previewInFlight = true;
    previewSentAt = now;
}

void LitheditClientShell::ShowPlacementGhost(std::istringstream& line)
{
    previewInFlight = false;
    uint32 slot;
    LTVector position, angles, scale;
    std::string mesh;
    if (!(line >> slot >> position.x >> position.y >> position.z >> angles.x >> angles.y >> angles.z
          >> scale.x >> scale.y >> scale.z >> mesh) || slot != ui.PreviewSelection())
        return;
    const auto file = DecodeObjectToken(mesh).value_or("");
    std::vector<std::string> skins, styles;
    ReadModelSkins(line, skins, styles);

    LTRotation rotation;
    g_pLTClient->Common()->SetupEuler(rotation, angles.x, angles.y, angles.z);
    auto key = file;
    for (const auto* group : {&skins, &styles})
        for (const auto& item : *group) key += "|" + item;
    if (key != ghostKey)
    {
        const auto request = lastPreviewRequest;
        ClearPlacementGhost();
        lastPreviewRequest = request;
        ghostKey = key;  // Also remembers a failed load, so it is not retried every request.
        placementGhost = CreatePreviewModel(file, skins, styles, position, rotation, scale, FLAG_VISIBLE);
        if (!placementGhost) return;
        g_pLTClient->SetObjectColor(placementGhost, 0.6f, 0.85f, 1.0f, 0.5f);
        return;
    }
    if (!placementGhost) return;
    g_pLTClient->SetObjectPosAndRotation(placementGhost, &position, &rotation);
    g_pLTClient->SetObjectScale(placementGhost, &scale);
}
