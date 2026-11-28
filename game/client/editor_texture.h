#pragma once

class SharedTexture;

struct EditorTexture
{
    SharedTexture* handle = nullptr;
    bool created = false;

    template<class TextureApi>
    void Release(TextureApi& textures)
    {
        // World and linked textures can be live with an API refcount of zero.
        if (created) textures.ReleaseTextureHandle(handle);
        *this = {};
    }
};

template<class TextureApi, class Result>
EditorTexture AcquireEditorTexture(TextureApi& textures, const char* name, Result success, Result& result)
{
    SharedTexture* handle = nullptr;
    result = textures.FindTextureFromName(handle, name);
    if (result == success && handle)
        return {handle, false};

    result = textures.CreateTextureFromName(handle, name);
    if (result == success && handle)
        return {handle, true};
    return {};
}
