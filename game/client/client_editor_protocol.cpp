#include "client_shell.h"
#include <cmath>

std::ostringstream LitheditClientShell::ProtocolLine()
{
    std::ostringstream line;
    line.imbue(std::locale::classic());
    line << std::setprecision(std::numeric_limits<float>::max_digits10);
    return line;
}

void LitheditClientShell::RequestEditorCatalogs()
{
    link.Send("list-brushes");
    link.Send("list-objects");
}

void LitheditClientShell::ObjectStatus(const std::string& text)
{
    status = text;
    ui.statusError = false;
    statusUntil = std::chrono::steady_clock::now() + std::chrono::seconds(4);
}

std::optional<std::string> LitheditClientShell::DecodeObjectToken(const std::string& token, size_t limit)
{
    if (token == "-") return std::string{};
    if (token.size() % 2 || token.size() > limit) return std::nullopt;
    std::string value;
    for (size_t index = 0; index < token.size(); index += 2)
    {
        const auto part = token.substr(index, 2);
        if (part.find_first_not_of("0123456789abcdef") != std::string::npos || part == "00")
            return std::nullopt;
        value.push_back(static_cast<char>(std::stoi(part, nullptr, 16)));
    }
    return value;
}

void LitheditClientShell::ClearActorModels()
{
    ClearActorCopies();
    for (auto* rows : {&editorActors, &previousActors})
        for (auto& actor : *rows)
            if (actor.model)
            {
                g_pLTClient->RemoveObject(actor.model);
                actor.model = nullptr;
            }
    previousActors.clear();
}

void LitheditClientShell::LoadActorModels()
{
    ClearActorCopies();
    constexpr size_t maxModels = 2048;
    size_t loadedModels = 0, failed = 0;
    std::string examples;
    std::unordered_map<uint32, EditorActor*> previous;
    for (auto& actor : previousActors)
        if (actor.model) previous.emplace(actor.id, &actor);
    for (auto& actor : editorActors)
    {
        if (!actor.wantsModel || !actor.position) continue;
        const auto old = previous.find(actor.id);
        if (old != previous.end() && old->second->mesh == actor.mesh
            && old->second->skins == actor.skins && old->second->styles == actor.styles
            && loadedModels < maxModels)
        {
            actor.model = old->second->model;
            actor.bounds = old->second->bounds;
            old->second->model = nullptr;
            ++loadedModels;
            continue;
        }
        ObjectCreateStruct create;
        create.m_ObjectType = OT_MODEL;
        create.m_Flags = FLAG_VISIBLE;
        create.m_Pos = *actor.position;
        create.m_Scale = actor.scale;
        if (actor.rotation)
            g_pLTClient->Common()->SetupEuler(create.m_Rotation,
                actor.rotation->x, actor.rotation->y, actor.rotation->z);
        if (!actor.mesh.empty() && loadedModels < maxModels
            && actor.mesh.size() < sizeof create.m_Filename)
        {
            strcpy_s(create.m_Filename, actor.mesh.c_str());
            for (size_t i = 0; i < actor.skins.size(); ++i)
                if (actor.skins[i].size() < sizeof create.m_SkinNames[i])
                    strcpy_s(create.m_SkinNames[i], actor.skins[i].c_str());
            for (size_t i = 0; i < actor.styles.size(); ++i)
                if (actor.styles[i].size() < sizeof create.m_RenderStyleNames[i])
                    strcpy_s(create.m_RenderStyleNames[i], actor.styles[i].c_str());
            actor.model = g_pLTClient->CreateObject(&create);
        }
        char actual[MAX_CS_FILENAME_LEN + 1]{};
        if (actor.model && g_pLTClient->GetModelLT()->GetModelDBFilename(
                actor.model, actual, sizeof actual) == LT_OK
            && _stricmp(actual, create.m_Filename) == 0)
        {
            ++loadedModels;
            LTVector dims;
            if (g_pLTClient->Common()->GetModelAnimUserDims(actor.model, &dims, 0) == LT_OK
                && dims.x > 0 && dims.y > 0 && dims.z > 0)
                actor.bounds = dims;
        }
        else
        {
            if (actor.model) g_pLTClient->RemoveObject(actor.model);
            actor.model = nullptr;
            if (++failed <= 4)
            {
                if (!examples.empty()) examples += ", ";
                examples += DecodeObjectToken(actor.name).value_or(actor.name);
            }
        }
    }
    for (const auto& actor : previousActors)
        if (actor.model) g_pLTClient->RemoveObject(actor.model);
    previousActors.clear();
    UpdateActorModels();
    const auto counts = std::to_string(loadedModels) + " " + std::to_string(failed);
    fprintf(stderr, "lithedit: viewport-models-ready %s\n", counts.c_str());
    const auto warning = failed ? std::to_string(failed) + " viewport models unavailable: " + examples : "";
    if (warning != lastModelFailure)
    {
        lastModelFailure = warning;
        ui.modelWarning = warning;
    }
}

