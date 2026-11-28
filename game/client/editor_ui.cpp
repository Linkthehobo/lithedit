#include "editor_ui.h"
#include "editor_controls.h"
#include "editor_link.h"
#include "editor_ui_shared.h"
#include <algorithm>
#include <iomanip>
#include <sstream>

using namespace editor_ui_detail;

void EditorUi::Draw(EditorLink& link, int step, const std::string& selection, const std::string& status, bool moving, const std::string& centreRay, const char* world)
{
    namespace controls = editor_controls;
    const auto display = ImGui::GetIO().DisplaySize;
    const float row = ImGui::GetFrameHeightWithSpacing();
    const float padding = ImGui::GetStyle().WindowPadding.y;
    const float toolbar = 2 * row + 2 * padding;
    const float footer = row + 2 * padding;
    const float detailsWidth = std::clamp(display.x * 0.24f, 215.0f, 355.0f);
    const auto button = [this](const char* glyph, const char* name, Surface surface = Metal) {
        const auto label = std::string(headingFont ? glyph : name) + "###" + name;
        const bool pressed = ThemeButton(label.c_str(), surface);
        ImGui::SetItemTooltip("%s", name);
        return pressed;
    };
    const auto split = [] {
        ImGui::SameLine();
        const auto min = ImGui::GetCursorScreenPos();
        ImGui::GetWindowDrawList()->AddLine(min, ImVec2(min.x, min.y + ImGui::GetFrameHeight()), Outline);
        ImGui::Dummy(ImVec2(1, ImGui::GetFrameHeight()));
        ImGui::SameLine();
    };
    const auto issues = std::count_if(validationRows.begin(), validationRows.end(),
        [](const auto& row) { return !row.info; });
    const bool busy = buildingSince != std::chrono::steady_clock::time_point{};
    if (!validationRequested) { link.Send("list-validation"); validationRequested = true; }
    ImGui::SetNextWindowPos(ImVec2(0, 0));
    ImGui::SetNextWindowSize(ImVec2(display.x, toolbar));
    if (ImGui::Begin("Toolbar", nullptr, FixedPanel | ImGuiWindowFlags_MenuBar
                     | ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoScrollbar))
    {
        if (ImGui::BeginMenuBar())
        {
            const auto start = ImGui::GetCursorScreenPos();
            Paint(ImVec2(0, start.y), ImVec2(display.x, start.y + ImGui::GetFrameHeight()), Header);
            if (ImGui::BeginMenu("File"))
            {
                if (ImGui::MenuItem("Save", controls::Save.shortcut, false, !busy && !moving))
                {
                    buildingSince = std::chrono::steady_clock::now();
                    link.Send("save");
                }
                if (ImGui::MenuItem("Exit")) exit = true;
                ImGui::EndMenu();
            }
            if (ImGui::BeginMenu("Edit"))
            {
                if (ImGui::MenuItem("Undo", controls::Undo.shortcut, false, !busy && !moving)) link.Send("undo");
                if (ImGui::MenuItem("Redo", controls::Redo.shortcut, false, !busy && !moving)) link.Send("redo");
                const bool canEdit = !busy && !moving;
                if (ImGui::MenuItem("Copy", "Ctrl+C", false, canEdit)) CopySelection(link);
                if (ImGui::MenuItem("Paste", "Ctrl+V", false, canEdit && !pasteRay.empty())) link.Send("paste-ray " + pasteRay);
                if (ImGui::MenuItem("Snap to floor", controls::Floor.shortcut, false, canEdit)) SendSelectionEdit(link, "snap-floor");
                if (ImGui::MenuItem("Duplicate", controls::Duplicate.shortcut, false, canEdit)) SendSelectionEdit(link, "duplicate");
                ImGui::PushStyleColor(ImGuiCol_Text, Error);
                if (ImGui::MenuItem("Delete", controls::Delete.shortcut, false, canEdit)) SendSelectionEdit(link, "delete");
                ImGui::PopStyleColor();
                ImGui::EndMenu();
            }
            if (ImGui::BeginMenu("Tools", !moving))
            {
                if (ImGui::MenuItem("Select", controls::Select.shortcut, tool == Tool::Select)) tool = Tool::Select;
                if (ImGui::MenuItem("Move", controls::Move.shortcut, tool == Tool::Move)) tool = Tool::Move;
                if (ImGui::MenuItem("Rotate", controls::Rotate.shortcut, tool == Tool::Rotate)) tool = Tool::Rotate;
                if (ImGui::MenuItem("Scale", controls::Scale.shortcut, tool == Tool::Scale)) tool = Tool::Scale;
                ImGui::EndMenu();
            }
            if (ImGui::BeginMenu("Add", !busy && !moving && !centreRay.empty()))
            {
                static int shape = 0, sides = 8, steps = 8, direction = 0;
                constexpr const char* names[] = {"Box", "Wedge", "Cylinder", "Stairs"};
                constexpr const char* kinds[] = {"box", "wedge", "cylinder", "stairs"};
                constexpr const char* directions[] = {"+x", "-x", "+z", "-z"};
                ImGui::Combo("Shape", &shape, names, IM_ARRAYSIZE(names));
                ImGui::InputInt3("Size X/Y/Z", boxSize);
                if (shape == 2) ImGui::InputInt("Sides", &sides);
                if (shape == 3) ImGui::InputInt("Steps", &steps);
                if (shape == 1 || shape == 3)
                    ImGui::Combo("High side", &direction, directions, IM_ARRAYSIZE(directions));
                const bool valid = boxSize[0] > 0 && boxSize[1] > 0 && boxSize[2] > 0;
                ImGui::BeginDisabled(!valid);
                const bool add = button(icon::Box, "Add brush");
                ImGui::EndDisabled();
                if (add)
                {
                    std::ostringstream command;
                    command << "add-shape " << kinds[shape] << ' ' << (shape == 3 ? steps : sides)
                            << ' ' << directions[direction] << ' ' << centreRay;
                    for (const int size : boxSize) command << ' ' << size;
                    if (!selectedTexture.empty()) command << ' ' << std::quoted(selectedTexture);
                    link.Send(command.str());
                    faceMode = false;
                    tool = Tool::Move;
                }
                ImGui::EndMenu();
            }
            if (ImGui::BeginMenu("View"))
            {
                if (ImGui::MenuItem("Outliner", nullptr, &showOutliner) && showOutliner)
                    revealBrush = true;
                if (ImGui::MenuItem("Search Outliner", controls::Find.shortcut)) FindBrush();
                ImGui::MenuItem("Textures", nullptr, &showTextures);
                ImGui::MenuItem("Content Browser", nullptr, &showContent);
                if (ImGui::BeginMenu("Season", !busy && !seasonPending))
                {
                    for (const auto& option : {controls::Binding{"Summer", "summer"},
                                               controls::Binding{"Fall", "fall"},
                                               controls::Binding{"Winter", "winter"},
                                               controls::Binding{"Spring", "spring"}})
                        if (ImGui::MenuItem(option.action, nullptr, season == option.shortcut)
                            && season != option.shortcut)
                        {
                            seasonPending = true;
                            link.Send(std::string("viewport-season ") + option.shortcut);
                        }
                    ImGui::EndMenu();
                }
                ImGui::MenuItem("Message Log", nullptr, &showValidation);
                ImGui::MenuItem("Game View", controls::Game.shortcut, &gameView);
                ImGui::MenuItem("Markers", nullptr, &markers);
                if (ImGui::MenuItem("Unhide all", "Alt+H", false, !busy && !moving && !hiddenActors.empty()))
                    link.Send("set-hidden clear");
                ImGui::MenuItem("Outlines", nullptr, &outlines);
                if (ImGui::MenuItem("Surfaces", nullptr, &surfaces))
                {
                    surfaceStatus.clear();
                    link.Send(surfaces ? "surfaces on" : "surfaces off");
                }
                ImGui::MenuItem("Help", controls::Help.shortcut, &help);
                ImGui::EndMenu();
            }
            if (ImGui::BeginMenu("Window"))
            {
                ImGui::MenuItem("Undo History", nullptr, &showHistory);
                ImGui::EndMenu();
            }
            ImGui::EndMenuBar();
        }
        ImGui::BeginDisabled(moving);
        ImGui::BeginDisabled(busy);
        if (button(icon::Save, "Save"))
        {
            buildingSince = std::chrono::steady_clock::now();
            link.Send("save");
        }
        ImGui::SameLine();
        if (button(icon::Undo2, "Undo")) link.Send("undo");
        ImGui::SameLine();
        if (button(icon::Redo2, "Redo")) link.Send("redo");
        ImGui::EndDisabled();
        split();
        const controls::Binding tools[] = {controls::Select, controls::Move, controls::Rotate, controls::Scale};
        const char* glyphs[] = {icon::MousePointer2, icon::Move, icon::RotateCw, icon::Scaling};
        for (size_t index = 0; index < std::size(tools); ++index)
        {
            const auto choice = static_cast<Tool>(index);
            if (button(glyphs[index], tools[index].action, tool == choice ? Selected : Metal)) tool = choice;
            if (index + 1 < std::size(tools)) ImGui::SameLine();
        }
        split();
        const auto snapCombo = [&](const char* glyph, const char* caption, const char* command,
                                   int current, std::initializer_list<int> values, const char* suffix)
        {
            const auto valueLabel = [suffix](int value) { return value ? std::to_string(value) + suffix : "Default"; };
            const auto label = std::string(headingFont ? glyph : caption) + " " + valueLabel(current)
                + (headingFont ? std::string(" ") + icon::ChevronDown : " v") + "###" + caption;
            if (ThemeButton(label.c_str(), current ? Selected : Metal)) ImGui::OpenPopup(caption);
            ImGui::SetItemTooltip("%s", caption);
            const auto min = ImGui::GetItemRectMin(), max = ImGui::GetItemRectMax();
            ImGui::SetNextWindowPos(ImVec2(min.x, max.y));
            if (ImGui::BeginPopup(caption))
            {
                for (const int value : values)
                {
                    if (ThemeSelectable(valueLabel(value).c_str(), value == current))
                        link.Send(std::string(command) + ' ' + std::to_string(value));
                    if (value == current) ImGui::SetItemDefaultFocus();
                }
                ImGui::EndPopup();
            }
        };
        snapCombo(icon::Grid3x3, "Grid", "step", step, {1, 2, 4, 8, 16, 32, 64, 128, 256}, "");
        ImGui::SameLine();
        snapCombo(icon::RotateCw, "Rotation", "rotation-snap", rotationSnap, {5, 10, 15, 45, 90}, "\xC2\xB0");
        ImGui::SameLine();
        snapCombo(icon::Scaling, "Scale", "scale-snap", static_cast<int>(scaleSnap), {0, 5, 10, 25, 50, 100}, "%");
        split();
        ImGui::AlignTextToFramePadding();
        ImGui::Text("%s Lit", icon::Sun);
        ImGui::SameLine();
        if (button(markers ? icon::Eye : icon::EyeOff, "Show markers", markers ? Selected : Metal))
            markers = !markers;
        ImGui::SameLine();
        if (button(icon::Layers, "Surface snapping", surfaceSnapping ? Selected : Metal))
            surfaceSnapping = !surfaceSnapping;
        ImGui::SameLine();
        if (button(icon::BrickWall, faceMode ? "Face selection" : "Brush selection", faceMode ? Selected : Metal))
        {
            faceMode = !faceMode;
            if (faceMode) tool = Tool::Select;
            else link.Send("clear-face");
        }
        ImGui::SetItemTooltip("Switch between brush and face selection (toolbar only)");
        split();
        if (button(icon::Camera, "Viewport")) ImGui::OpenPopup("Viewport options");
        if (ImGui::BeginPopup("Viewport options"))
        {
            ImGui::MenuItem("Game View", controls::Game.shortcut, &gameView);
            ImGui::MenuItem("Markers", nullptr, &markers);
            ImGui::MenuItem("Outlines", nullptr, &outlines);
            ImGui::EndPopup();
        }
        ImGui::SameLine();
        ImGui::BeginDisabled(busy || validating);
        const auto validation = validating ? std::string("Validating...") :
            "Validate \xC2\xB7 " + std::to_string(issues) + " issues";
        if (ThemeButton((std::string(issues ? icon::TriangleAlert : icon::Check) + " " + validation).c_str(),
                        issues ? Alert : Metal))
        {
            showValidation = openValidation = true;
            browserCollapsed = false;
            link.Send("validate");
        }
        ImGui::EndDisabled();
        ImGui::EndDisabled();
    }
    ImGui::End();

    const float browser = (showTextures || showContent || showValidation)
        ? (browserCollapsed ? row + 2 * padding : (std::min)(270.0f, display.y * 0.44f)) : 0;
    const float left = showOutliner || help ? (std::min)(detailsWidth, display.x * 0.28f) : 0;
    const float viewportWidth = display.x - detailsWidth - left;
    if (viewportWidth > 0 && display.y - toolbar - footer - browser > row + 2 * padding)
    {
        ImGui::GetBackgroundDrawList()->AddRect(ImVec2(left, toolbar),
            ImVec2(display.x - detailsWidth, display.y - footer - browser), Outline);
        ImGui::SetNextWindowPos(ImVec2(left, toolbar));
        ImGui::SetNextWindowSize(ImVec2(viewportWidth, (viewportExpanded ? 2 : 1) * row + 2 * padding));
        if (ImGui::Begin("Viewport header", nullptr, FixedPanel | ImGuiWindowFlags_NoTitleBar
                         | ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse))
        {
            const bool wasExpanded = viewportExpanded;
            viewportExpanded = Section("VIEWPORT", headingFont, true);
            if (viewportExpanded && wasExpanded)
            {
                ImGui::Text("%s Perspective", icon::Camera);
                ImGui::SameLine();
                if (button(markers ? icon::Eye : icon::EyeOff, "Show markers", markers ? Selected : Metal))
                    markers = !markers;
                ImGui::SameLine();
                if (button(icon::BrickWall, "Show outlines", outlines ? Selected : Metal))
                    outlines = !outlines;
            }
        }
        ImGui::End();
    }
    if (!showOutliner || help) renameKey.clear();
    if (showOutliner && !help)
    {
        ImGui::SetNextWindowPos(ImVec2(0, toolbar));
        ImGui::SetNextWindowSize(ImVec2((std::min)(detailsWidth, display.x * 0.28f), display.y - toolbar - footer - browser));
        if (ImGui::Begin("Outliner", nullptr, FixedPanel | ImGuiWindowFlags_NoTitleBar))
        {
            if (Section("WORLD OUTLINER", headingFont, true)) DrawOutliner(link, busy || moving);
            else renameKey.clear();
        }
        ImGui::End();
    }

    ImGui::SetNextWindowPos(ImVec2(display.x - detailsWidth, toolbar));
    ImGui::SetNextWindowSize(ImVec2(detailsWidth, display.y - toolbar - footer - browser));
    if (ImGui::Begin("Details", nullptr, FixedPanel | ImGuiWindowFlags_NoTitleBar)
        && Section("DETAILS", headingFont, true))
    {
        DrawDetails(link, selection, busy || moving);
        if (faceMode)
            ImGui::TextWrapped("Face texture: %s", faceTexture.empty() ? "Select a face" : faceTexture.c_str());
    }
    ImGui::End();

    if (showTextures || showContent || showValidation)
    {
        ImGui::SetNextWindowPos(ImVec2(0, display.y - footer - browser));
        ImGui::SetNextWindowSize(ImVec2(display.x, browser));
        if (ImGui::Begin("Browser", nullptr, FixedPanel | ImGuiWindowFlags_NoTitleBar))
        {
            const auto min = ImGui::GetCursorScreenPos();
            Paint(min, ImVec2(min.x + ImGui::GetContentRegionAvail().x, min.y + ImGui::GetFrameHeight()), Header);
            if (ImGui::ArrowButton("Collapse browser", browserCollapsed ? ImGuiDir_Right : ImGuiDir_Down))
                browserCollapsed = !browserCollapsed;
            ImGui::SameLine();
            ImGui::PushFont(headingFont);
            ImGui::PushStyleColor(ImGuiCol_Text, Heading);
            if (ImGui::BeginTabBar("BottomBrowser", ImGuiTabBarFlags_NoCloseWithMiddleMouseButton))
            {
                if (showValidation && ImGui::BeginTabItem("MESSAGE LOG", &showValidation,
                        openValidation ? ImGuiTabItemFlags_SetSelected : 0))
                {
                    UnderlineTab();
                    ImGui::PopStyleColor();
                    ImGui::PopFont();
                    if (!browserCollapsed)
                    {
                        if (!modelWarning.empty())
                            ImGui::TextWrapped("%s", modelWarning.c_str());
                        DrawValidation(link, busy || moving);
                    }
                    ImGui::PushFont(headingFont);
                    ImGui::PushStyleColor(ImGuiCol_Text, Heading);
                    ImGui::EndTabItem();
                }
                openValidation = false;
                if (showContent && ImGui::BeginTabItem("CONTENT BROWSER", &showContent))
                {
                    UnderlineTab();
                    ImGui::PopStyleColor();
                    ImGui::PopFont();
                    if (!browserCollapsed) DrawContent(link, busy || moving, centreRay);
                    ImGui::PushFont(headingFont);
                    ImGui::PushStyleColor(ImGuiCol_Text, Heading);
                    ImGui::EndTabItem();
                }
                if (showTextures && ImGui::BeginTabItem("TEXTURE BROWSER", &showTextures))
                {
                    UnderlineTab();
                    ImGui::PopStyleColor();
                    ImGui::PopFont();
                    if (!browserCollapsed) DrawTextures(link, busy || moving);
                    ImGui::PushFont(headingFont);
                    ImGui::PushStyleColor(ImGuiCol_Text, Heading);
                    ImGui::EndTabItem();
                }
                ImGui::EndTabBar();
            }
            ImGui::PopStyleColor();
            ImGui::PopFont();
        }
        if (!showContent) placementRequested = false;
        if (browserCollapsed && !ImGui::IsMouseDown(ImGuiMouseButton_Left)) dragSlot = 0;
        ImGui::End();
    }

    if (showHistory)
    {
        ImGui::SetNextWindowSize(ImVec2(320, 350), ImGuiCond_FirstUseEver);
        if (ImGui::Begin("Undo History", &showHistory) && Section("UNDO HISTORY", headingFont, true))
        {
            ImGui::BeginDisabled(busy || moving);
            const auto drawRow = [&link](const HistoryRow& entry) {
                const auto label = entry.label + "###History" + std::to_string(entry.index);
                if (ImGui::Selectable(label.c_str(), false, 0, ImVec2(-56, 0)))
                    link.Send(std::string(entry.redo ? "redo-to " : "undo-to ") + std::to_string(entry.index));
                ImGui::SameLine();
                ImGui::TextDisabled("%s", entry.author.c_str());
            };
            for (auto row = historyRows.rbegin(); row != historyRows.rend(); ++row)
                if (!row->redo) drawRow(*row);
            if (!historyRows.empty() && historyRows.back().redo)
            {
                ImGui::Separator();
                ImGui::PushStyleColor(ImGuiCol_Text, ImGui::GetStyleColorVec4(ImGuiCol_TextDisabled));
                for (auto row = historyRows.rbegin(); row != historyRows.rend() && row->redo; ++row)
                    drawRow(*row);
                ImGui::PopStyleColor();
            }
            ImGui::EndDisabled();
        }
        ImGui::End();
    }

    ImGui::SetNextWindowPos(ImVec2(0, display.y - footer));
    ImGui::SetNextWindowSize(ImVec2(display.x, footer));
    if (ImGui::Begin("Status", nullptr, FixedPanel | ImGuiWindowFlags_NoTitleBar
                     | ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoNav))
    {
        const auto min = ImGui::GetWindowPos();
        Paint(min, ImVec2(min.x + display.x, min.y + footer), Header);
        const bool errors = std::any_of(validationRows.begin(), validationRows.end(),
            [](const auto& finding) { return finding.error; });
        const auto issueColor = errors ? Error : issues ? Warning : Accent;
        ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(issueColor), "%s %zu",
                           issues ? icon::TriangleAlert : icon::Check, static_cast<size_t>(issues));
        ImGui::SameLine();
        ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(dirty ? Warning : Accent),
                           "%s %s", dirty ? icon::TriangleAlert : icon::Check, dirty ? "Unsaved" : "Saved");
        ImGui::SameLine();
        const std::string path(world);
        const auto map = path.substr(path.find_last_of("/\\") + 1);
        ImGui::Text("%s %s", icon::Globe, map.c_str());
        if (busy)
        {
            ImGui::SameLine();
            const auto seconds = std::chrono::duration_cast<std::chrono::seconds>(
                std::chrono::steady_clock::now() - buildingSince).count();
            ImGui::Text("%s Building... %lld s", icon::RefreshCw, static_cast<long long>(seconds));
        }
        if (!hiddenActors.empty())
        {
            ImGui::SameLine();
            ImGui::Text("| %zu hidden", hiddenActors.size());
        }
        if (surfaces && !surfaceStatus.empty())
        {
            ImGui::SameLine();
            ImGui::Text("| %s", surfaceStatus.c_str());
            ImGui::SetItemTooltip("%s", surfaceStatus.c_str());
        }
        if (!status.empty())
        {
            ImGui::SameLine();
            if (statusError && !moving)
                ImGui::PushStyleColor(ImGuiCol_Text, Error);
            ImGui::Text("| %s", status.c_str());
            if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", status.c_str());
            if (statusError && !moving)
                ImGui::PopStyleColor();
        }
    }
    ImGui::End();

    if (help)
    {
        ImGui::SetNextWindowPos(ImVec2(0, toolbar));
        ImGui::SetNextWindowSize(ImVec2(detailsWidth, display.y - toolbar - footer - browser));
        if (ImGui::Begin("Help", nullptr, FixedPanel | ImGuiWindowFlags_NoTitleBar)
            && Section("HELP", headingFont, true))
        {
            if (ThemeButton("Close help")) help = false;
            for (const auto& binding : controls::All)
            {
                ImGui::TextWrapped("%s", binding.action);
                ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(Accent), "%s", binding.shortcut);
                ImGui::Spacing();
            }
        }
        ImGui::End();
    }
}
