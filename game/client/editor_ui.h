#pragma once

#include <windows.h>
#include <array>
#include <chrono>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>
#include <unordered_map>
#include <unordered_set>

struct IDirect3DDevice9;
struct IDirect3DTexture9;
struct ImGuiContext;
struct ImFont;
class ILTClient;
class EditorLink;
#include "editor_texture.h"

class EditorUi
{
public:
    ~EditorUi();
    void Initialize(ILTClient& client);
    void ConfigureAppearance(int pixels);
    void SuspendRenderer();
    void Shutdown();
    bool BeginFrame(ILTClient& client);
    void Draw(EditorLink& link, int step, const std::string& selection, const std::string& status, bool moving, const std::string& centreRay, const char* world);
    void EndFrame();
    void Render();
    bool OverViewport() const;
    bool Typing() const;
    std::optional<POINT> TakeContextClick(bool blocked);
    bool HasBrushSelection() const { return !selectedBrush.empty() && selectedBrush != "none"; }
    std::string SelectionClassTarget() const;

    const auto& BrushSize() const { return size; }
    void SetDetails(const std::array<double, 3>& centre, const std::array<double, 3>& size);
    void ClearDetails();
    std::string modelWarning;
    struct ActorRow { uint32_t id; std::string name, type, model, subtype; };
    struct ActorField { std::string kind, name, value; };
    std::vector<ActorRow> actorRows;
    struct PlacementRow { uint32_t id; std::string type, model, source; };
    std::vector<PlacementRow> placementRows;
    std::vector<uint32_t> recentPlacements;
    const PlacementRow* ContextPlacement() const;
    void EndPlacementList();
    void RememberPlacement(uint32_t slot);
    void ClearModelThumbnails();
    struct ValidationRef { uint32_t id; std::string name, position; };
    struct ValidationRow
    {
        bool error, info;
        std::string check, message;
        std::vector<ValidationRef> refs;
    };
    std::vector<ValidationRow> validationRows;
    struct HistoryRow { uint32_t index; bool redo; std::string label, author; };
    std::vector<HistoryRow> historyRows;
    bool showHistory = false;
    bool validating = false;
    std::vector<ActorField> actorFields;
    std::unordered_set<uint32_t> selectedActors, hiddenActors, lockedActors;
    std::string actorSurface, actorTexture, fieldError, pendingField;
    uint32_t detailsId = 0;
    void SetActorSelection(std::optional<uint32_t> actor, std::optional<std::array<float, 3>> mixed);
    void CopySelection(EditorLink& link) const;
    void SetSelectionVisibility(EditorLink& link, const char* action) const;
    std::string pasteRay;
    void SendSelectionEdit(EditorLink& link, const std::string& action) const;
    bool surfaceSnapping = false;
    bool seasonPending = false;
    std::string season = "summer";
    int rotationSnap = 15;
    float scaleSnap = 0;

    void BeginBrushList();
    void AddBrushRecord(const std::string& record);
    size_t EndBrushList();
    void SelectBrush(const std::string& id);
    void SelectGroup(const std::string& ids);
    void BeginTextureList();
    void AddTexture(std::string path);
    size_t EndTextureList();
    EditorTexture LoadTexture(ILTClient& client, const std::string& path,
                               const char** failure = nullptr);
    bool faceMode = false;
    std::string faceTexture;
    int selectedFaceCount = 0;
    int replaceCount = -1;
    void ReceiveReplacePreview(int count, const std::string& arguments);
    void FindBrush() { help = false; showOutliner = focusSearch = true; }
    // Content Browser entry to preview in the world, or 0 while the browser is closed.
    uint32_t PreviewSelection() const { return showContent ? placementSelection : 0; }
    // Content Browser model pictures, rendered by the shell one per frame.
    struct ModelThumb { IDirect3DTexture9* image = nullptr; bool done = false; };
    std::unordered_map<uint32_t, ModelThumb> modelThumbs;  // Present = requested.
    std::vector<uint32_t> thumbWanted;  // Visible tiles with no request yet, refilled each frame.
    IDirect3DDevice9* Device() const { return textureDevice; }
    static constexpr unsigned ThumbSide = 96;
    // Content Browser drag into the viewport: the tile being dragged, and the one
    // released over the viewport this frame (the shell places it at the mouse).
    uint32_t dragSlot = 0, droppedSlot = 0;