void LitheditClientShell::ClearActorCopies()
{
    for (const auto& copy : actorCopies)
        if (copy.second) g_pLTClient->RemoveObject(copy.second);
    actorCopies.clear();
}

void LitheditClientShell::UpdateActorModels()
{
    const bool copying = (Dragging() && dragTool == Tool::Move
        && (duplicateDrag || (GetAsyncKeyState(VK_MENU) & 0x8000) != 0))
        || (movePending && pendingDuplicate);
    if (!copying || ui.seasonPending) ClearActorCopies();
    for (const auto& actor : editorActors)
    {
        if (!actor.model || !actor.position) continue;
        const auto selected = ui.selectedActors.count(actor.id) != 0;
        auto position = *actor.position;
        auto angles = actor.rotation.value_or(LTVector(0, 0, 0));
        auto scale = actor.scale;
        if (selected && !copying)
        {
            position += moveDelta;
            if (TransformChanged())
            {
                const int part = Dragging() ? dragPart : pendingPart;
                if (dragTool == Tool::Scale)
                {
                    const float factor = scaleSize / scaleStart;
                    if (part == 3) scale *= factor;
                    else if (part >= 0 && part < 3) scale[part] *= factor;
                }
                else if (part >= 0 && part < 3)
                    angles[part] += rotateDegrees * (3.141592654f / 180);
            }
        }
        LTRotation rotation;
        g_pLTClient->Common()->SetupEuler(rotation, angles.x, angles.y, angles.z);
        g_pLTClient->SetObjectPosAndRotation(actor.model, &position, &rotation);
        g_pLTClient->SetObjectScale(actor.model, &scale);
        const bool hidden = ui.hiddenActors.count(actor.id) != 0;
        g_pLTClient->Common()->SetObjectFlags(actor.model, OFT_Flags, hidden ? 0 : FLAG_VISIBLE, FLAG_VISIBLE);
        if (copying && selected && !hidden && !ui.seasonPending && !suppressActorCopies)
        {
            position += moveDelta;
            const auto [copy, inserted] = actorCopies.try_emplace(actor.id, nullptr);
            if (inserted)
                copy->second = CreatePreviewModel(actor.mesh, actor.skins, actor.styles, position, rotation,
                                                  scale, FLAG_VISIBLE);
            else if (copy->second)
                g_pLTClient->SetObjectPosAndRotation(copy->second, &position, &rotation);
        }
        else if (const auto copy = actorCopies.find(actor.id); copy != actorCopies.end())
        {
            if (copy->second) g_pLTClient->RemoveObject(copy->second);
            actorCopies.erase(copy);
        }
    }
}

