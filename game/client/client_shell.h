#pragma once

#include "editor_controls.h"
#include "viewer_crash.h"
#include "iclientshell.h"
#include "iltclient.h"
#include "ltobjectcreate.h"
#include "camera_file.h"
#include "free_camera.h"
#include "editor_link.h"
#include "editor_ui.h"
#include "transform_gizmo.h"
#include "iltdrawprim.h"
#include "ilttexinterface.h"
#include <d3d9.h>
#include <unordered_map>
#include <unordered_set>
#include "iltmessage.h"
#include "iltcommon.h"
#include "iltmodel.h"
#include "../marker_message.h"
#include <vector>
#include <iomanip>
#include <locale>
#include <sstream>
#include <limits>

#include <windows.h>
#include <shellapi.h>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string_view>

class LitheditClientShell : public IClientShellStub
{
public:
    declare_interface(LitheditClientShell);

    LTRESULT OnEngineInitialized(RMode* mode, LTGUID*) override;

    void Update() override;

    void OnEngineTerm() override;

    void OnEvent(uint32 event, uint32) override;

    void OnMessage(ILTMessage_Read* message) override;

    void OnKeyUp(int key) override;

    void OnEnterWorld() override;

private:
    void StartWorld();

    void CreateCamera();

    static std::ostringstream ProtocolLine();

    void RequestEditorCatalogs();

    struct EditorActor
    {
        uint32 id;
        std::string name;
        std::string className;
        std::optional<LTVector> position;
        std::optional<LTVector> rotation;
        bool scalable = false;
        bool wantsModel = false;
        std::string mesh;
        std::vector<std::string> skins, styles;
        LTVector scale{1, 1, 1};
        LTVector bounds{12, 12, 12};
        HLOCALOBJ model = nullptr;
    };

    void ObjectStatus(const std::string& text);

    static std::optional<std::string> DecodeObjectToken(const std::string& token, size_t limit = 510);

    void SendObjectTransform(std::istringstream& line);

    void SendPlacement(std::istringstream& line, bool spawn);

    void ReceiveEditor(const std::string& message);

    [[noreturn]] void Relaunch(const FreeCamera::CameraPose& current);

    [[noreturn]] void FailReload(const std::string& reason);

    void ReloadWorld(const std::string& world);

    static void CALLBACK StartReload(HWND, UINT, UINT_PTR timer, DWORD);

    void UpdateEditor(bool drawUi);

    std::optional<move_gizmo::View> PointerView(HWND window) const;

    void DrawActorMarkers();
    void ClearActorModels();
    void LoadActorModels();
    void UpdateActorModels();
    void UpdatePlacementPreview(const std::string& ray);
    void ShowPlacementGhost(std::istringstream& line);
    void ClearPlacementGhost();
    static void ReadModelSkins(std::istringstream& line, std::vector<std::string>& skins,
                               std::vector<std::string>& styles);
    static HLOCALOBJ CreatePreviewModel(const std::string& file, const std::vector<std::string>& skins,
                                        const std::vector<std::string>& styles, const LTVector& position,
                                        const LTRotation& rotation, const LTVector& scale, uint32 flags);
    void RequestThumbnails();
    void QueueThumbnail(std::istringstream& line);
    void RenderThumbnail();
    struct PendingThumb
    {
        uint32 slot;
        std::string file;
        std::vector<std::string> skins, styles;
        unsigned failures = 0;
    };
    std::unordered_set<uint32> loggedThumbnailFailures;
    std::vector<PendingThumb> thumbQueue;
    int thumbsInFlight = 0;
    HLOCALOBJ thumbCamera = nullptr;
    HLOCALOBJ placementGhost = nullptr;
    std::string ghostKey, lastPreviewRequest;
    bool previewInFlight = false;
    std::chrono::steady_clock::time_point previewSentAt{};
    std::string lastModelFailure;

    void Pick(const move_gizmo::Ray& pointer, const move_gizmo::View& view, ImVec2 mouse, bool contextClick = false);

