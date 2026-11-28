#include "../game/client/editor_texture.h"

#include <cassert>
#include <cstring>

class SharedTexture
{
public:
    int references = 0;
    bool freed = false;
};

struct TextureApi
{
    SharedTexture world;
    SharedTexture editor;
    int releases = 0;

    int FindTextureFromName(SharedTexture*& handle, const char* name)
    {
        handle = std::strcmp(name, "world") == 0 ? &world : nullptr;
        return handle ? 0 : 1;
    }

    int CreateTextureFromName(SharedTexture*& handle, const char* name)
    {
        handle = &editor;
        if (std::strcmp(name, "broken") == 0) return 1;
        ++handle->references;
        return 0;
    }

    void ReleaseTextureHandle(SharedTexture* handle)
    {
        ++releases;
        if (--handle->references == 0) handle->freed = true;
    }
};

int main()
{
    TextureApi textures;
    int result;
    auto preview = AcquireEditorTexture(textures, "world", 0, result);
    for (int i = 0; i < 128; ++i)
    {
        auto thumbnail = AcquireEditorTexture(textures, "world", 0, result);
        assert(thumbnail.handle == &textures.world);
        thumbnail.Release(textures);
    }
    assert(preview.handle == &textures.world);
    preview.Release(textures);
    assert(textures.world.references == 0 && !textures.world.freed && textures.releases == 0);

    auto created = AcquireEditorTexture(textures, "editor", 0, result);
    assert(created.handle == &textures.editor && textures.editor.references == 1);
    created.Release(textures);
    created.Release(textures);
    assert(textures.editor.freed && textures.releases == 1);

    auto broken = AcquireEditorTexture(textures, "broken", 0, result);
    assert(!broken.handle && result == 1);
    broken.Release(textures);
    assert(textures.releases == 1);
}
