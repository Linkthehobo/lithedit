#include "editor_ui.h"
#include "editor_link.h"
#include "editor_ui_shared.h"
#include "iltclient.h"
#include "ilttexinterface.h"
#include <algorithm>
#include <iomanip>
#include <sstream>
#include <d3d9.h>
#include <d3dx9tex.h>

using namespace editor_ui_detail;

void EditorUi::BeginTextureList()
{
    ClearThumbnails();
    textureRows.clear();
    folders = {"All folders"};
    textureFolderCounts = {0};
    folderIndices.clear();
    textureFolder = 0;
    textureFilterChanged = true;
}

void EditorUi::AddTexture(std::string path)
{
    const auto slash = path.find_last_of('\\');
    const auto folder = path.substr(0, slash);
    auto [item, added] = folderIndices.try_emplace(folder, folders.size());
    if (added)
    {
        folders.push_back(folder);
        textureFolderCounts.push_back(0);
    }
    ++textureFolderCounts[item->second];
    auto name = path.substr(slash == std::string::npos ? 0 : slash + 1);
    textureRows.push_back({std::move(path), name, LowerAscii(name), item->second});
}

size_t EditorUi::EndTextureList()
{
    textureListRequested = true;
    textureFilterChanged = true;
    return textureRows.size();
}

void EditorUi::FilterTextures()
{
    const auto needle = LowerAscii(textureSearch.data());
    visibleTextures.clear();
    for (size_t i = 0; i < textureRows.size(); ++i)
    {
        const auto& row = textureRows[i];
        if ((!textureFolder || row.folder == textureFolder)
            && row.searchName.find(needle) != std::string::npos)
            visibleTextures.push_back(i);
    }
    textureFilterChanged = false;
}

void EditorUi::ClearThumbnails()
{
    for (auto& item : thumbnails)
        if (item.second.image) item.second.image->Release();
    thumbnails.clear();
}

const EditorUi::Thumbnail* EditorUi::GetThumbnail(size_t index)
{
    constexpr size_t CacheLimit = 96;
    const int frame = ImGui::GetFrameCount();
    if (auto item = thumbnails.find(index); item != thumbnails.end())
    {
        item->second.lastFrame = frame;
        return &item->second;
    }
    if (!textureDevice || thumbnailBudget == 0) return nullptr;
    if (thumbnails.size() == CacheLimit)
    {
        const auto oldest = std::min_element(thumbnails.begin(), thumbnails.end(),
            [](const auto& a, const auto& b) { return a.second.lastFrame < b.second.lastFrame; });
        // ImGui still holds references to images submitted in this frame.
        if (oldest->second.lastFrame == frame) return nullptr;
        if (oldest->second.image) oldest->second.image->Release();
        thumbnails.erase(oldest);
    }
    --thumbnailBudget;
    auto& thumb = thumbnails[index];
    thumb.lastFrame = frame;
    LoadThumbnail(thumb, textureRows[index].path);
    return &thumb;
}

EditorTexture EditorUi::LoadTexture(ILTClient& client, const std::string& path, const char** failure)
{
    auto name = LowerAscii(path);
    std::replace(name.begin(), name.end(), '/', '\\');
    // Jupiter can retain a stale file identifier after a failed decode.
    if (failedTextureLoads.count(name))
    {
        if (failure) *failure = "DTX load failed earlier in this session";
        return {};
    }
    LTRESULT result;
    auto texture = AcquireEditorTexture(*client.GetTexInterface(), name.c_str(), static_cast<LTRESULT>(LT_OK), result);
    if (texture.handle) return texture;
    failedTextureLoads.insert(std::move(name));
    if (failure)
        *failure = result == LT_MISSINGFILE ? "Resource unavailable in viewer" : "DTX load failed";
    return {};
}