    bool ReceiveContextReply(const std::string& command, std::istringstream& line);
    void DrawViewportContext();
    void FocusSelection();
    void UpdateBookmarkKeys(bool enabled, bool control);
    std::array<bool, 10> bookmarkKeys{};
    std::string contextRay, contextTarget;
    ImVec2 contextMouse{};
    bool contextPending = false, contextReady = false;

    using Tool = EditorUi::Tool;

    std::optional<LTVector> SelectionPivot() const;

    bool HasScalableSelection() const;

    void UpdateTransform(ImVec2 mouse);

    bool TransformChanged() const;

    void ClearActorCopies();
    void ResetDragPreview();

    bool Dragging() const { return dragPart >= 0; }

    void CancelDrag();

    void FinishDrag();

    std::string MoveStatus() const;

    void DrawGizmo();

    void ClearPreview();
    void ClearVisibleWorld();
    LTRESULT RenderEditorCamera();

    void DrawPreview();
    void DrawSurfaces();

    template<class Vertex>
    void TransformVertex(Vertex& vertex) const;

    void DrawLines(std::vector<LT_LINEF>& lines, bool selectionLines);

    void RenderFrame();
    void CaptureView(std::istringstream& line);
    void CaptureFrame(const std::filesystem::path& path);

    StartGameRequest request;
    FreeCamera::CameraPose reloadPose{};
    std::chrono::steady_clock::time_point reloadDeadline{};
    bool reloading = false;
    UINT_PTR reloadTimer = 0;
    inline static LitheditClientShell* reloadOwner = nullptr;
    bool editorPipe = false;
    bool headless = false;
    bool started = false;
    bool loaded = false;
    bool quitAfterLoad = false;
    bool initFailed = false;
    bool takeScreenshot = false;
    int frames = 0;
    std::chrono::steady_clock::time_point quitAt;
    FreeCamera freeCamera;
    EditorUi ui;
    EditorLink link;
    bool editor = false;
    bool freeStart = false;
    bool editorHadFocus = false;
    bool lostFocus = false;
    static constexpr auto& EditorKeys = editor_controls::Keys;
    bool keyHeld[std::size(EditorKeys)] = {};
    bool rightHeld = false;
    bool flying = false;
    float startYaw = 0, startPitch = 0;
    int step = 16;
    std::string brushRecord;
    std::vector<EditorActor> editorActors, previousActors;
    uint32 requestedDetails = 0;
    std::string propertyRecord;
    std::string selection = "nothing selected";
    std::string status, lastTitle;
    std::chrono::steady_clock::time_point statusUntil;
    struct PreviewBatch
    {
        EditorTexture texture;
        uint32 width = 1, height = 1;
        std::vector<LT_POLYFT3> triangles;
        std::vector<std::array<LTVector, 2>> uvAxes;
    };
    std::unordered_map<std::string, PreviewBatch> preview, visibleWorld;
    bool filteredWorld = false;
    std::vector<LT_POLYF3> previewGhost;
    LTVector previewDelta;
    size_t previewRemaining = 0;
    bool explicitGhost = false, materialPreview = false;
    std::optional<LTVector> brushCentre;
    LTVector dragStart, moveDelta{0, 0, 0};
    Tool dragTool = Tool::Move;
    transform_gizmo::Handle dragHandle;
    ImVec2 dragMouse;
    float rotateDegrees = 0, scaleStart = 0, scaleSize = 0, scaleMinimum = 0;
    int dragPart = -1, hoverPart = -1, pendingPart = -1;
    std::unordered_map<uint32, HLOCALOBJ> actorCopies;
    bool suppressActorCopies = false;
    bool movePending = false, actorDragPending = false, duplicateDrag = false, pendingDuplicate = false;
    std::vector<LT_LINEF> outline;
    std::vector<LT_POLYF3> surfaceTriangles, pendingSurfaceTriangles;
    std::array<size_t, 2> pendingSurfaceCounts{};
    bool receivingSurfaces = false;
    std::vector<LT_LINEF> markerLines;
    HLOCALOBJ camera = nullptr;
    CameraFile pose;
    LTRotation shotRotation;
    float fovX = 1.57079633f;
    float fovY = 1.0f;
    std::filesystem::path shotPath;
};