    HWND window = nullptr;
    ImFont* headingFont = nullptr;
    bool browserCollapsed = false;
    bool viewportExpanded = true;
    bool gameView = false;
    bool markers = true;
    bool outlines = true;
    bool surfaces = false;
    std::string surfaceStatus;
    double textureShiftStep = 8;
    bool help = false;
    enum class Tool { Select, Move, Rotate, Scale };
    Tool tool = Tool::Select;
    bool exit = false;
    bool dirty = false;
    bool statusError = false;
    std::string type, lighting;
    std::vector<std::string> textures;
    std::chrono::steady_clock::time_point buildingSince{};

private:
    std::optional<uint32_t> actorSelection;
    std::optional<std::array<float, 3>> mixedPivot;
    std::array<float, 3> mixedPosition{};
    int fontPixels = 0;
    static LRESULT CALLBACK WindowProc(HWND, UINT, WPARAM, LPARAM, UINT_PTR, DWORD_PTR);
    void TrackContextClick(UINT message, WPARAM wp, LPARAM lp);
    POINT rightPress{};
    std::optional<POINT> rightClick;
    bool contextPress = false, contextBlocked = false;
    void DrawDetails(EditorLink& link, const std::string& selection, bool busy);
    void DrawOutliner(EditorLink& link, bool busy);
    void FilterOutliner();
    void DrawActorFields(EditorLink& link);
    void SendObjectField(EditorLink& link, uint32_t id, const std::string& field, const std::string& json);
    void SendNameEdit(EditorLink& link, const std::string& key, const std::string& value);
    void BeginRename(const std::string& key, const std::string& name);
    bool DrawInlineName(EditorLink& link, const std::string& key);
    std::string renameKey;
    std::array<char, 4096> renameBuffer{};
    bool renameFocus = false;
    void DrawTextures(EditorLink& link, bool busy);
    void DrawValidation(EditorLink& link, bool busy);
    bool showValidation = false, openValidation = false, validationRequested = false;
    int validationFilter = 0;
    void DrawContent(EditorLink& link, bool busy, const std::string& ray);
    std::array<char, 128> placementSearch{};
    uint32_t placementSelection = 0;
    int placementCategory = -1;
    bool placementGrid = true, placementRequested = false, placementReady = false;
    void FilterTextures();
    void ClearThumbnails();
    struct TextureRow
    {
        std::string path, name, searchName;
        size_t folder;
    };
    struct Thumbnail
    {
        IDirect3DTexture9* image = nullptr;
        unsigned width = 0, height = 0;
        int lastFrame = 0;
        const char* failure = nullptr;
    };
    const Thumbnail* GetThumbnail(size_t index);
    void LoadThumbnail(Thumbnail& thumb, const std::string& path);
    ILTClient* textureClient = nullptr;
    IDirect3DDevice9* textureDevice = nullptr;
    std::vector<TextureRow> textureRows;
    std::vector<std::string> folders;
    std::vector<size_t> textureFolderCounts;
    std::unordered_map<std::string, size_t> folderIndices;
    std::vector<size_t> visibleTextures;
    std::unordered_map<size_t, Thumbnail> thumbnails;
    std::array<char, 256> textureSearch{};
    std::unordered_set<std::string> selectedGroup;
    std::string rangeAnchor;
    std::array<bool, 7> actorGroups{true, true, true, true, true, true, true};
    std::string selectedTexture;
    std::array<char, 261> replaceFrom{}, replaceTo{};
    bool replaceWholeMap = false;
    std::string replacePreview;
    int boxSize[3] = {256, 256, 256};
    std::unordered_set<std::string> failedTextureLoads;
    bool revealTexture = false;
    size_t textureFolder = 0;
    int thumbnailBudget = 0;
    bool showTextures = false, showContent = false, textureFilterChanged = true, textureListRequested = false;
    struct OutlinerRow
    {
        std::string id, name, hint, searchName;
        int parent = -1, depth = 0;
        bool group = false, open = true;
    };
    std::vector<OutlinerRow> brushRows;
    std::unordered_map<std::string, int> brushIndices;
    std::vector<int> visibleRows;
    std::array<char, 256> search{};
    std::string selectedBrush;
    size_t brushCount = 0, matchCount = 0;
    int scrollRow = -1;
    bool showOutliner = true, focusSearch = false, filterChanged = true, revealBrush = false;
    ImGuiContext* context = nullptr;
    bool renderer = false;
    bool hasDetails = false;
    bool editingCentre = false;
    std::array<double, 3> centre{}, position{}, size{};
};