void EditorUi::LoadThumbnail(Thumbnail& thumb, const std::string& path)
{
    auto* textures = textureClient->GetTexInterface();
    auto texture = LoadTexture(*textureClient, path, &thumb.failure);
    if (!texture.handle) return;

    const uint8* pixels = nullptr;
    uint32 pitch = 0, width = 0, height = 0;
    ETextureType type = TEXTURETYPE_INVALID;
    // Jupiter's concrete implementation returns pitch before the dimensions.
    if (textures->GetTextureData(texture.handle, pixels, pitch, width, height, type) == LT_OK)
    {
        thumb.width = width;
        thumb.height = height;
        D3DFORMAT format = D3DFMT_UNKNOWN;
        switch (type)
        {
            case TEXTURETYPE_ARGB8888: format = D3DFMT_A8R8G8B8; break;
            case TEXTURETYPE_ARGB4444: format = D3DFMT_A4R4G4B4; break;
            case TEXTURETYPE_ARGB1555: format = D3DFMT_A1R5G5B5; break;
            case TEXTURETYPE_RGB565: format = D3DFMT_R5G6B5; break;
            case TEXTURETYPE_DXT1: format = D3DFMT_DXT1; pitch = ((width + 3) / 4) * 8; break;
            case TEXTURETYPE_DXT3: format = D3DFMT_DXT3; pitch = ((width + 3) / 4) * 16; break;
            case TEXTURETYPE_DXT5: format = D3DFMT_DXT5; pitch = ((width + 3) / 4) * 16; break;
            default: break;
        }
        constexpr unsigned Side = 64;
        const auto longest = (std::max)(width, height);
        if (format != D3DFMT_UNKNOWN && pixels && width && height && width <= 8192 && height <= 8192
            && SUCCEEDED(textureDevice->CreateTexture((std::max)(1u, width * Side / longest),
                (std::max)(1u, height * Side / longest), 1, 0, D3DFMT_A8R8G8B8,
                D3DPOOL_MANAGED, &thumb.image, nullptr)))
        {
            IDirect3DSurface9* surface = nullptr;
            HRESULT result = thumb.image->GetSurfaceLevel(0, &surface);
            if (SUCCEEDED(result))
            {
                const RECT rect = {0, 0, static_cast<LONG>(width), static_cast<LONG>(height)};
                result = D3DXLoadSurfaceFromMemory(surface, nullptr, nullptr, pixels, format,
                                                   pitch, nullptr, &rect, D3DX_FILTER_LINEAR, 0);
                surface->Release();
            }
            if (FAILED(result))
            {
                thumb.image->Release();
                thumb.image = nullptr;
            }
        }
    }
    if (!thumb.image) thumb.failure = "DTX pixel data could not be converted";
    texture.Release(*textures);
}

void EditorUi::ReceiveReplacePreview(int count, const std::string& arguments)
{
    if (replacePreview == arguments)
        replaceCount = count;
}