void LitheditClientShell::SendObjectTransform(std::istringstream& line)
{
    ObjectStatus("Object transform applies on save");
    uint32 id;
    std::string classToken, nameToken, kind;
    LTVector previous, target;
    if (!(line >> id >> classToken >> nameToken >> previous.x >> previous.y >> previous.z
        >> kind >> target.x >> target.y >> target.z)
        || (kind != "position" && kind != "rotation"))
        return;
    const auto className = DecodeObjectToken(classToken);
    const auto name = DecodeObjectToken(nameToken);
    ILTMessage_Write* raw = nullptr;
    if (!className || !name || g_pLTClient->Common()->CreateMessage(raw) != LT_OK) return;
    CLTMsgRef_Write message(raw);
    message->Writeuint8(ObjectTransformMessage);
    message->Writeuint32(id);
    message->WriteString(className->c_str());
    message->WriteString(name->c_str());
    message->WriteLTVector(previous);
    message->Writeuint8(kind == "rotation");
    message->WriteLTVector(target);
    CLTMsgRef_Read read(message->Read());
    g_pLTClient->SendToServer(read, MESSAGE_GUARANTEED);
}

void LitheditClientShell::SendPlacement(std::istringstream& line, bool spawn)
{
    uint32 id;
    std::string token;
    LTVector position, rotation;
    if (!(line >> id)) return;
    std::optional<std::string> name;
    if (spawn)
    {
        if (!(line >> token >> position.x >> position.y >> position.z
            >> rotation.x >> rotation.y >> rotation.z)) return;
        name = DecodeObjectToken(token);
        if (!name || name->empty()) return;
    }
    ILTMessage_Write* raw = nullptr;
    if (g_pLTClient->Common()->CreateMessage(raw) != LT_OK) return;
    CLTMsgRef_Write message(raw);
    message->Writeuint8(ObjectPlacementMessage);
    message->Writeuint32(id);
    message->Writeuint8(spawn);
    if (spawn)
    {
        message->WriteString(name->c_str());
        message->WriteLTVector(position);
        message->WriteLTVector(rotation);
    }
    CLTMsgRef_Read read(message->Read());
    g_pLTClient->SendToServer(read, MESSAGE_GUARANTEED);
}

