#include "iservershell.h"
#include "iltserver.h"
#include "ltobjectcreate.h"
#include "stub_macros.h"
#include "iltcommon.h"
#include "iltmessage.h"
#include "../marker_message.h"
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <cmath>
#include <vector>
#include <unordered_map>
#include "collision_probe.inc"
#include "live_transform_identity.h"

namespace {
void SendGameplayMarkers(HCLIENT client)
{
    struct Marker { LTVector position; uint8 kind; };
    HCLASS classes[std::size(MarkerClasses)] = {};
    for (uint8 kind = 0; kind < std::size(classes); ++kind)
        classes[kind] = g_pLTServer->GetClass(MarkerClasses[kind]);

    std::vector<Marker> markers;
    for (const auto next : {g_pLTServer->GetNextObject, g_pLTServer->GetNextInactiveObject})
    {
        for (HOBJECT object = next(nullptr); object; object = next(object))
        {
            uint32 type = OT_NORMAL;
            if (g_pLTServer->Common()->GetObjectType(object, &type) != LT_OK || type != OT_NORMAL)
                continue;
            const HCLASS objectClass = g_pLTServer->GetObjectClass(object);
            for (uint8 kind = 0; kind < std::size(classes); ++kind)
            {
                if (!classes[kind] || objectClass != classes[kind])
                    continue;
                Marker marker = {};
                marker.kind = kind;
                if (g_pLTServer->GetObjectPos(object, &marker.position) == LT_OK)
                    markers.push_back(marker);
                break;
            }
        }
    }

    // Keep each packet small even on worlds with many spawns.
    constexpr size_t maxBatch = 64;
    for (size_t start = 0; start < markers.size(); start += maxBatch)
    {
        ILTMessage_Write* raw = nullptr;
        if (g_pLTServer->Common()->CreateMessage(raw) != LT_OK)
            return;
        CLTMsgRef_Write message(raw);
        const auto count = static_cast<uint8>((std::min)(maxBatch, markers.size() - start));
        message->Writeuint8(MarkerMessage);
        message->Writeuint8(count);
        for (size_t i = start; i < start + count; ++i)
        {
            message->WriteLTVector(markers[i].position);
            message->Writeuint8(markers[i].kind);
        }
        CLTMsgRef_Read read(message->Read());
        if (g_pLTServer->SendToClient(read, client, MESSAGE_GUARANTEED) != LT_OK)
        {
            fprintf(stderr, "lithedit: could not send gameplay markers\n");
            return;
        }
    }
    fprintf(stderr, "lithedit: gameplay markers sent=%zu\n", markers.size());
}
}

SETUP_SERVERSHELL()

// StartGame on the local client drives both server and client world loading.
class LitheditServerShell : public IServerShellStub
{
public:
    declare_interface(LitheditServerShell);
    void OnMessage(HCLIENT client, ILTMessage_Read* request) override
    {
        if (!client || !(g_pLTServer->GetClientInfoFlags(client) & CIF_LOCAL)) return;
        const auto type = request->Readuint8();
        if (type == ObjectPlacementMessage)
        {
            PlacePreview(client, request);
            return;
        }
        if (type != ObjectTransformMessage) return;
        const uint32 id = request->Readuint32();
        char className[256]{}, name[256]{};
        request->ReadString(className, sizeof(className));
        request->ReadString(name, sizeof(name));
        const LTVector previous = request->ReadLTVector();
        const bool rotate = request->Readuint8() != 0;
        const LTVector target = request->ReadLTVector();
        LiveTransformMatch<HOBJECT> matches;
        const HCLASS objectClass = g_pLTServer->GetClass(className);
        if (transformIdentity.Enabled(id) && objectClass && std::isfinite(previous.MagSqr()) && std::isfinite(target.MagSqr()))
        {
            for (const auto next : {g_pLTServer->GetNextObject, g_pLTServer->GetNextInactiveObject})
            {
                for (HOBJECT object = next(nullptr); object; object = next(object))
                {
                    if (g_pLTServer->GetObjectClass(object) != objectClass) continue;
                    char objectName[256]{};
                    LTVector position;
                    if (g_pLTServer->GetObjectName(object, objectName, sizeof(objectName)) != LT_OK
                        || std::strcmp(name, objectName) != 0
                        || g_pLTServer->GetObjectPos(object, &position) != LT_OK)
                        continue;
                    const float distanceSquared = (position - previous).MagSqr();
                    if (!std::isfinite(distanceSquared) || distanceSquared > 0.0001f)
                        continue;
                    matches.Observe(object);
                }
            }
        }
        LTVector position(0, 0, 0);
        bool applied = false;
        if (const auto match = matches.Unique())
        {
            if (rotate)
            {
                LTRotation rotation;
                g_pLTServer->Common()->SetupEuler(rotation, target.x, target.y, target.z);
                applied = g_pLTServer->SetObjectRotation(match, &rotation) == LT_OK;
            }
            else
                applied = g_pLTServer->TeleportObject(match, &target) == LT_OK;
            applied = applied && g_pLTServer->GetObjectPos(match, &position) == LT_OK
                && (rotate || (position - target).MagSqr() <= 0.0001f);
        }
        if (!applied) transformIdentity.Reject(id);
        ILTMessage_Write* raw = nullptr;
        if (g_pLTServer->Common()->CreateMessage(raw) != LT_OK) return;
        CLTMsgRef_Write reply(raw);
        reply->Writeuint8(ObjectTransformMessage);
        reply->Writeuint32(id);
        reply->Writeuint8(applied ? 1 : 0);
        reply->WriteLTVector(position);
        CLTMsgRef_Read response(reply->Read());
        g_pLTServer->SendToClient(response, client, MESSAGE_GUARANTEED);
    }

