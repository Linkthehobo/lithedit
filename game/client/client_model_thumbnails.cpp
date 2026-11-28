#include "client_shell.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <sstream>

// Content Browser pictures: each model is drawn once into the screen's top-left
// corner before the frame's full clear, copied into a small texture, and kept.

void LitheditClientShell::RequestThumbnails()
{
    if (ui.seasonPending) return;
    constexpr int MaxInFlight = 4;
    while (thumbsInFlight < MaxInFlight && !ui.thumbWanted.empty())
    {
        const auto slot = ui.thumbWanted.back();
        ui.thumbWanted.pop_back();
        if (ui.modelThumbs.count(slot)) continue;
        ui.modelThumbs[slot];  // Requested; filled in when the reply is drawn.
        link.Send("placement-model " + std::to_string(slot));
        ++thumbsInFlight;
    }
}

void LitheditClientShell::QueueThumbnail(std::istringstream& line)
{
    thumbsInFlight = (std::max)(0, thumbsInFlight - 1);
    PendingThumb thumb;
    std::string mesh;
    if (!(line >> thumb.slot >> mesh)) return;
    thumb.file = DecodeObjectToken(mesh).value_or("");
    ReadModelSkins(line, thumb.skins, thumb.styles);
    thumbQueue.push_back(std::move(thumb));
}

namespace
{
// Copies the top-left Side x Side pixels of the current render target into a new texture.
IDirect3DTexture9* CopyCorner(IDirect3DDevice9& device, unsigned side, const char*& step,
                             HRESULT& result, D3DSURFACE_DESC& desc)
{
    IDirect3DSurface9 *screen = nullptr, *corner = nullptr, *readable = nullptr;
    IDirect3DTexture9* image = nullptr;
    const auto check = [&](const char* operation, HRESULT code) {
        if (SUCCEEDED(code)) return true;
        if (!step)
        {
            step = operation;
            result = code;
        }
        return false;
    };
    const auto supportedTarget = [&] {
        if (desc.Format != D3DFMT_X8R8G8B8 && desc.Format != D3DFMT_A8R8G8B8)
            return check("CopyCorner unsupported render-target format", D3DERR_INVALIDCALL);
        if (desc.Width < side || desc.Height < side)
            return check("CopyCorner render target too small", D3DERR_INVALIDCALL);
        return true;
    };
    const RECT area{0, 0, static_cast<LONG>(side), static_cast<LONG>(side)};
    D3DLOCKED_RECT from{}, to{};
    if (check("CopyCorner GetRenderTarget", device.GetRenderTarget(0, &screen))
        && check("CopyCorner GetDesc", screen->GetDesc(&desc))
        && supportedTarget()
        && check("CopyCorner CreateRenderTarget",
                 device.CreateRenderTarget(side, side, desc.Format, D3DMULTISAMPLE_NONE, 0, FALSE, &corner, nullptr))
        && check("CopyCorner CreateOffscreenPlainSurface",
                 device.CreateOffscreenPlainSurface(side, side, desc.Format, D3DPOOL_SYSTEMMEM, &readable, nullptr))
        && check("CopyCorner StretchRect", device.StretchRect(screen, &area, corner, nullptr, D3DTEXF_NONE))
        && check("CopyCorner GetRenderTargetData", device.GetRenderTargetData(corner, readable))
        && check("CopyCorner CreateTexture",
                 device.CreateTexture(side, side, 1, 0, D3DFMT_A8R8G8B8, D3DPOOL_MANAGED, &image, nullptr))
        && check("CopyCorner LockRect (readback)", readable->LockRect(&from, nullptr, D3DLOCK_READONLY)))
    {
        if (check("CopyCorner LockRect (texture)", image->LockRect(0, &to, nullptr, 0)))
        {
            for (unsigned y = 0; y < side; ++y)
            {
                const auto* source = reinterpret_cast<const uint32_t*>(static_cast<const char*>(from.pBits) + y * from.Pitch);
                auto* target = reinterpret_cast<uint32_t*>(static_cast<char*>(to.pBits) + y * to.Pitch);
                for (unsigned x = 0; x < side; ++x) target[x] = source[x] | 0xFF000000u;
            }
            check("CopyCorner UnlockRect (texture)", image->UnlockRect(0));
        }
        check("CopyCorner UnlockRect (readback)", readable->UnlockRect());
    }
    for (auto* surface : {screen, corner, readable})
        if (surface) surface->Release();
    if (step && image)
    {
        image->Release();
        image = nullptr;
    }
    return image;
}
}

