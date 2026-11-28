#pragma once

#include "ltbasedefs.h"
#include <iterator>

constexpr uint8 MarkerMessage = 1;
constexpr uint8 ObjectTransformMessage = 2;
constexpr const char* MarkerClasses[] = {
    "Terminal", "Teleporter", "WorldServiceObject", "MineralSpawn", "AlienSpawn",
    "GameStartPoint", "GameStartPointFaction", "GameStartPointNewPlayers", "GameStartPointPrison"
};

constexpr uint8 ObjectPlacementMessage = 3;