void LitheditClientShell::ReceiveEditor(const std::string& message)
{
    std::istringstream line(message);
    line.imbue(std::locale::classic());
    std::string command;
    line >> command;
    if (ReceiveContextReply(command, line)) return;
    if (command == "hidden-clear")
        ui.hiddenActors.clear();
    else if (command == "hidden-end")
    {
        for (auto it = ui.selectedActors.begin(); it != ui.selectedActors.end();)
            if (ui.hiddenActors.count(*it)) it = ui.selectedActors.erase(it);
            else ++it;
    }
    else if (command == "visible-world-clear")
    {
        ClearVisibleWorld();
        line >> filteredWorld;
    }
    else if (command == "visible-world-triangle" && filteredWorld)
    {
        std::string name;
        LT_POLYFT3 triangle;
        triangle.rgba = {255, 255, 255, 255};
        if (!(line >> std::quoted(name)) || name.size() > 260) return;
        for (auto& vertex : triangle.verts)
            if (!(line >> vertex.x >> vertex.y >> vertex.z >> vertex.u >> vertex.v)) return;
        auto [item, inserted] = visibleWorld.try_emplace(name);
        auto& batch = item->second;
        if (inserted)
        {
            batch.texture = ui.LoadTexture(*g_pLTClient, name);
            if (batch.texture.handle)
                g_pLTClient->GetTexInterface()->GetTextureDims(batch.texture.handle, batch.width, batch.height);
        }
        for (auto& vertex : triangle.verts)
        {
            vertex.u /= batch.width ? batch.width : 1;
            vertex.v /= batch.height ? batch.height : 1;
        }
        batch.triangles.push_back(triangle);
    }
    else if (command == "hidden-ids")
    {
        for (uint32 id; line >> id;) ui.hiddenActors.insert(id);
    }
    else if (command == "brush-list")
    {
        brushRecord.clear();
        ui.BeginBrushList();
    }
    else if (command == "brush-part" || command == "brush-row")
    {
        brushRecord += message.substr(command.size() + 1);
        if (command == "brush-row")
        {
            ui.AddBrushRecord(brushRecord);
            brushRecord.clear();
        }
    }
    else if (command == "brush-list-end")
    {
        link.Send("brush-list-ready " + std::to_string(ui.EndBrushList()));
    }
    else if (command == "get-focus")
    {
        std::string key;
        if (!(line >> key) || key.size() != 16 || key.find_first_not_of("0123456789abcdef") != std::string::npos)
            return;
        const auto pose = freeCamera.Pose(*g_pLTClient, camera);
        const auto eye = pose.position;
        const auto target = eye + LTRotation(pose.pitch, pose.yaw, 0).Forward();
        auto reply = ProtocolLine();
        reply << "focus-state " << key << ' ' << eye.x << ' ' << eye.y << ' ' << eye.z
            << ' ' << target.x << ' ' << target.y << ' ' << target.z;
        for (const auto node : ui.selectedActors) reply << ' ' << node;
        link.Send(reply.str());
    }
    else if (command == "history-clear")
        ui.historyRows.clear();
    else if (command == "history-row")
    {
        uint32_t index;
        std::string side, author, token;
        if (ui.historyRows.size() < 100 && line >> index >> side >> author >> std::quoted(token)
            && (side == "undo" || side == "redo") && (author == "you" || author == "agent"))
        {
            if (auto label = DecodeObjectToken(token, 640))
                ui.historyRows.push_back({index, side == "redo", std::move(*label), std::move(author)});
        }
    }
    else if (command == "rotation-snap")
        line >> ui.rotationSnap;
    else if (command == "scale-snap")
        line >> ui.scaleSnap;
    else if (command == "placement-spawn" || command == "placement-remove")
        SendPlacement(line, command == "placement-spawn");
    else if (command == "validation-list")
        ui.validationRows.clear();
    else if (command == "validation-row")
    {
        std::string severity, check, message;
        if (line >> severity >> check >> message)
            ui.validationRows.push_back({severity == "error", severity == "info", DecodeObjectToken(check).value_or(""),
                DecodeObjectToken(message, 4000).value_or(""), {}});
    }
    else if (command == "validation-ref")
    {
        uint32 id;
        std::string name;
        if (!ui.validationRows.empty() && line >> id >> name)
        {
            std::string position;
            if (!id) std::getline(line >> std::ws, position);
            ui.validationRows.back().refs.push_back({id, DecodeObjectToken(name).value_or(""), position});
        }
    }
    else if (command == "validation-select-object")
    {
        uint32 id;
        if (line >> id) ui.selectedActors = {id};
    }
    else if (command == "validation-running")
        ui.validating = true;
    else if (command == "validation-finished")
        ui.validating = false;
    else if (command == "viewport-season")
    {
        if (!(line >> ui.season)) return;
        ui.seasonPending = false;
        ClearActorCopies();
        suppressActorCopies = Dragging() || movePending;
        ClearPlacementGhost();
        previewInFlight = false;
        thumbsInFlight = 0;
        thumbQueue.clear();
        ui.ClearModelThumbnails();
    }
    else if (command == "placement-list")
        ui.placementRows.clear();
    else if (command == "placement-row")
    {
        uint32 id;
        std::string type, model, source;
        if (line >> id >> type >> model >> source)
            ui.placementRows.push_back({id, DecodeObjectToken(type).value_or(""),
                DecodeObjectToken(model, 4000).value_or(""), DecodeObjectToken(source).value_or("")});
    }
    else if (command == "placement-list-end")
        ui.EndPlacementList();
    else if (command == "object-placed")
    {
        uint32 id;
        if (line >> id)
        {
            uint32 slot;
            if (line >> slot) ui.RememberPlacement(slot);
            ui.selectedActors = {id};
            ui.faceMode = false;
            ui.tool = Tool::Move;
        }
    }
    else if (command == "object-list")
    {
        // Keep active models until the matching list terminator arrives.
        if (previousActors.empty()) previousActors.swap(editorActors);
        else editorActors.clear();
        ui.actorRows.clear();
        requestedDetails = 0;
    }
    else if (command == "object-row")
    {
        EditorActor actor{};
        if (!(line >> actor.id >> actor.name >> actor.className)) return;
        line >> std::ws;
        LTVector position;
        if (line >> position.x >> position.y >> position.z)
            actor.position = position;
        else if (message.back() != '-')
            return;
        ui.actorRows.push_back({actor.id, DecodeObjectToken(actor.name).value_or(actor.name),
            DecodeObjectToken(actor.className).value_or(actor.className), {}, {}});
        editorActors.push_back(std::move(actor));
    }
    else if (command == "object-model" || command == "object-subtype")
    {
        uint32 id;
        std::string model;
        if (line >> id >> model && !ui.actorRows.empty() && ui.actorRows.back().id == id)
        {
            auto& row = ui.actorRows.back();
            (command == "object-model" ? row.model : row.subtype) = DecodeObjectToken(model, 4000).value_or("");
        }
    }
    else if (command == "object-details-start")
    {
        uint32 id;
        std::string surface, texture;
        if (line >> id >> surface >> texture && id == requestedDetails)
        {
            ui.detailsId = id;
            ui.actorSurface = surface;
            ui.actorTexture = DecodeObjectToken(texture, 4000).value_or("");
            ui.actorFields.clear();
            propertyRecord.clear();
        }
    }
    else if (command == "object-property-part" || command == "object-property")
    {
        if (!ui.detailsId || ui.detailsId != requestedDetails) return;
        propertyRecord += message.substr(command.size() + 1);
        if (command == "object-property")
        {
            std::istringstream record(propertyRecord);
            std::string kind, key, value;
            if (record >> kind >> key >> value)
                ui.actorFields.push_back({kind, DecodeObjectToken(key, key.size()).value_or(""),
                    DecodeObjectToken(value, value.size()).value_or("")});
            propertyRecord.clear();
        }
    }
    else if (command == "object-field-error")
    {
        std::getline(line >> std::ws, ui.fieldError);
    }
    else if (command == "object-list-end")
    {
        for (auto it = ui.selectedActors.begin(); it != ui.selectedActors.end();)
        {
            if (std::none_of(editorActors.begin(), editorActors.end(), [&](const auto& actor) { return actor.id == *it; }))
                it = ui.selectedActors.erase(it);
            else ++it;
        }
        if (actorDragPending)
        {
            actorDragPending = movePending = false;
            ResetDragPreview();
        }
        LoadActorModels();
        link.Send("object-list-ready " + std::to_string(editorActors.size()));
    }
    else if (command == "placement-ghost")
        ShowPlacementGhost(line);
    else if (command == "placement-model")
        QueueThumbnail(line);
    else if (command == "placement-model-none")
    {
        uint32 slot;
        thumbsInFlight = (std::max)(0, thumbsInFlight - 1);
        if (line >> slot) ui.modelThumbs[slot].done = true;
    }
    else if (command == "placement-ghost-none")
    {
        previewInFlight = false;
        if (placementGhost) g_pLTClient->RemoveObject(placementGhost);
        placementGhost = nullptr;
        ghostKey.clear();
    }
    else if (command == "object-viewport-model")
    {
        uint32 id;
        LTVector scale;
        std::string mesh, skin;
        if (line >> id >> scale.x >> scale.y >> scale.z >> mesh
            && !editorActors.empty() && editorActors.back().id == id)
        {
            auto& actor = editorActors.back();
            actor.wantsModel = true;
            actor.scale = scale;
            actor.mesh = DecodeObjectToken(mesh).value_or("");
            while (line >> skin && skin != "|")
                if (actor.skins.size() < MAX_MODEL_TEXTURES)
                    actor.skins.push_back(DecodeObjectToken(skin).value_or(""));
            while (actor.styles.size() < MAX_MODEL_RENDERSTYLES && line >> skin)
                actor.styles.push_back(DecodeObjectToken(skin).value_or(""));
        }
    }
    else if (command == "object-scale-capability")
    {
        uint32 id;
        if (line >> id && !editorActors.empty() && editorActors.back().id == id)
            editorActors.back().scalable = true;
    }
    else if (command == "object-rotation")
    {
        uint32 id;
        LTVector rotation;
        if (line >> id >> rotation.x >> rotation.y >> rotation.z
            && !editorActors.empty() && editorActors.back().id == id)
            editorActors.back().rotation = rotation;
    }
    else if (command == "object-pose")
    {
        uint32 id;
        LTVector position, rotation, scale;
        if (!(line >> id >> position.x >> position.y >> position.z
            >> rotation.x >> rotation.y >> rotation.z >> scale.x >> scale.y >> scale.z)) return;
        for (auto& actor : editorActors)
            if (actor.id == id)
            {
                actor.position = position;
                actor.rotation = rotation;
                actor.scale = scale;
                if (id == requestedDetails) requestedDetails = 0;
                break;
            }
    }
    else if (command == "object-poses-end")
    {
        if (actorDragPending)
        {
            actorDragPending = movePending = false;
            ResetDragPreview();
        }
        UpdateActorModels();
        if (headless)
            for (const auto& actor : editorActors)
                if (actor.model)
                {
                    LTVector position;
                    g_pLTClient->GetObjectPos(actor.model, &position);
                    fprintf(stderr, "lithedit: viewport-model-position %u %.9g %.9g %.9g\n",
                        actor.id, position.x, position.y, position.z);
                }
    }
    else if (command == "object-live")
        SendObjectTransform(line);
    else if (command == "object-copy")
    {
        uint32 original, copy;
        if (line >> original >> copy && ui.selectedActors.erase(original))
        {
            ui.selectedActors.insert(copy);
            const auto preview = actorCopies.find(original);
            if (preview != actorCopies.end())
            {
                if (preview->second) g_pLTClient->RemoveObject(preview->second);
                actorCopies.erase(preview);
            }
        }
    }
    else if (command == "object-status")
    {
        std::string text;
        std::getline(line >> std::ws, text);
        ObjectStatus(text);
    }
    else if (command == "texture-list")
        ui.BeginTextureList();
    else if (command == "texture-row")
    {
        std::string path;
        if (line >> std::quoted(path) && path.size() <= 260) ui.AddTexture(std::move(path));
    }
    else if (command == "texture-list-end")
        link.Send("texture-list-ready " + std::to_string(ui.EndTextureList()));
    else if (command == "restore-face-mode")
        ui.faceMode = true;
    else if (command == "selected-faces")
        line >> ui.selectedFaceCount;
    else if (command == "replace-preview")
    {
        int count;
        std::string arguments;
        if (line >> count && std::getline(line >> std::ws, arguments))
            ui.ReceiveReplacePreview(count, arguments);
    }
    else if (command == "face-texture")
        line >> std::quoted(ui.faceTexture);
    else if (command == "select")
    {
        std::string id;
        line >> id;
        ui.selectedFaceCount = 0;
        ui.replaceCount = -1;
        ui.SelectBrush(id);
        ui.ClearDetails();
        brushCentre.reset();
        CancelDrag();
        if (id == "none")
        {
            selection = "nothing selected";
            outline.clear();
            if (contextPending && !contextTarget.empty())
            {
                contextPending = false;
                contextReady = true;
            }
        }
        else std::getline(line >> std::ws, selection);
    }
    else if (command == "selection-group")
    {
        std::string ids;
        std::getline(line >> std::ws, ids);
        ui.SelectGroup(ids);
    }
    else if (command == "surfaces-clear")
    {
        receivingSurfaces = (line >> std::ws).eof();
        if (!receivingSurfaces) return;
        pendingSurfaceTriangles.clear();
        pendingSurfaceCounts = {};
    }
    else if (command == "surfaces")
    {
        if (!receivingSurfaces) return;
        // A malformed chunk invalidates the stream. Keep drawing the last complete set.
        receivingSurfaces = false;
        std::string kind;
        size_t count;
        if (!(line >> kind >> count) || (kind != "blocker" && kind != "never-drawn")
            || count == 0 || count > message.size() / 20)
            return;
        for (size_t face = 0; face < count; ++face)
        {
            size_t vertices;
            if (!(line >> vertices) || vertices < 3 || vertices > message.size() / 6)
                return;
            LT_POLYF3 triangle;
            triangle.rgba = kind == "blocker" ? decltype(triangle.rgba){220, 40, 40, 110}
                : decltype(triangle.rgba){255, 150, 0, 110};
            auto readVertex = [&](auto& vertex) {
                return (line >> vertex.x >> vertex.y >> vertex.z)
                    && std::isfinite(vertex.x) && std::isfinite(vertex.y) && std::isfinite(vertex.z);
            };
            if (!readVertex(triangle.verts[0]) || !readVertex(triangle.verts[1]))
                return;
            for (size_t vertex = 2; vertex < vertices; ++vertex)
            {
                if (!readVertex(triangle.verts[2])) return;
                pendingSurfaceTriangles.push_back(triangle);
                triangle.verts[1] = triangle.verts[2];
            }
        }
        receivingSurfaces = (line >> std::ws).eof();
        if (receivingSurfaces)
            pendingSurfaceCounts[kind == "blocker" ? 0 : 1] += count;
    }
    else if (command == "surfaces-done")
    {
        if (!receivingSurfaces) return;
        receivingSurfaces = false;
        size_t blockers, unseen;
        std::string tags;
        if (!(line >> blockers >> unseen >> tags) || !(line >> std::ws).eof()
            || blockers != pendingSurfaceCounts[0] || unseen != pendingSurfaceCounts[1])
            return;
        if (tags == "off")
        {
            surfaceTriangles.clear();
            ui.surfaceStatus.clear();
        }
        else if (tags == "too-large")
        {
            surfaceTriangles.clear();
            ui.surfaceStatus = "Surfaces: overlay exceeds protocol limits";
        }
        else if (tags == "current" || tags == "missing" || tags == "stale")
        {
            surfaceTriangles.swap(pendingSurfaceTriangles);
            ui.surfaceStatus = "Surfaces: " + std::to_string(blockers) + " blockers, ";
            if (tags == "current")
                ui.surfaceStatus += std::to_string(unseen) + " never drawn";
            else
                ui.surfaceStatus += "never-drawn data " + tags + " - run surface_tags.py <Map>";
        }
        pendingSurfaceTriangles.clear();
    }
    else if (command == "outline")
    {
        std::vector<LT_LINEF> next;
        size_t count;
        if (!(line >> count) || count > message.size() / 12)
            return;
        for (size_t index = 0; index < count; ++index)
        {
            LT_LINEF edge;
            edge.rgba = {255, 80, 32, 255};
            for (auto& vertex : edge.verts)
                if (!(line >> vertex.x >> vertex.y >> vertex.z))
                    return;
            next.push_back(edge);
        }
        outline.swap(next);
    }
    else if (command == "preview")
    {
        if (headless) return;
        ClearPreview();
        if (!(line >> previewRemaining >> previewDelta.x >> previewDelta.y >> previewDelta.z)
            || previewRemaining > 8192)
            previewRemaining = 0;
        std::string flag;
        while (line >> flag)
        {
            explicitGhost |= flag == "ghost";
            materialPreview |= flag == "material";
        }
    }
    else if (command == "preview-triangle" && previewRemaining)
    {
        if (message.size() > 768) { ClearPreview(); return; }
        --previewRemaining;
        std::string name;
        LT_POLYFT3 triangle;
        triangle.rgba = {255, 255, 255, 255};
        if (!(line >> std::quoted(name)) || name.size() > 260) { ClearPreview(); return; }
        for (auto& v : triangle.verts)
            if (!(line >> v.x >> v.y >> v.z >> v.u >> v.v)) { ClearPreview(); return; }
        LT_POLYF3 ghost;
        ghost.rgba = {0, 0, 0, 112};
        for (size_t i = 0; i < 3; ++i)
        {
            auto& v = ghost.verts[i];
            if (explicitGhost)
            {
                if (!(line >> v.x >> v.y >> v.z)) { ClearPreview(); return; }
            }
            else
            {
                v.x = triangle.verts[i].x - previewDelta.x;
                v.y = triangle.verts[i].y - previewDelta.y;
                v.z = triangle.verts[i].z - previewDelta.z;
            }
        }
        LTVector p, q;
        if (!(line >> p.x >> p.y >> p.z >> q.x >> q.y >> q.z)) { ClearPreview(); return; }
        auto [item, inserted] = preview.try_emplace(name);
        auto& batch = item->second;
        if (inserted)
        {
            auto* textures = g_pLTClient->GetTexInterface();
            batch.texture = ui.LoadTexture(*g_pLTClient, name);
            if (!batch.texture.handle)
            {
                batch.texture = ui.LoadTexture(*g_pLTClient, "Tex\\Shared\\defaultmetal.dtx");
                if (!ui.statusError)
                {
                    status = "Preview texture missing: " + name
                        + (batch.texture.handle ? " (using default texture)" : " (default texture unavailable)");
                    statusUntil = std::chrono::steady_clock::now() + std::chrono::seconds(5);
                }
            }
            if (batch.texture.handle)
                textures->GetTextureDims(batch.texture.handle, batch.width, batch.height);
        }
        for (auto& v : triangle.verts)
        {
            v.u /= batch.width ? batch.width : 1;
            v.v /= batch.height ? batch.height : 1;
        }
        batch.triangles.push_back(triangle);
        batch.uvAxes.push_back({p / float(batch.width ? batch.width : 1),
            q / float(batch.height ? batch.height : 1)});
        previewGhost.push_back(ghost);
    }
    else if (command == "details")
    {
        if (Dragging()) CancelDrag();
        std::array<double, 3> centre, size;
        if (line >> centre[0] >> centre[1] >> centre[2] >> size[0] >> size[1] >> size[2])
        {
            ui.SetDetails(centre, size);
            brushCentre = LTVector(float(centre[0]), float(centre[1]), float(centre[2]));
        }
        else
        {
            ui.ClearDetails();
            brushCentre.reset();
        }
        if (movePending && !actorDragPending)
        {
            movePending = false;
            ResetDragPreview();
            ClearPreview();
        }
    }
    else if (command == "type")
        line >> std::quoted(ui.type);
    else if (command == "lighting")
        line >> std::quoted(ui.lighting);
    else if (command == "texture")
    {
        std::string texture;
        if (line >> std::quoted(texture))
            ui.textures.push_back(texture);
    }
    else if (command == "dirty")
        line >> ui.dirty;
    else if (command == "save-complete")
        ui.buildingSince = {};
    else if (command == "step")
        line >> step;
    else if (command == "status-clear")
    {
        status.clear();
        ui.statusError = false;
    }
    else if (command == "status" || command == "status-error")
    {
        ui.statusError = command == "status-error";
        std::getline(line >> std::ws, status);
        if (status == "malformed editor command: context-ray") contextPending = false;
        if (movePending && (ui.statusError || status.rfind("invalid ", 0) == 0 || status == "nothing selected" || pendingDuplicate || actorDragPending))
        {
            actorDragPending = movePending = false;
            ResetDragPreview();
        }
        statusUntil = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    }
    else if (command == "focus")
    {
        LTVector centre;
        float radius;
        if (!(line >> centre.x >> centre.y >> centre.z >> radius) || radius < 0)
            return;
        auto current = freeCamera.Pose(*g_pLTClient, camera);
        const auto direction = LTRotation(current.pitch, current.yaw, 0).Forward();
        const float distance = radius / std::sin(std::min(fovX, fovY) / 2) + 16;
        freeCamera.SetPose(*g_pLTClient, camera, centre - direction * distance,
            current.yaw, current.pitch);
    }
    else if (command == "capture")
        CaptureView(line);
    else if (command == "reload")
    {
        std::string world;
        line >> world;
        ReloadWorld(world);
    }
    else if (command == "rebuild")
        Relaunch(freeCamera.Pose(*g_pLTClient, camera));
}