void LitheditClientShell::RenderThumbnail()
{
    if (thumbQueue.empty()) return;
    auto* device = ui.Device();
    if (!device) return;
    auto thumb = std::move(thumbQueue.front());
    thumbQueue.erase(thumbQueue.begin());
    auto& entry = ui.modelThumbs[thumb.slot];
    if (entry.done) return;
    const auto failed = [&](const char* step, const char* codeName = nullptr, unsigned long code = 0,
                            const D3DSURFACE_DESC* desc = nullptr) {
        if (loggedThumbnailFailures.insert(thumb.slot).second)
        {
            if (desc)
                fprintf(stderr, "lithedit: thumbnail slot %u failed at %s (HRESULT=0x%08lX, D3DFORMAT=%u, size=%ux%u)\n",
                        thumb.slot, step, code, static_cast<unsigned>(desc->Format), desc->Width, desc->Height);
            else if (codeName)
                fprintf(stderr, "lithedit: thumbnail slot %u failed at %s (%s=0x%08lX)\n",
                        thumb.slot, step, codeName, code);
            else
                fprintf(stderr, "lithedit: thumbnail slot %u failed at %s\n", thumb.slot, step);
        }
        constexpr unsigned MaxAttempts = 3;
        entry.done = ++thumb.failures >= MaxAttempts;
        if (!entry.done) thumbQueue.push_back(std::move(thumb));
    };

    if (!thumbCamera)
    {
        ObjectCreateStruct create;
        create.Clear();
        create.m_ObjectType = OT_CAMERA;
        thumbCamera = g_pLTClient->CreateObject(&create);
        if (!thumbCamera)
        {
            failed("CreateObject (camera)");
            return;
        }
    }
    const LTRotation none;
    const LTVector origin(0, 0, 0), unit(1, 1, 1);
    auto model = CreatePreviewModel(thumb.file, thumb.skins, thumb.styles, origin, none, unit,
                                    FLAG_VISIBLE | FLAG_NOLIGHT);
    if (!model)
    {
        failed("CreatePreviewModel");
        return;
    }

    // Frame the model's box from slightly above and to the front-left.
    LTVector dims;
    if (g_pLTClient->Common()->GetModelAnimUserDims(model, &dims, g_pLTClient->GetModelAnimation(model)) != LT_OK
        || dims.MagSqr() < 1.0f)
        dims = LTVector(32, 32, 32);
    constexpr float Fov = 0.7f;
    const float distance = dims.Mag() / std::sin(Fov / 2) * 1.05f;
    const LTRotation view(0.35f, 3.14159265f * 0.8f, 0);
    const LTVector at = origin - view.Forward() * distance;
    g_pLTClient->SetObjectPosAndRotation(thumbCamera, &at, &view);
    g_pLTClient->SetCameraFOV(thumbCamera, Fov, Fov);
    const int side = static_cast<int>(EditorUi::ThumbSide);
    g_pLTClient->SetCameraRect(thumbCamera, false, 0, 0, side, side);

    LTRect corner(0, 0, side, side);
    LTRGB background{48, 40, 36, 255};
    g_pLTClient->ClearScreen(&corner, CLEARSCREEN_SCREEN | CLEARSCREEN_RENDER, &background);
    const auto started = g_pLTClient->Start3D();
    LTRESULT rendered = LT_OK;
    if (started == LT_OK)
    {
        rendered = g_pLTClient->RenderObjects(thumbCamera, &model, 1, 0);
        g_pLTClient->End3D(0);
    }
    g_pLTClient->RemoveObject(model);
    if (started != LT_OK)
        failed("Start3D", "LTRESULT", static_cast<unsigned long>(started));
    else if (rendered != LT_OK)
        failed("RenderObjects", "LTRESULT", static_cast<unsigned long>(rendered));
    else
    {
        const char* step = nullptr;
        HRESULT result = S_OK;
        D3DSURFACE_DESC desc{};
        entry.image = CopyCorner(*device, EditorUi::ThumbSide, step, result, desc);
        if (entry.image) entry.done = true;
        else failed(step, "HRESULT", static_cast<unsigned long>(result), &desc);
    }
}