void EditorUi::DrawTextures(EditorLink& link, bool busy)
{
    if (!textureListRequested && !busy)
    {
        textureListRequested = true;
        link.Send("list-textures");
    }
    ImGui::PushStyleColor(ImGuiCol_ChildBg, Well);
    if (ImGui::BeginChild("TextureFolders", ImVec2(ImGui::GetFontSize() * 12, 0), ImGuiChildFlags_Borders))
    {
        ImGui::SetNextItemOpen(true, ImGuiCond_Once);
        if (!folders.empty() && ImGui::TreeNode((std::string(icon::Folder) + " Folders").c_str()))
        {
            ImGuiListClipper clipper;
            clipper.Begin(static_cast<int>(folders.size()));
            while (clipper.Step())
                for (int i = clipper.DisplayStart; i < clipper.DisplayEnd; ++i)
                {
                    ImGui::PushID(i);
                    if (FolderRow(folders[i].c_str(), i == 0 ? textureRows.size() : textureFolderCounts[i],
                                  textureFolder == size_t(i)))
                    {
                        textureFolder = i;
                        textureFilterChanged = true;
                    }
                    ImGui::PopID();
                }
            ImGui::TreePop();
        }
    }
    ImGui::EndChild();
    ImGui::PopStyleColor();
    ImGui::SameLine();
    if (!ImGui::BeginChild("TextureEntries"))
    {
        ImGui::EndChild();
        return;
    }
    ImGui::SetNextItemWidth(140);
    if (ImGui::InputTextWithHint("##TextureSearch", "Search textures", textureSearch.data(), textureSearch.size()))
        textureFilterChanged = true;
    if (textureFilterChanged) FilterTextures();
    ImGui::SameLine();
    ImGui::Text("%zu of %zu", visibleTextures.size(), textureRows.size());

    ImGui::BeginDisabled(busy || faceTexture.empty());
    if (ThemeButton("Eyedropper"))
    {
        const auto needle = LowerAscii(faceTexture);
        const auto item = std::find_if(textureRows.begin(), textureRows.end(),
            [&](const auto& row) { return LowerAscii(row.path) == needle; });
        if (item != textureRows.end())
        {
            selectedTexture = item->path;
            revealTexture = true;
            textureFolder = item->folder;
            textureSearch.fill(0);
            FilterTextures();
        }
    }
    ImGui::EndDisabled();
    ImGui::SameLine();
    const bool canApply = !busy && !selectedBrush.empty() && selectedBrush != "none" && (!faceMode || !faceTexture.empty());
    const auto apply = [&] {
        std::ostringstream command;
        command << "set-texture " << (faceMode ? "face " : "brush ") << std::quoted(selectedTexture);
        link.Send(command.str());
    };
    ImGui::BeginDisabled(!canApply || selectedTexture.empty());
    if (ThemeButton("Apply")) apply();
    ImGui::EndDisabled();
    ImGui::SameLine();
    ImGui::TextUnformatted(selectedTexture.c_str());

    if (ThemeButton("Replace texture..."))
    {
        replaceCount = -1;
        replacePreview.clear();
        ImGui::OpenPopup("Replace texture");
    }
    if (ImGui::BeginPopupModal("Replace texture", nullptr, ImGuiWindowFlags_AlwaysAutoResize))
    {
        ImGui::InputText("From", replaceFrom.data(), replaceFrom.size());
        ImGui::InputText("To", replaceTo.data(), replaceTo.size());
        ImGui::Checkbox("Whole map", &replaceWholeMap);
        if (!replaceWholeMap) ImGui::TextUnformatted("Scope: selection");
        std::ostringstream arguments;
        arguments << (replaceWholeMap ? "map " : "selection ")
                  << std::quoted(replaceFrom.data()) << ' ' << std::quoted(replaceTo.data());
        const auto args = arguments.str();
        ImGui::BeginDisabled(busy || !replaceFrom[0] || !replaceTo[0]);
        if (ThemeButton("Count faces"))
        {
            replaceCount = -1;
            replacePreview = args;
            link.Send("count-replace-texture " + args);
        }
        ImGui::EndDisabled();
        const bool counted = replacePreview == args && replaceCount >= 0;
        if (counted) ImGui::Text("%d faces", replaceCount);
        ImGui::BeginDisabled(busy || !counted || replaceCount == 0);
        if (ThemeButton("Replace"))
        {
            link.Send("replace-texture " + args);
            ImGui::CloseCurrentPopup();
        }
        ImGui::EndDisabled();
        ImGui::SameLine();
        if (ThemeButton("Cancel")) ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }

    constexpr float CellWidth = 100, PictureSide = 64;
    const float RowHeight = PictureSide + ImGui::GetTextLineHeightWithSpacing() + 10;
    thumbnailBudget = 2;
    if (ImGui::BeginChild("TextureGrid"))
    {
        const int columns = (std::max)(1, int(ImGui::GetContentRegionAvail().x / CellWidth));
        if (revealTexture)
        {
            const auto item = std::find_if(visibleTextures.begin(), visibleTextures.end(),
                [&](size_t index) { return textureRows[index].path == selectedTexture; });
            if (item != visibleTextures.end())
                ImGui::SetScrollY(float((item - visibleTextures.begin()) / columns) * RowHeight);
            revealTexture = false;
        }
        ImGuiListClipper clipper;
        clipper.Begin((static_cast<int>(visibleTextures.size()) + columns - 1) / columns, RowHeight);
        while (clipper.Step())
            for (int row = clipper.DisplayStart; row < clipper.DisplayEnd; ++row)
            {
                const auto start = ImGui::GetCursorScreenPos();
                for (int column = 0; column < columns; ++column)
                {
                    const size_t offset = size_t(row) * columns + column;
                    if (offset >= visibleTextures.size()) break;
                    const auto index = visibleTextures[offset];
                    const auto& texture = textureRows[index];
                    const auto* thumb = GetThumbnail(index);
                    ImGui::PushID(static_cast<int>(index));
                    ImGui::SetCursorScreenPos(ImVec2(start.x + column * CellWidth, start.y));
                    if (ImGui::Selectable("##Texture", texture.path == selectedTexture,
                        ImGuiSelectableFlags_AllowDoubleClick, ImVec2(CellWidth - 6, RowHeight - 5)))
                    {
                        selectedTexture = texture.path;
                        if (canApply && ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left)) apply();
                    }
                    const auto min = ImGui::GetItemRectMin();
                    auto* draw = ImGui::GetWindowDrawList();
                    const ImVec2 picture(min.x + (ImGui::GetItemRectSize().x - PictureSide) / 2, min.y + 3);
                    TileFrame(picture, PictureSide, texture.path == selectedTexture);
                    if (thumb && thumb->image)
                    {
                        const float scale = PictureSide / (std::max)(thumb->width, thumb->height);
                        const float w = thumb->width * scale, h = thumb->height * scale;
                        const ImVec2 corner(picture.x + (PictureSide - w) / 2, picture.y + (PictureSide - h) / 2);
                        draw->AddImage(reinterpret_cast<ImTextureID>(thumb->image), corner,
                                       ImVec2(corner.x + w, corner.y + h));
                    }
                    else
                        draw->AddText(ImGui::GetFont(), ImGui::GetFontSize() * 2,
                            ImVec2(picture.x + 16, picture.y + 16), ImGui::GetColorU32(Accent), icon::Image);
                    draw->PushClipRect(min, ImGui::GetItemRectMax(), true);
                    ImGui::PushFont(headingFont);
                    draw->AddText(ImVec2(min.x + 5, picture.y + PictureSide + 2),
                                  ImGui::GetColorU32(Value), texture.name.c_str());
                    ImGui::PopFont();
                    draw->PopClipRect();
                    if (ImGui::IsItemHovered() && ImGui::BeginTooltip())
                    {
                        ImGui::TextUnformatted(texture.path.c_str());
                        if (thumb && thumb->width) ImGui::Text("%u x %u", thumb->width, thumb->height);
                        if (thumb && thumb->failure) ImGui::TextUnformatted(thumb->failure);
                        ImGui::EndTooltip();
                    }
                    ImGui::PopID();
                }
                ImGui::SetCursorScreenPos(ImVec2(start.x, start.y + RowHeight - ImGui::GetStyle().ItemSpacing.y));
                ImGui::Dummy(ImVec2(1, 0));
            }
    }
    ImGui::EndChild();
    ImGui::EndChild();
}
