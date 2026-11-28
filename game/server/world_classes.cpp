#include "stub_macros.h"
#include "iltserver.h"
#include "iltcommon.h"
#include "ltobjectcreate.h"
#include <cstdio>
#include <vector>

namespace {
template<size_t Slots, size_t Length>
void CopyResourceList(char (&slots)[Slots][Length], const char* list)
{
    for (auto& slot : slots)
    {
        const char* separator = strchr(list, ';');
        const size_t length = separator ? size_t(separator - list) : strlen(list);
        const size_t copied = length < Length ? length : Length - 1;
        memcpy(slot, list, copied);
        slot[copied] = '\0';
        if (!separator)
            break;
        list = separator + 1;
    }
}
}

DEFINE_CLASSES()

namespace lithedit
{
BEGIN_CLASS(BaseClass)
END_CLASS_DEFAULT_NOPARENT(BaseClass, nullptr, nullptr)


BEGIN_CLASS(MainWorld)
END_CLASS_DEFAULT_FLAGS(MainWorld, BaseClass, nullptr, nullptr, CF_ALWAYSLOAD | CF_HIDDEN)

}

BaseClass::~BaseClass() = default;

uint32 MainWorld::EngineMessageFn(uint32 message, void* data, float source)
{
    return BaseClass::EngineMessageFn(message, data, source);
}

uint32 BaseClass::EngineMessageFn(uint32 message, void* data, float source)
{
    if (message == MID_PRECREATE && source == PRECREATE_WORLDFILE)
    {
        auto* object = static_cast<ObjectCreateStruct*>(data);
        GenericProp prop;
        if (g_pLTServer->GetPropGeneric("Name", &prop) == LT_OK)
            strncpy_s(object->m_Name, prop.m_String, _TRUNCATE);
        if (g_pLTServer->GetPropGeneric("Pos", &prop) == LT_OK)
            object->m_Pos = prop.m_Vec;
        if (g_pLTServer->GetPropGeneric("Rotation", &prop) == LT_OK)
            object->m_Rotation = prop.m_Rotation;
        const bool hasVisible = g_pLTServer->GetPropGeneric("Visible", &prop) == LT_OK;
        const bool visible = hasVisible && prop.m_Bool;
        if (visible)
            object->m_Flags |= FLAG_VISIBLE;
        if (g_pLTServer->GetPropGeneric("Solid", &prop) == LT_OK && prop.m_Bool)
            object->m_Flags |= FLAG_SOLID;
        if (g_pLTServer->GetPropGeneric("Filename", &prop) == LT_OK)
        {
            const char* extension = strrchr(prop.m_String, '.');
            if (extension && !_stricmp(extension, ".ltb"))
            {
                object->m_ObjectType = OT_MODEL;
                strncpy_s(object->m_Filename, prop.m_String, _TRUNCATE);
                const bool hidden = g_pLTServer->GetPropGeneric("Hidden", &prop) == LT_OK && prop.m_Bool;
                if (hidden)
                    object->m_Flags &= ~FLAG_VISIBLE;
                else if (!hasVisible)
                    object->m_Flags |= FLAG_VISIBLE;
                if (g_pLTServer->GetPropGeneric("Scale", &prop) == LT_OK)
                    object->m_Scale = prop.m_Vec;
                if (g_pLTServer->GetPropGeneric("Skin", &prop) == LT_OK)
                    CopyResourceList(object->m_SkinNames, prop.m_String);
                if (g_pLTServer->GetPropGeneric("RenderStyle", &prop) == LT_OK)
                    CopyResourceList(object->m_RenderStyleNames, prop.m_String);
            }
        }
    }
    return ILTBaseClass::EngineMessageFn(message, data, source);
}

namespace {
struct PendingSkyPointer
{
    char target[MAX_CS_FILENAME_LEN] = {};
    int32 index = 0;
    LTVector position, dims, inner;
};
std::vector<PendingSkyPointer> skyPointers;
}

void ReadSkyPointer()
{
    PendingSkyPointer pointer;
    pointer.position.Init();
    pointer.dims.Init();
    pointer.inner.Init();
    if (g_pLTServer->GetPropString("SkyObjectName", pointer.target, sizeof(pointer.target)) != LT_OK
        || !pointer.target[0] || g_pLTServer->GetPropLongInt("Index", &pointer.index) != LT_OK)
        return;
    g_pLTServer->GetPropVector("Pos", &pointer.position);
    g_pLTServer->GetPropVector("SkyDims", &pointer.dims);
    g_pLTServer->GetPropReal("InnerPercentX", &pointer.inner.x);
    g_pLTServer->GetPropReal("InnerPercentY", &pointer.inner.y);
    g_pLTServer->GetPropReal("InnerPercentZ", &pointer.inner.z);
    skyPointers.push_back(pointer);
}

void RegisterSkyPointers()
{
    for (const auto& pointer : skyPointers)
    {
        ObjArray<HOBJECT, 1> matches;
        g_pLTServer->FindNamedObjects(pointer.target, matches);
        if (matches.NumObjects() == 0 || pointer.index < 0 || pointer.index >= MAX_SKYOBJECTS)
        {
            fprintf(stderr, "lithedit: sky target unavailable %s index=%d\n", pointer.target, pointer.index);
            continue;
        }

        HOBJECT target = matches.GetObject(0);
        if (g_pLTServer->AddObjectToSky(target, pointer.index) != LT_OK)
        {
            fprintf(stderr, "lithedit: sky registration failed %s index=%d\n", pointer.target, pointer.index);
            continue;
        }
        g_pLTServer->Common()->SetObjectFlags(target, OFT_Flags, FLAG_FORCEOPTIMIZEOBJECT, FLAG_FORCEOPTIMIZEOBJECT);
        g_pLTServer->Common()->SetObjectFlags(target, OFT_Flags2, FLAG2_SKYOBJECT, FLAG2_SKYOBJECT);
        if (pointer.dims.x > 0 && pointer.dims.y > 0 && pointer.dims.z > 0)
        {
            const LTVector view(pointer.dims.x * pointer.inner.x, pointer.dims.y * pointer.inner.y,
                pointer.dims.z * pointer.inner.z);
            SkyDef def;
            def.m_Min = pointer.position - pointer.dims;
            def.m_Max = pointer.position + pointer.dims;
            def.m_ViewMin = pointer.position - view;
            def.m_ViewMax = pointer.position + view;
            g_pLTServer->SetSkyDef(&def);
        }
        fprintf(stderr, "lithedit: sky registered %s index=%d\n", pointer.target, pointer.index);
    }
    skyPointers.clear();
}