    ILTBaseClass* OnClientEnterWorld(HCLIENT client) override
    {
        placedPreviews.clear();
        transformIdentity.Reset();
        LogStubObjects();
        RegisterSkyPointers();
        RunCollisionProbe();
        SendGameplayMarkers(client);
        ObjectCreateStruct object;
        object.Clear();
        object.m_Flags |= FLAG_FORCECLIENTUPDATE;
        const HCLASS startClass = g_pLTServer->GetClass("GameStartPoint");
        for (HOBJECT start = g_pLTServer->GetNextObject(nullptr); start;
             start = g_pLTServer->GetNextObject(start))
        {
            if (g_pLTServer->GetObjectClass(start) == startClass)
            {
                g_pLTServer->GetObjectPos(start, &object.m_Pos);
                break;
            }
        }
        return g_pLTServer->CreateObject(g_pLTServer->GetClass("BaseClass"), &object);
    }

private:
    std::unordered_map<uint32, HOBJECT> placedPreviews;
    LiveTransformIdentity transformIdentity;

    void PlacePreview(HCLIENT client, ILTMessage_Read* request)
    {
        const uint32 id = request->Readuint32();
        if (!request->Readuint8())
        {
            const auto found = placedPreviews.find(id);
            if (found != placedPreviews.end())
            {
                g_pLTServer->RemoveObject(found->second);
                placedPreviews.erase(found);
            }
            return;
        }
        if (placedPreviews.count(id)) return;
        ObjectCreateStruct create;
        create.Clear();
        request->ReadString(create.m_Name, sizeof(create.m_Name));
        create.m_Pos = request->ReadLTVector();
        const LTVector rotation = request->ReadLTVector();
        const HCLASS objectClass = g_pLTServer->GetClass("GameStartPoint");
        if (!objectClass || !create.m_Name[0] || !std::isfinite(create.m_Pos.MagSqr())
            || !std::isfinite(rotation.MagSqr())) return;
        g_pLTServer->Common()->SetupEuler(create.m_Rotation, rotation.x, rotation.y, rotation.z);
        const auto object = g_pLTServer->CreateObject(objectClass, &create);
        if (!object || !object->m_hObject) return;
        placedPreviews.emplace(id, object->m_hObject);
        ILTMessage_Write* raw = nullptr;
        if (g_pLTServer->Common()->CreateMessage(raw) != LT_OK) return;
        CLTMsgRef_Write reply(raw);
        reply->Writeuint8(ObjectPlacementMessage);
        reply->Writeuint8(1);
        reply->Writeuint32(id);
        CLTMsgRef_Read response(reply->Read());
        g_pLTServer->SendToClient(response, client, MESSAGE_GUARANTEED);
    }
};
define_interface(LitheditServerShell, IServerShell);
